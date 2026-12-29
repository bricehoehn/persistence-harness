"""Apple Silicon release builder. Defaults to an isolated local test DMG."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import xml.etree.ElementTree as ET

from .downloads import fetch

ROOT = Path(__file__).resolve().parents[1]
MACH = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}
BASE = "https://github.com/bricehoehn/persistence-harness/releases/"
SPARKLE = "Sparkle-2.11.1.tar.xz"


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args], text=True).strip()


def dependencies(cache, payload, include_updater):
    lock = json.loads((ROOT / "macos/dependencies.json").read_text())
    if not include_updater:
        del lock[SPARKLE]
    def download(pair):
        name, meta = pair
        if Path(name).name != name:
            raise ValueError("Invalid archive name")
        fetch(meta["url"], cache / name, meta["sha256"])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(download, lock.items()))
    with tarfile.open(cache / "python.tar.gz") as arc:
        arc.extractall(payload, filter="data")
    python = payload / "python"
    runtime = python / "bin/python3.13"
    for path in (python / "bin").iterdir():
        if path != runtime:
            path.unlink()
    for path in (python / "include", python / "share", python / "lib/pkgconfig"):
        if path.exists():
            shutil.rmtree(path)
    site = python / "lib/python3.13/site-packages"
    shutil.rmtree(site)
    site.mkdir()
    for name in lock:
        if name.endswith(".whl"):
            with zipfile.ZipFile(cache / name) as wheel:
                if any(".data/" in item for item in wheel.namelist()):
                    raise RuntimeError("Review installation paths in " + name)
                wheel.extractall(site)
    for path in list(python.rglob("__pycache__")):
        shutil.rmtree(path, ignore_errors=True)
    for path in python.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(python):
            raise ValueError("Runtime links outside the app")
    run(runtime, "-IB", "-c", "import fastembed, onnxruntime, psutil, certifi, PIL, jinja2, yaml")
    return python


def sources(stage, target, revision, preview, python):
    # This is an allowlist over a clean git archive, never the installed checkout.
    paths = ["LICENSE", "BUILD.txt", "mac_window.py", "harness", "ui", "app", "vm", "scripts",
             "descriptions", "macos"]
    archive = stage / "source.tar"
    run("git", "-C", ROOT, "-c", "core.autocrlf=false", "archive", "--output", archive, revision, *paths)
    with tarfile.open(archive) as arc:
        for item in arc:
            name = item.name
            if name.startswith(("app/windows/", "app/release/", "harness/trials/", "vm/tests/")):
                continue
            if name.startswith("macos/") and (name in ("macos/release.py", "macos/bootstrap.py") or
                    not name.endswith((".json", ".py"))):
                continue
            if name.startswith("scripts/") and name not in ("scripts/checkpoint.py", "scripts/emergency_runner.py"):
                continue
            if item.isfile():
                if name.endswith((".db", ".pem", ".key", ".gguf", ".qcow2", ".pyc", ".plist")):
                    raise ValueError("Review private file " + name)
                arc.extract(item, target, filter="data")
    # Use the same offline help renderer as the Windows installer.
    # Run it with the packaged dependencies even on a clean Mac.
    run(python, "-IB", "-c", """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pages
guide = Path(sys.argv[2])
guide.with_suffix(".html").write_bytes(pages.html(guide.read_text(encoding="utf-8")).encode())
""", ROOT / "app/release", target / "app/docs/HOW-TO.md")
    (target / "app/docs/MACOS.md").write_bytes((ROOT / "MACOS.md").read_text(encoding="utf-8").encode())
    settings = dict(commit=revision, preview=preview,
                    folder="Harness Preview" if preview else "Persistence Harness")
    (target / "mac-runtime.json").write_text(json.dumps(settings))
    shutil.copyfile(ROOT / "macos/bootstrap.py", target.parent / "bootstrap.py")


def source_digest(folder):
    """Bind a privacy check on the publisher's PC to the exact Mac payload."""
    files = {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in folder.rglob("*") if p.is_file()}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def check_source(folder, terms):
    run(sys.executable, "-B", ROOT / "app/release/check_personal.py", "--terms", terms.resolve(), folder)


