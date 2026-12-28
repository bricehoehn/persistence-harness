"""Prepare a private, versioned copy of the signed payload. Never start a run."""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

PAYLOAD = Path(__file__).resolve().parent
META = json.loads((PAYLOAD / "source/mac-runtime.json").read_text())
ROOT = Path.home() / "Library/Application Support" / META["folder"]


def private(folder):
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = folder.lstat()
    if (folder.resolve() != folder or not stat.S_ISDIR(info.st_mode) or
            info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("The application support folder must be private to this account.")


def install():
    versions = ROOT / "versions"
    private(versions)
    revision = META["commit"]
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Invalid release identifier")
    dest = versions / revision
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=versions) as tmp:
            stage = Path(tmp) / "payload"
            subprocess.run(["/usr/bin/ditto", "--noextattr", "--norsrc", PAYLOAD, stage], check=True)
            stage.chmod(0o700)
            pointer = stage / "source/place-pointer.txt"
            pointer.write_text(str(ROOT / "place.txt") + "\n", encoding="utf-8")
            stage.rename(dest)
    private(dest)
    if ((dest / "source/place-pointer.txt").read_text().strip() != str(ROOT / "place.txt")
            or json.loads((dest / "source/mac-runtime.json").read_bytes()) != META):
        raise ValueError("The installed files do not match this app.")
    return dest


def main():
    if os.geteuid() == 0:
        raise ValueError("Launch from your own Mac account.")
    os.umask(0o077)
    private(ROOT)
    if (ROOT / "source/place.txt").exists() or (ROOT / "env").exists():
        print("A development installation already uses this folder. Keep using its original app "
              "until you have migrated the installation.")
        return 1
    private(ROOT / "logs")
    with (ROOT / "setup.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = install()
        cmd = [dest / "python/bin/python3.13", "-B", "-s"]
        if sys.argv[1:] == ["setup"]:
            cmd += ["-m", "macos.setup_local"]
        elif sys.argv[1:] == ["connect"]:
            cmd += ["mac_window.py", "connect"]
        else:
            raise ValueError("Unexpected action")
        with (ROOT / "logs/desktop.log").open("ab") as log:
            result = subprocess.run(cmd, cwd=dest / "source", stderr=log, env={
                "HOME": str(Path.home()), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "en_US.UTF-8", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "HF_HUB_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false"})
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
