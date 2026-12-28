"""Host the local managed UI. Only a user action in the UI starts a run."""
import os
import json
import plistlib
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
RELEASE = SOURCE / "mac-runtime.json"
CONFIG = json.loads(RELEASE.read_text()) if RELEASE.exists() else {}
ROOT = SOURCE.parents[2] if CONFIG else SOURCE.parent
PREVIEW = CONFIG.get("preview", False)
DOMAIN = f"gui/{os.getuid()}"
SOCKET = ROOT / "native.sock"
PORT = 8772 if PREVIEW else 8771
LABEL = "local.persistence-harness.preview" if PREVIEW else "local.persistence-harness.native"
URL_PREFIX = f"http://127.0.0.1:{PORT}/?t=".encode("ascii")


def idle(server):
    """Only hand off the control window after every run and VM is idle."""
    from harness import power
    page = server.managed_host.page()
    if not page or not page.runs or page.runs.starting.working:
        return False
    if page.life.harness_alive() or power.running_lives() != []:
        return False
    if (ROOT / "machine").exists():
        vm = power.VmPaths.at(ROOT / "machine")
        return (power._machine_processes(vm).absent and power.supervisor_absent(vm)
                and power.way_out_absent(vm))
    return True


def handover():
    """An older version stays in charge while busy. Do not send any run commands."""
    if not CONFIG or not SOCKET.exists():
        return True
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        try:
            sock.connect(str(SOCKET))
        except (ConnectionRefusedError, FileNotFoundError):
            return True
        sock.sendall(b"V")
        version = sock.makefile("rb").read(64)
    if version == CONFIG["commit"].encode("ascii"):
        return False
    if not re.fullmatch(rb"[a-f0-9]{40}", version):
        raise RuntimeError("Close the legacy installation before opening this one.")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(6)
        sock.connect(str(SOCKET))
        sock.sendall(b"U")
        if sock.recv(1) != b"Y":
            # A busy service keeps both its live connection and its launch configuration.
            return False
    target = DOMAIN + "/" + LABEL
    for _ in range(100):
        check = subprocess.run(["/bin/launchctl", "print", target], capture_output=True)
        if check.returncode:
            return True
        if not re.search(rb"(?m)^\s*pid = [0-9]+$", check.stdout):
            subprocess.run(["/bin/launchctl", "bootout", target], check=True)
            return True
        time.sleep(.1)
    raise RuntimeError("The prior control service is still closing.")


def window():
    from macos.desktop import desktop

    with desktop(ROOT, PORT) as server, socket.socket(socket.AF_UNIX) as listener:
        def requests():
            while True:
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(3)
                    try:
                        action = conn.recv(1)
                        if action == b"V" and CONFIG:
                            conn.sendall(CONFIG["commit"].encode("ascii"))
                        elif action == b"U" and CONFIG:
                            if not idle(server):
                                conn.sendall(b"N")
                                continue
                            conn.sendall(b"Y")
                            server.shutdown()
                            return
                        elif action == b"W":
                            conn.sendall(URL_PREFIX + server.ticket().encode("ascii"))
                    except Exception as error:
                        print(type(error).__name__, file=sys.stderr)

        SOCKET.unlink(missing_ok=True)
        listener.bind(str(SOCKET))
        listener.listen(4)
        threading.Thread(target=requests, daemon=True).start()
        server.serve_forever()


def ensure_job(label, plist):
    target = DOMAIN + "/" + label
    cmd = ["/bin/launchctl"]
    result = subprocess.run(cmd + ["print", target], capture_output=True)
    if result.returncode:
        subprocess.run(cmd + ["bootstrap", DOMAIN, str(plist)], check=True, stdout=subprocess.DEVNULL)
    elif not re.search(rb"(?m)^\s*pid = [0-9]+$", result.stdout):
        subprocess.run(cmd + ["kickstart", target], check=True, stdout=subprocess.DEVNULL)


def connect():
    # No login item. Both services belong to the user session, independent of
    # the WebKit process. Keep controls accessible if an engine fails to load.
    try:
        if (ROOT / "engine.plist").is_file():
            ensure_job("local.persistence-harness.engine", ROOT / "engine.plist")
    except (OSError, subprocess.CalledProcessError):
        print("Could not launch the local model service", file=sys.stderr)
    replace = handover()
    plist = ROOT / "native.plist"
    config = dict(
        Label=LABEL, RunAtLoad=True,
        ProgramArguments=[sys.executable, "-u", str(SOURCE / "mac_window.py"), "serve"],
        WorkingDirectory=str(SOURCE), StandardOutPath="/dev/null",
        StandardErrorPath=str(ROOT / "logs/native.log"),
        EnvironmentVariables=dict(PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                                  HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
                                  PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1"),
    )
    if replace:
        # A loaded but exited job can still point to the previous runtime.
        # Remove only an idle job, never a running service.
        if CONFIG and plist.exists() and plistlib.loads(plist.read_bytes()).get(
                "ProgramArguments") != config["ProgramArguments"]:
            target = DOMAIN + "/" + LABEL
            found = subprocess.run(["/bin/launchctl", "print", target], capture_output=True)
            if not found.returncode:
                if re.search(rb"(?m)^\s*pid = [0-9]+$", found.stdout):
                    raise RuntimeError("The control service is still starting. Try again.")
                subprocess.run(["/bin/launchctl", "bootout", target], check=True)
        staged = plist.with_suffix(".plist.tmp")
        staged.write_bytes(plistlib.dumps(config))
        staged.replace(plist)
        ensure_job(LABEL, plist)
    for _ in range(100):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(4)
            try:
                sock.connect(str(SOCKET))
            except (ConnectionRefusedError, FileNotFoundError):
                time.sleep(.12)
                continue
            sock.sendall(b"W")
            with sock.makefile("rb") as stream:
                url = stream.read(256)
            if not url.startswith(URL_PREFIX) or not re.fullmatch(b"[a-zA-Z0-9_-]{43}", url[len(URL_PREFIX):]):
                raise RuntimeError("Unexpected local address")
            # Private pipe directly into the app. Never pass keys in arguments.
            sys.stdout.buffer.write(url)
            return
    raise RuntimeError("The local window did not respond")


if __name__ == "__main__":
    os.umask(0o077)
    if os.geteuid() == 0 or ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
        sys.exit("This setup needs a private application support folder under your own login.")
    if sys.argv[1:] == ["serve"]:
        window()
    elif sys.argv[1:] == ["connect"] and not sys.stdout.isatty():
        connect()
    else:
        sys.exit(2)
