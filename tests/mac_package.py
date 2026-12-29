"""Exercise a mounted 1.2.2 package with a disposable home and no live model."""
import argparse
import json
from pathlib import Path
import os
import plistlib
import subprocess
import tempfile


def check(app):
    subprocess.run(["codesign", "--verify", "--strict", "--deep", app], check=True)
    payload = app / "Contents/Resources/Payload"
    meta = json.loads((payload / "source/mac-runtime.json").read_bytes())
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    product = json.loads((payload / "source/app/product.json").read_bytes())
    repo = Path(__file__).resolve().parents[1]
    assert meta["commit"] == subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    assert product["version"] == json.loads((repo / "app/product.json").read_bytes())["version"]
    assert info["CFBundleVersion"] == plistlib.loads((repo / "macos/Info.plist").read_bytes())["CFBundleVersion"]
    assert info["CFBundleShortVersionString"] == product["version"]
    assert info["HarnessPreview"] == meta["preview"]
    if meta["preview"]:
        assert meta["folder"] == "Harness Preview" and "SUFeedURL" not in info
    elif info.get("HarnessLocalTest") or info.get("HarnessSourceBuild"):
        assert meta["folder"] == "Persistence Harness"
        assert info["CFBundleIdentifier"] == "local.persistence-harness.launcher"
        assert "SUFeedURL" not in info and "SUPublicEDKey" not in info
        if info.get("HarnessSourceBuild"):
            assert not info.get("HarnessLocalTest") and not (app / "Contents/Frameworks/Sparkle.framework").exists()
    else:
        assert meta["folder"] == "Persistence Harness"
        assert info["SUFeedURL"] == product["address"] + "/releases/latest/download/appcast.xml"
        assert info["SUPublicEDKey"] and info["SUEnableAutomaticChecks"] is True
        assert info["SUAllowsAutomaticUpdates"] is False
        assert (app / "Contents/Frameworks/Sparkle.framework").is_dir()
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder).resolve() / "Test account"
        home.mkdir(mode=0o700)
        root = home / "Library/Application Support" / meta["folder"]
        version = root / "versions" / meta["commit"]
        env = dict(HOME=str(home), PATH="/usr/bin:/bin:/usr/sbin:/sbin", LANG="en_US.UTF-8",
                   HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false", PYTHONNOUSERSITE="1")
        def python(*args, src=payload, **options):
            command = [src / "python/bin/python3.13", "-B", "-s", *args]
            return subprocess.run(command, cwd=src if src == payload else src / "source",
                                  env=env, timeout=55, **options)
        python("-I", "-c", "import sys; sys.path.insert(0,'.'); import bootstrap; "
               "assert str(bootstrap.ROOT)==sys.argv[1]", str(root), check=True)
        # A negative test cannot enroll anyone or initiate a download.
        result = python("-I", "bootstrap.py", "setup", input=b"{}", capture_output=True)
        assert result.returncode and b"accept" in result.stdout, result.stdout
        assert not (root / "life").exists()
        assert (version / "source/app/docs/HOW-TO.html").is_file()
        assert (version / "source/vm/build/preseed.cfg").is_file()
        for path in ("guest.sb", "proxy.sb", "build/make_initrd.py"):
            assert (version / "source/vm" / path).is_file()
        try:
            python("-c", FIXTURE, str(root), src=version, check=True)
            python("-m", "macos.setup_local", "register", src=version, check=True)
            for _ in range(2):
                python("-I", "-c", "import sys; sys.path.insert(0,'.'); import bootstrap; "
                       "assert str(bootstrap.install())==sys.argv[1]", str(version), check=True)
                python("-c", VIEW, str(root), product["version"], src=version, check=True)
        except Exception:
            print((root / "logs/desktop.log").read_text()[-1200:])
            raise


FIXTURE = """
import sys, os
from mac_window import ROOT
from app import first_run
from macos.setup_local import model
from macos import vm_install
from macos import macproc
assert len(vm_install.PACKAGES) >= 1
assert macproc.isolated([sys.executable, "-V"], ROOT/"machine")[0] == "/usr/bin/sandbox-exec"
import fastembed, onnxruntime, psutil, certifi, PIL, yaml, jinja2
assert str(ROOT) == sys.argv[1]
os.umask(0o077)
(ROOT/'place.txt').write_text(first_run.place_text(dict(embedding=ROOT/'embedding',
                          runs=ROOT,backups=ROOT/'backups')))
(ROOT/'first-model.toml').write_text(model(dict(url='http://127.0.0.1:1/v1',
                          model='test-local', context=32768)))
"""

VIEW = """
import sys, os, json, threading, http.cookiejar, urllib.request
from mac_window import ROOT
from macos.desktop import desktop
assert str(ROOT) == sys.argv[1]
os.umask(0o077)
with desktop(ROOT, 0) as front:
    thread = threading.Thread(target=front.serve_forever, daemon=True)
    thread.start()
    try:
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with client.open(front.origin + '/?t=' + front.ticket(), timeout=6) as response:
            assert response.url == front.origin + '/' and response.status == 200
        client.addheaders = [('Sec-Fetch-Site','same-origin'), ('Sec-Fetch-Mode','cors'),
                             ('Sec-Fetch-Dest','empty')]
        def api(name):
            with client.open(front.origin + '/api/' + name, timeout=8) as response:
                return json.load(response)
        assert api('app')['version'] == sys.argv[2]
        assert api('life')['world'] == 'none'
        assert not front.managed_host.page().life.harness_alive()
        runs = api('runs')['runs']
        assert len(runs) == 1 and 'settings' in api('runs/one?id=' + runs[0]['id'])
        assert 'settings' in api('runs/one?new=1')
        assert 'prompts' in api('prompts') and 'templates' in api('templates')
        assert len(api('models/list')['models']) == 1
        print('Verified stopped run, Runs, Prompts, Templates, Models and version', sys.argv[2])
    finally:
        front.shutdown()
        thread.join(timeout=4)
"""

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    check(parser.parse_args().app.resolve())
