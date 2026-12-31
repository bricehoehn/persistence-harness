"""Paired inference with disposable locks and simulated servers only."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

import httpx

from harness import own_engine, peers, power, shared_engine
from harness.config import Settings
from harness.server import LlamaServer, ServerFailed
from harness.stops import StopRequested


def settings(mode, url="http://127.0.0.1:8080"):
    return Settings(Path("data"), Path("world"), together=mode, server_url=url)


def engine(*args, exe="basalt.exe"):
    return own_engine.Engine(
        {"url": "http://127.0.0.1:8080/v1", "context": 65536},
        {"program": exe, "args": ["serve", "{model}", *args], "model_file": "a.gguf", "folder": ""},
    )


class PairedInference(unittest.TestCase):
    def test_launch(self):
        base = engine()
        before = base.text()
        self.assertEqual(own_engine.sharing_digest(base.digest, None), base.digest)
        keys = set()
        for mode in (None, True, False):
            keys.add(own_engine.sharing_digest(base.digest, mode))
            server = own_engine.OwnEngine(settings(mode), base)
            count = "2" if mode else "1"
            extra = [] if mode is None else ["--max-running", count]
            self.assertEqual(server.command(), base.line() + extra)
            if mode is not None:
                changed = engine("--max-running", "4")
                self.assertEqual(own_engine.pair_line(changed, mode), server.command())
                joined = own_engine.pair_line(engine("--max-running=4"), mode)
                self.assertEqual(joined, base.line() + ["--max-running=" + count])
        self.assertEqual(len(keys), 3)
        self.assertEqual(base.text(), before)
        args = ("-c", "{context}", "-np", "1")
        llama = engine(*args, exe="llama-server.exe")
        twice = ["-c", str(2 * llama.asks["context"]), "-np", "2"]
        self.assertEqual(own_engine.pair_line(llama, True)[-4:], twice)
        self.assertEqual(own_engine.pair_line(llama, False), llama.line())
        other = engine(exe="other-basalt.exe")
        self.assertEqual(own_engine.pair_line(other, True), other.line())
        for args in (["--max-running"], ["--max-running", "--gpu"], ["--max-running=1"] * 2):
            with self.assertRaises(own_engine.EngineFileError):
                own_engine.pair_line(engine(*args), True)

    def test_slots(self):
        s = settings(True)
        with self.assertRaisesRegex(ServerFailed, "private slot"):
            LlamaServer(s).command()
        server = own_engine.OwnEngine(s, engine(exe="llama-server.exe"))
        for slots, size, ok in ((1, 2, False), (2, 0.5, False), (2, 1, True), (None, 2, False)):
            props = {"total_slots": slots,
                     "default_generation_settings": {"n_ctx": int(s.context_tokens * size)}}
            response = httpx.Response(200, json=props, request=httpx.Request("GET", server.base_url))
            with patch.object(httpx, "get", return_value=response):
                if ok:
                    server._check_slots()
                else:
                    with self.assertRaises(ServerFailed):
                        server._check_slots()

    def test_wait(self):
        stop, queued = Event(), Event()
        lock, order = power._lock_one, []
        a, b = settings(False), settings(False, "http://localhost:8080/v1")

        def observe(path, deadline):
            fd = lock(path, deadline)
            if path.suffix == ".next" and fd is not None:
                queued.set()
            return fd

        def enter(label):
            with shared_engine.reply_turn(b, stop.is_set):
                order.append(label)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(peers, "home", return_value=Path(tmp)),
            patch.object(power, "_lock_one", observe),
            ThreadPoolExecutor(2) as pool,
        ):
            try:
                with shared_engine.reply_turn(a, stop.is_set):
                    for mode in (True, None):
                        with shared_engine.reply_turn(settings(mode), stop.is_set):
                            pass
                    queued.clear()
                    waiting = pool.submit(enter, "cancelled")
                    self.assertTrue(queued.wait(3))
                    stop.set()
                    with self.assertRaises(StopRequested):
                        waiting.result(3)
                    stop.clear()
                    queued.clear()
                    first = pool.submit(enter, "first")
                    self.assertTrue(queued.wait(3))
                    second = pool.submit(enter, "second")
                    self.assertFalse(first.done())
                first.result(3)
                second.result(3)
                self.assertEqual(order, ["first", "second"])
                with self.assertRaises(ValueError), shared_engine.reply_turn(a, stop.is_set):
                    raise ValueError("interrupted")
                pool.submit(enter, "third").result(3)
            finally:
                stop.set()


if __name__ == "__main__":
    unittest.main()