def sign(path, identity):
    flags = ["--timestamp", "--options", "runtime"] if identity != "-" else []
    run("/usr/bin/codesign", "--force", "--sign", identity, *flags, path)


def sparkle(cache, stage, bundle, identity):
    parent = stage / "sparkle"
    with tarfile.open(cache / SPARKLE) as arc:
        arc.extractall(parent, filter="data")
    fw = bundle / "Contents/Frameworks/Sparkle.framework"
    shutil.copytree(parent / "Sparkle.framework", fw, symlinks=True)
    shutil.copyfile(parent / "LICENSE", bundle / "Contents/Resources/Sparkle-LICENSE.txt")
    binary = fw / "Versions/B"
    for item in ("XPCServices/Downloader.xpc", "XPCServices/Installer.xpc", "Autoupdate", "Updater.app"):
        sign(binary / item, identity)
    sign(fw, identity)
    return parent


def verify_feed(tools, dmg, version, build):
    # Refuse to deliver a mismatched enclosure, even if the XML generator exited normally.
    channel = ET.parse(dmg.parent / "appcast.xml")
    ns = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
    item, = channel.findall("./channel/item")
    enclosure = item.find("enclosure")
    if (item.findtext(ns + "version") != build
            or item.findtext(ns + "shortVersionString") != version
            or enclosure is None or enclosure.get("url") != BASE + f"download/v{version}/{dmg.name}"
            or enclosure.get("length") != str(dmg.stat().st_size)
            or not enclosure.get(ns + "edSignature")):
        raise ValueError("The update feed does not match the finished image.")
    run(tools / "bin/sign_update", "--verify", dmg, enclosure.get(ns + "edSignature"))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path)
    args.add_argument("--cache", type=Path)
    target = args.add_mutually_exclusive_group()
    target.add_argument("--scan-source", action="store_true",
                        help="Run the Mac source privacy check on the machine with the private list.")
    target.add_argument("--public", action="store_true")
    args.add_argument("--unsigned", action="store_true",
                      help="Public ad hoc Mac build with release notices and manual upgrades.")
    args.add_argument("--scanned-source", help="Digest from --scan-source on the same commit.")
    target.add_argument("--from-source", action="store_true",
                        help="Personal build with release notices and manual upgrades.")
    target.add_argument("--local-install", action="store_true",
                        help="Local upgrade test only. Uses the main Mac profile, with no update feed.")
    args.add_argument("--identity")
    args.add_argument("--terms", type=Path, help="Private release scan list outside the repository")
    args.add_argument("--notary-profile")
    args.add_argument("--update-public-key")
    a = args.parse_args()
    if git("status", "--porcelain"):
        args.error("Commit all release files first.")
    revision = git("rev-parse", "HEAD")
    if a.scan_source:
        if not a.terms:
            args.error("--scan-source needs --terms.")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "payload/source"
            sources(Path(tmp), folder, revision, False, sys.executable)
            check_source(folder, a.terms)
            print(revision, source_digest(folder))
        return
    if not a.out or not a.cache:
        args.error("Builds require --out and --cache.")
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info < (3, 13):
        args.error("Build with Python 3.13+ on Apple Silicon.")
    if a.unsigned and (not a.public or a.identity or a.notary_profile or a.update_public_key):
        args.error("Use --unsigned with --public and no Apple signing options.")
    if a.public and not (a.terms or a.scanned_source):
        args.error("Supply --terms or the matching --scanned-source digest.")
    notarize = a.public and not a.unsigned
    if notarize and not (a.identity and a.identity.startswith("Developer ID Application: ")
                         and a.notary_profile and a.terms and a.update_public_key
                         and len(base64.b64decode(a.update_public_key, validate=True)) == 32):
        args.error("Use --unsigned or provide Developer ID, a notary profile, --terms and a Sparkle public key.")
    version = json.loads((ROOT / "app/product.json").read_text())["version"]
    info = plistlib.loads((ROOT / "macos/Info.plist").read_bytes())
    if info["CFBundleShortVersionString"] != version:
        args.error("The bundle and application versions differ.")
    preview = not (a.public or a.local_install or a.from_source)
    identity = a.identity if notarize else "-"
    out = a.out.resolve()
    out.mkdir(exist_ok=False, parents=True)
    suffix = ("-SOURCE" if a.from_source else "-LOCAL-TEST" if preview
              else "-LOCAL-UPGRADE-TEST" if a.local_install else "")
    filename = f"Persistence-Harness-{version}-arm64{suffix}.dmg"
    dmg = out / filename
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        volume = stage / "volume"
        name = "Persistence Harness Preview" if preview else "Persistence Harness"
        bundle = volume / (name + ".app")
        c = bundle / "Contents"
        payload = c / "Resources/Payload"
        (c / "MacOS").mkdir(parents=True)
        payload.mkdir(parents=True)
        python = dependencies(a.cache.resolve(), payload, notarize)
        sources(stage, payload / "source", revision, preview, python / "bin/python3.13")
        if a.public:
            if a.terms:
                check_source(payload / "source", a.terms)
            if a.scanned_source and source_digest(payload / "source") != a.scanned_source:
                args.error("The Mac payload differs from the scanned source.")
        for item in python.rglob("*"):
            if item.is_file() and not item.is_symlink():
                with item.open("rb") as f:
                    if f.read(4) in MACH and (item.suffix in (".so", ".dylib") or item.name == "python3.13"):
                        sign(item, identity)
        options = []
        info.update(HarnessPreview=preview, CFBundleDisplayName=name, CFBundleName=name)
        if preview:
            info["CFBundleIdentifier"] += ".preview"
        elif a.local_install:
            info["HarnessLocalTest"] = True
        elif a.from_source or a.unsigned:
            info["HarnessSourceBuild"] = True
        else:
            tools = sparkle(a.cache.resolve(), stage, bundle, identity)
            public = subprocess.check_output([tools / "bin/generate_keys", "-p"], text=True).strip()
            if public != a.update_public_key:
                args.error("The Sparkle public key does not match this signing account.")
            info.update(SUPublicEDKey=a.update_public_key, SUFeedURL=BASE + "latest/download/appcast.xml",
                        SUEnableAutomaticChecks=True, SUAllowsAutomaticUpdates=False,
                        SUEnableInstallerLauncherService=False)
            options = ["-F", c / "Frameworks", "-framework", "Sparkle",
                       "-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"]
        (c / "Info.plist").write_bytes(plistlib.dumps(info))
        run("swiftc", "-target", "arm64-apple-macosx14.0", "-O", "-parse-as-library", *options,
            ROOT / "macos/main.swift", ROOT / "macos/Onboarding.swift",
            ROOT / "macos/LocalUpdates.swift", "-o", c / "MacOS/Harness")
        icon = stage / "icon.iconset"
        icon.mkdir()
        for n in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                target = icon / f"icon_{n}x{n}{'@2x' if scale == 2 else ''}.png"
                run("sips", "-z", str(n*scale), str(n*scale), ROOT / "ui/static/icon-512.png",
                    "--out", target, stdout=subprocess.DEVNULL)
        run("iconutil", "-c", "icns", icon, "-o", c / "Resources/Harness.icns")
        sign(bundle, identity)
        run("codesign", "--verify", "--deep", "--strict", bundle)
        (volume / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-format", "UDZO", "-fs", "HFS+", "-volname", name,
            "-srcfolder", volume, dmg)
        if notarize:
            sign(dmg, identity)
            run("xcrun", "notarytool", "submit", dmg, "--keychain-profile", a.notary_profile, "--wait")
            run("xcrun", "stapler", "staple", dmg)
            run("xcrun", "stapler", "validate", dmg)
            run(tools / "bin/generate_appcast", "--download-url-prefix", BASE + f"download/v{version}/", out)
            verify_feed(tools, dmg, version, info["CFBundleVersion"])
        run("hdiutil", "verify", dmg, stdout=subprocess.DEVNULL)
        with dmg.open("rb") as fp:
            sha = hashlib.file_digest(fp, "sha256").hexdigest()
        (out / (filename + ".sha256")).write_text(f"{sha}  {filename}\n")
        print(dmg)


if __name__ == "__main__":
    main()
