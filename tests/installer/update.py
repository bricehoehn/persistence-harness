"""An update from one installed version to the next on an empty Windows machine, as a user gets it: the
real installers, launcher, window program and page, with a release page of this very PC and a throwaway key.
First what must be refused, each time with the old version still in use: a text signed with another key, and an
installer that is not the signed one. For a throwaway machine only (GitHub's).

    python update.py <old setup.exe> <folder with the new setup.exe and update.json> <product.json> <key> <cert> <cert key>
"""

import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("This is only for a throwaway machine at GitHub.")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "from-source"))
import night  # noqa: E402

OLD, NEW, PRODUCT, KEY, CERT, CERT_KEY = map(Path, sys.argv[1:])
product = json.loads(PRODUCT.read_text("utf-8"))
NAME, NEXT = product["name"], product["version"]
LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME, DATA = LOCAL / "Programs" / NAME, LOCAL / NAME
PAGE = Path(os.environ["RUNNER_TEMP"]) / "page"
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def good(what: str, true: bool) -> None:
    print("ok   " if true else "FAIL ", what, flush=True)
    if not true:
        for log in sorted((DATA / "logs").glob("*")):
            print("----", log.name, "\n", log.read_text("utf-8", "replace")[-3000:])
        os._exit(1)


def until(what: str, look, seconds: float = 90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if (found := look()) is not None:
                return found
        except (OSError, ValueError, KeyError, night.Refused, night.HTTPException):
            pass
        time.sleep(1)
    good(f"in time: {what}", False)


def sign(key: Path) -> None:
    """The commands of sign-on-mac.command."""
    raw = PAGE / "raw"
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out", raw, LATEST / "update.json"], check=True)
    subprocess.run(["openssl", "base64", "-A", "-in", raw, "-out", LATEST / "update.json.sig"], check=True)


def current() -> list[str]:
    return (HOME / "current.txt").read_text("utf-8").split()


def asked(act: str, done) -> dict:
    """What the page is told after `act`, once `done` says that it stands."""
    program._page("POST", "/api/app/update", {"act": act})

    def look():
        said = program._page("GET", "/api/app/update")[1]
        return said if done(said) else None

    return until(act, look)


LATEST, RELEASE = PAGE / "releases/latest/download", PAGE / f"releases/download/v{NEXT}"
for folder in (LATEST, RELEASE):
    folder.mkdir(parents=True)
shutil.copy(NEW / "update.json", LATEST)
setup = next(NEW.glob("*.exe"))
served = RELEASE / setup.name
shutil.copy(setup, served)

server = ThreadingHTTPServer(("127.0.0.1", 8443), partial(SimpleHTTPRequestHandler, directory=PAGE))
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(CERT, CERT_KEY)
server.socket = context.wrap_socket(server.socket, server_side=True)
threading.Thread(target=server.serve_forever, daemon=True).start()

good("the old version installs", subprocess.run([OLD, *SILENT], timeout=300).returncode == 0)
before = current()
subprocess.Popen([HOME / f"{NAME}.exe", "--hidden"])
program = night.Program(DATA)
night.hw.data_folder = lambda: DATA
until("the old version answers", lambda: program.up() or None)
(DATA / "mine.txt").write_text("kept")
until("the window's program is heard", lambda: program._page("POST", "/api/app/update", {"act": "later"}) and True)

wrong = PAGE.parent / "wrong.pem"
subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", wrong], check=True, capture_output=True)
sign(wrong)
said = asked("look", lambda it: it["said"])
good(f"signed with another key, it is not offered: {said['said']}", "not the maker" in said["said"] and not (said["update"] or {}).get("version"))

sign(KEY)
whole = served.read_bytes()
served.write_bytes(whole[:-1] + bytes([whole[-1] ^ 1]))
said = asked("look", lambda it: (it["update"] or {}).get("state") == "offer")
good(f"signed with the right key, {NEXT} is offered", said["update"]["version"] == NEXT)
said = asked("now", lambda it: (it["update"] or {}).get("state") == "failed")
good(f"another installer than the signed one is refused: {said['update']['words']}", "not the one its maker named" in said["update"]["words"])
good("the old version is still in use", current() == before)

served.write_bytes(whole)
program._page("POST", "/api/app/update", {"act": "now", "run": ""})
until("the new version is in use, and the way back is closed", lambda: current() == [f"app-{NEXT}"] or None, 240)
good(f"{before[0]} was updated to app-{NEXT} and has shown that it works", True)
fresh = night.Program(DATA)
until("the new version answers", lambda: fresh.up() or None)
program = fresh
good("the data is still there", (DATA / "mine.txt").read_text() == "kept")
said = asked("look", lambda it: it["said"])
good(f"no newer one is found afterwards: {said['said']}", "No newer" in said["said"])
gone = subprocess.run([HOME / f"app-{NEXT}" / "Host.exe", "--quit"], timeout=300)
good("it quits when asked", gone.returncode == 0)
