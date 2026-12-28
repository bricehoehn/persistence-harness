"""Install pinned ARM Homebrew bottles privately without changing Homebrew."""
import concurrent.futures
import json
import os
import platform
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from .downloads import fetch
from . import provision

PACKAGES = json.loads(Path(__file__).with_name("qemu.json").read_text())
DVD = "debian-13.8.0-arm64-DVD-1.iso"
URL = "https://cdimage.debian.org/debian-cd/13.8.0/arm64/iso-dvd/" + DVD


def check_tools():
    if platform.machine() != "arm64" or int(platform.mac_ver()[0].split(".")[0]) < 15:
        raise RuntimeError("The optional virtual machine requires Apple Silicon and macOS 15 or later.")
    if subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True).returncode:
        raise RuntimeError("Install Apple Command Line Tools for the optional VM or leave the VM unchecked.")


def qemu(cache, out):
    check_tools()
    def get(name):
        item = PACKAGES[name]
        archive = cache / (item["sha256"] + ".tgz")
        fetch(item["url"], archive, item["sha256"])
        return archive

    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        stage = Path(folder)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            for archive in pool.map(get, PACKAGES):
                subprocess.run(["/usr/bin/tar", "-xf", archive, "-C", stage], check=True)
        def package(name):
            version, = (stage / name).iterdir()
            return version
        entitled = stage / "hv.plist"
        entitled.write_bytes(plistlib.dumps({"com.apple.security.hypervisor": True}))
        copied = {}
        def install(src, dst):
            src = src.resolve(strict=True)
            if not src.is_relative_to(stage):
                raise ValueError("Library path outside the verified archive")
            if dst in copied:
                if copied[dst] != src:
                    raise ValueError("Conflicting libraries")
                return
            copied[dst] = src
            dst.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
            shutil.copyfile(src, dst)
            dst.chmod(0o755)
            edits = []
            deps = subprocess.check_output(["/usr/bin/otool", "-L", src], text=True)
            for line in deps.splitlines()[1:]:
                ref = line.strip().split(" (compatibility")[0]
                if ref.startswith(("/usr/lib/", "/System/Library/")):
                    continue
                if dst.suffix == ".dylib" and ref.endswith("/" + dst.name):
                    continue
                if "/opt/" in ref and "/lib/" in ref:
                    pkg, rel = ref.rsplit("/opt/", 1)[1].split("/", 1)
                    dep = package(pkg) / rel
                elif ref.startswith("@@HOMEBREW_CELLAR@@/"):
                    dep = stage / ref.split("/", 1)[1]
                elif ref.startswith("@loader_path/"):
                    dep = src.parent / ref.removeprefix("@loader_path/")
                else:
                    raise ValueError(f"Unexpected dependency of {src.name}")
                install(dep, out / "lib" / dep.name)
                edits += ["-change", ref, "@loader_path/../lib/" + dep.name]
            if dst.suffix == ".dylib":
                edits += ["-id", "@rpath/" + dst.name]
            if edits:
                subprocess.run(["/usr/bin/install_name_tool", *edits, dst], check=True)
            ent = ["--entitlements", entitled] if dst.name == "qemu-system-aarch64" else []
            subprocess.run(["/usr/bin/codesign", "-f", "-s", "-", *ent, dst], check=True)
        for binary in ("qemu-system-aarch64", "qemu-img"):
            install(package("qemu") / "bin" / binary, out / "bin" / binary)
            subprocess.run([out / "bin" / binary, "--version"], check=True, stdout=subprocess.DEVNULL)
        shutil.copytree(package("qemu") / "share/qemu", out / "share/qemu")
        for name in PACKAGES:
            for src in package(name).iterdir():
                if src.is_file() and src.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")):
                    folder = out / "notices" / name
                    folder.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(src, folder / src.name)


def machine(home, port, zone):
    check_tools()
    root = home / "machine"
    if root.exists():
        raise FileExistsError("A machine already exists. Setup will not overwrite it.")
    if len(os.fsencode(root / "run" / "control.sock")) >= 104 or "," in str(home):
        raise ValueError("The machine folder cannot be used for local VM control sockets.")
    if shutil.disk_usage(home).free < 14 * 2**30:
        raise RuntimeError("Free at least 14 GiB for the VM installer and disk.")
    cache = home / "downloads"
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        stage = Path(tmp) / "machine"
        stage.mkdir(mode=0o700)
        qemu(cache, stage / "qemu")
        fetch(URL, cache / DVD, provision.DVD_HASH)
        provision.build(stage, cache / DVD, port, zone)
        stage.rename(root)
    (cache / DVD).unlink(missing_ok=True)
