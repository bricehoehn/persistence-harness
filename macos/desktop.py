"""Bind the original app's run manager to the macOS window."""
import os
import re
import subprocess
import stat
import tempfile
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

from app import front, host, models, own
from . import context_service
from scripts import checkpoint
from harness.run_machine import RunMachine


class LocalPeers:
    def ours(self, port, to):
        # Mirror the Windows host's same-account check. Match the client end
        # of this particular loopback connection, never the server's listener.
        try:
            result = subprocess.run(
                ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()),
                 "-iTCP@127.0.0.1:" + str(to), "-Fn"],
                capture_output=True, timeout=3, check=True)
            wanted = f"n127.0.0.1:{port}->127.0.0.1:{to}".encode()
            return wanted in result.stdout.splitlines()
        except (OSError, subprocess.SubprocessError):
            return False


class MacMachine(RunMachine):
    def problem(self):
        if self.root is None:
            return "The virtual machine has not been set up on this Mac."
        return super().problem()


class Handler(front.Handler):
    def _route(self):
        # The installed shell receives a single-use ticket through its pipe.
        if self.command == "GET" and re.fullmatch(r"/\?t=[A-Za-z0-9_-]{43}", self.path):
            self.path = front.ENTER + "?ticket=" + self.path[4:]
        return super()._route()


class MacFront(front.Front):
    # Permit restart during TCP TIME_WAIT. No SO_REUSEPORT. A second
    # listener cannot take the same loopback address and port.
    allow_reuse_address = True
    peer_checker = LocalPeers

    def server_bind(self):
        ThreadingHTTPServer.server_bind(self)


def model_page(h, method, path, body, asker):
    if (method, path) == ("GET", "/api/models/list"):
        with h.models._turn:
            rows = [dict(row) for row in h.models._rows()]
            for row in rows:
                if (h.data / "engine.plist").is_file() and not row["own"] and (
                        h.data.parent / "Qwen Local" / "models").is_dir():
                    row["own"] = [str(h.data.parent / "Qwen Local" / "models")]
            return 200, dict(models=rows, adding=[], offers=[], engine_free="",
                             folders=dict(opened=h.models._opened(), suggested=h.models._suggested()))
    if method == "GET" and path == "/api/models/files":
        return h.models.answer(method, path, body, asker)
    return 409, {"error": "Use your local model server to manage its models on this Mac."}


def unavailable(*_):
    return 409, {"error": "This Windows service is unavailable on this Mac."}


def private_scratch(root):
    # macOS gives apps a /var/... TMPDIR. /var is a symlink and the shared
    # checkpoint validator correctly refuses a redirected path. Give both
    # the host and children a private, direct path outside all run folders.
    path = root / "scratch.noindex"
    path.mkdir(mode=0o700, exist_ok=True)
    info = checkpoint._ordinary(path)
    if (info is None or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise RuntimeError("The private checkpoint workspace is unavailable.")
    checkpoint._local(path)
    return str(path)


@contextmanager
def desktop(root, port):
    os.environ["TMPDIR"] = tempfile.tempdir = private_scratch(root)
    h = host.Host(root)
    if not h.set_up():
        raise RuntimeError("The local run has not been registered.")
    service = MacFront(port, h.page, {}, h._words, handler=Handler)
    h.front = service
    service.managed_host = h
    from app.hardware import machine_size
    from harness.startwindow import this_pc
    pc = this_pc()
    size = machine_size(pc["cpus"], pc["memory_mb"] / 1024 if pc["memory_mb"] else None)
    h.application.machine = MacMachine({**h.application.machine._more, "machine_profile":size})
    h.application.address = service.origin
    h.application.local_context = lambda values: context_service.inspect(root, values)
    # Keep model setup and Windows-only maintenance separate from the
    # registry. Run operations, prompts, templates and switches use ui.managed.
    def now(*_):
        return 200, dict(asking=[], update=None, loading=h._loading(), quitting=False)
    def app_info(method, *args):
        if method != "GET":
            return unavailable()
        info = h._own()
        info.lacking = lambda *_: []
        info.signs_in = lambda *_: False
        info.product = {**info.product, "update_address": ""}
        return 200, info.look()
    service.hosted = {
        "/api/models/context-restart": lambda method, path, body, asker: context_service.request(
            h, method, body, asker),
        **dict.fromkeys(models.ROUTES, lambda *args: model_page(h, *args)),
        **dict.fromkeys(own.ROUTES, unavailable),
        **dict.fromkeys(host.cloud_models.ROUTES, unavailable),
        host.NOW: now, own.ROUTE: app_info,
    }
    with service, h.viewer(root / "life", h.storage, None, backend=checkpoint,
                           application=h.application) as opened:
        h.opened = opened
        yield service
