"""First-run Mac setup. Takes a user-confirmed local endpoint, never model weights."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo
from .downloads import fetch

SOURCE = Path(__file__).resolve().parents[1]
EMBED = next(p for p in json.loads((SOURCE / "app/parts.json").read_text())["parts"] if p["id"] == "embed")
PORT = 47622


def model(values):
    from app import first_run
    from harness import context_limits, context_size
    url, name = values["url"].strip().rstrip("/"), values["model"].strip()
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1", url)
    if not match or int(match[1]) > 65535:
        raise ValueError("Use a local server address such as http://127.0.0.1:8080/v1")
    if not name or len(name) > 200 or not name.isprintable():
        raise ValueError("Enter the model ID shown by your local server.")
    size = context_size.check(values["context"], context_limits.MAX_WINDOW)
    row = dict(inference="openai", server_url=url, model=name, context_tokens=size)
    return first_run.catalog_text(name.split("/")[-1][:48], row)


def memory(home):
    root = home / "embedding" / ("models--" + EMBED["repository"].replace("/", "--"))
    snapshot = root / "snapshots" / EMBED["version"]
    for item in EMBED["files"]:
        fetch(item["urls"][0], snapshot / item["name"], item["sha256"], item["size"])
    (root / "refs").mkdir(parents=True, exist_ok=True)
    (root / "refs/main").write_text(EMBED["version"])


def configure(home, values):
    from app import first_run
    if values.get("accepted") is not True:
        raise ValueError("Read and accept the setup terms before installing.")
    if any((home / path).exists() for path in ("life", "storage", "source/place.txt")):
        raise ValueError("Existing installation detected. Setup has left it untouched.")
    catalog = model(values)
    vm = values.get("vm") is True
    paths = dict(embedding=home / "embedding", backups=home / "backups", runs=home)
    if vm:
        from .vm_install import check_tools, machine
        check_tools()
        ZoneInfo(values["zone"])
        paths.update(machine=home / "machine")
        paths["ssh port"] = PORT
    text = first_run.place_text(paths)
    memory(home)
    if vm and not (home / "machine").exists():
        machine(home, PORT, values["zone"])
    if vm and not (home / "machine/disks/clean.qcow2").is_file():
        raise ValueError("The virtual machine installation is incomplete.")
    first_run.write(home / "place.txt", text)
    first_run.write(home / "first-model.toml", catalog)
    # Re-import settings in a clean process once the place file is published.
    result = subprocess.run([sys.executable, "-B", "-s", "-m", "macos.setup_local", "register"],
                                          cwd=SOURCE)
    if result.returncode:
        raise RuntimeError("Could not register the first run. See the desktop log.")


def register(home):
    from app import first_run, host
    from scripts import checkpoint
    from macos.desktop import private_scratch
    import tempfile
    os.environ["TMPDIR"] = tempfile.tempdir = private_scratch(home)
    catalog = (home / "first-model.toml").read_text()
    h = host.Host(home)
    if h.set_up():
        raise ValueError("The registry is already configured.")
    h.storage.mkdir(mode=0o700, exist_ok=True)
    models = h.storage / "models.toml"
    if not models.exists():
        first_run.write(models, catalog)
    if models.read_text() != catalog:
        raise ValueError("An existing model list must not be replaced.")
    # Keep Own computer a per-run choice in the original Runs editor.
    defaults = first_run.NEW_RUN["draft"]
    choice = dict(name=defaults["name"], opening=None, pause_minutes=defaults["max_sleep_seconds"] // 60)
    expected = first_run.approved(home, choice)
    folder = home / "life"
    if not folder.exists():
        if not first_run.ready(home):
            first_run.prepare(home, choice)
        (home / first_run.FOLDER).rename(folder)
    if hashlib.sha256((folder / "life.toml").read_bytes()).hexdigest() != expected:
        raise ValueError("The prepared run does not match its approved settings.")
    h.application.approved_first = expected
    with h.viewer(folder, h.storage, choice["name"], backend=checkpoint, application=h.application) as opened:
        if not opened.page.runs or not h.set_up():
            raise RuntimeError("Could not open the managed viewer.")
    (home / "first-model.toml").unlink()


if __name__ == "__main__":
    from mac_window import ROOT
    os.umask(0o077)
    if sys.argv[1:] == ["register"]:
        register(ROOT)
    else:
        try:
            values = json.load(sys.stdin)
            if values.get("accepted") is not True:
                raise ValueError("Read and accept the setup terms before installing.")
            if (ROOT / "first-model.toml").is_file():
                register(ROOT)
            else:
                configure(ROOT, values)
        except Exception as error:
            print(str(error) if isinstance(error, (ValueError, RuntimeError)) else
                  "Setup could not finish. Check available space, your connection and the desktop log.")
            raise
