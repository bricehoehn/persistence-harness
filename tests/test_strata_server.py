"""Adding the model a server on this PC holds, and what cancelling a model leaves. No server, no
graphics card and no model is needed: the server's answers are stand-ins."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from app import models, ours, servers
from harness import own_engine

URL = "http://127.0.0.1:47831/v1"
ROWS = [{"what": "Tool calls", "state": "works", "text": "a"}, {"what": "Thinking", "state": "limits", "text": "b"}]


class Strata:
    """Answers as a server with these models does, when the key is right."""

    def __init__(self, *held, key="right"):
        self.held, self.key, self.asked = held, key, []

    def ask(self, url, model, context, vision, secret=""):
        self.asked.append((url, model, context, secret))
        if secret != self.key:
            return False, "The server wants a key.", {"good": False}
        if not model:
            return True, "\n".join(self.held), {"good": True}
        asks = {"url": url, "model": model, "context": context, "vision": vision}
        return True, "Works", {"good": True, "asks": asks, "found": {"usage": True}, "rows": ROWS}


class FromAServer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        (self.data / "storage").mkdir()

    def models(self, strata, at_work=str, told=131072):
        out = servers.Outside(ask=strata.ask, holds=lambda *_: told, stop=lambda: None)
        return models.Models(self.data, outside=models.Outside(at_work=at_work, servers=out))

    def add(self, of, **given):
        status, said = of.answer("POST", "/api/models/server", {"url": URL, **given})
        until = time.monotonic() + 20
        while of.server.working() and time.monotonic() < until:
            time.sleep(0.01)
        return status, said, of.server.shown()

    def listed(self):
        file = self.data / "storage/models.toml"
        return tomllib.loads(file.read_text("utf-8"))["profiles"] if file.is_file() else []

    def test_what_is_loaded_comes_into_the_list(self):
        of = self.models(Strata("first"))
        status, _, now = self.add(of, key="right")
        self.assertEqual((status, now["state"]), (200, "done"), now)
        (row,) = self.listed()
        self.assertEqual((row["model"], row["context_tokens"], row["inference"]), ("first", 131072, "openai-vision"))
        own_engine.read(Path(row["engine_file"]), row["engine_sha256"])
        self.assertNotIn("right", str(now) + (self.data / "storage/models.toml").read_text("utf-8"))

    def test_the_key_is_typed_once_and_the_next_model_is_one_more(self):
        self.add(self.models(Strata("first")), key="right")
        before = self.listed()
        of = self.models(strata := Strata("second"))
        self.assertTrue(of.server.shown()["key"])
        self.assertEqual(self.add(of)[2]["state"], "done")
        self.assertEqual({one[3] for one in strata.asked}, {"right"})
        self.assertEqual(self.listed()[:1], before)
        self.assertEqual([row["model"] for row in self.listed()], ["first", "second"])

    def test_the_key_goes_to_no_other_server(self):
        self.add(self.models(Strata("first")), key="right")
        of = self.models(strata := Strata("first"))
        self.assertEqual(self.add(of, url="http://127.0.0.1:8080")[2]["state"], "failed")
        self.assertEqual({one[3] for one in strata.asked}, {""})

    def test_the_same_model_again_makes_no_second_entry(self):
        for _ in range(2):
            self.add(self.models(Strata("first")), key="right")
        self.assertEqual(len(self.listed()), 1)

    def test_nothing_loaded_a_wrong_key_and_several_models(self):
        self.assertEqual(self.add(self.models(Strata()), key="right")[2]["text"], servers.NONE_LOADED)
        self.assertEqual(self.add(self.models(Strata("a")), key="wrong")[2]["state"], "failed")
        now = self.add(self.models(Strata("a", "b")), key="right")[2]
        self.assertEqual((now["state"], now["models"]), ("choose", ["a", "b"]))
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.add(self.models(Strata("a", "b")), key="right", model="b")[2]["state"], "done")
        self.assertEqual([row["model"] for row in self.listed()], ["b"])

    def test_not_beside_a_run_and_not_without_encryption_to_the_internet(self):
        of = self.models(strata := Strata("a"), at_work=lambda: "Night test")
        self.assertEqual(self.add(of)[0], 409)
        of = self.models(strata)
        self.assertEqual(self.add(of, url="http://8.8.8.8:8080/v1")[0], 409)
        self.assertEqual(strata.asked, [])

    def test_a_server_on_another_pc_comes_into_the_list(self):
        now = self.add(self.models(Strata("a")), url="http://192.168.1.20:8080/v1", key="right")[2]
        self.assertEqual(now["state"], "done", now)
        self.assertEqual([row["server_url"] for row in self.listed()], ["http://192.168.1.20:8080/v1"])

    def test_the_size_is_what_the_server_says_or_what_is_typed(self):
        for told, typed, used in ((262144, None, 262144), (1000000, None, 262144), (100000, None, 100000), (None, None, 32768),
                                  (1000000, 400000, 400000), (262144, 65536, 65536), (None, 200000, 200000)):
            with self.subTest(told=told, typed=typed):
                strata = Strata("a")
                now = self.add(self.models(strata, told=told), key="right", context=typed)[2]
                self.assertEqual((now["state"], strata.asked[-1][2]), ("done", used), now)
                self.assertIn(f"{used:,}", now["text"])
                self.assertEqual(self.listed()[-1]["context_tokens"], used)

    def test_a_size_the_server_does_not_give_is_refused_before_the_test(self):
        now = self.add(self.models(strata := Strata("a"), told=65536), key="right", context=131072)[2]
        self.assertEqual(now["state"], "failed")
        self.assertIn("65,536", now["text"])
        self.assertEqual([one[1] for one in strata.asked], [""])
        for wrong in (1000, 2**31, True, "65536", 65536.5):
            with self.subTest(wrong):
                self.assertEqual(self.add(self.models(strata), key="right", context=wrong)[0], 409)
        self.assertEqual(self.listed(), [])


class WhatAServerSays(unittest.TestCase):
    """The size in /v1/models, under the names that servers give it."""

    def said(self, **row):
        class Answers(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"data": [{"id": "other", "context_length": 5}, {"id": "a", **row}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Answers) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                return servers.holds(f"http://127.0.0.1:{server.server_port}/v1", "a", "")
            finally:
                server.shutdown()

    def test_each_name_is_read_and_what_is_loaded_goes_first(self):
        self.assertEqual(self.said(max_model_len=262144, owned_by="omlx"), 262144)
        self.assertEqual(self.said(context_length=100000), 100000)
        self.assertEqual(self.said(max_model_len=262144, loaded_context_length=40000), 40000)
        self.assertEqual(self.said(context_length=None, max_model_len=70000), 70000)

    def test_nothing_usable_is_none(self):
        for row in ({}, {"max_model_len": None}, {"max_model_len": "262144"}, {"max_model_len": 0}):
            with self.subTest(row):
                self.assertIsNone(self.said(**row))


class WhatStays(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.home = self.data / "engine/b1-llama"
        self.home.mkdir(parents=True)
        for name in ("a.dll", "llama-server.exe"):
            (self.home / name).write_bytes(b"x")
        ours.whole(self.home)
        out = models.Outside(place=lambda: SimpleNamespace(engine=None))
        self.of = models.Models(self.data, outside=out)
        self.of.__dict__["kept"]["jobs"] = []

    def clean(self):
        big = type(self.of)._big
        type(self.of)._big = property(lambda of: of.data)
        try:
            self.of._clean({self.home / "llama-server.exe"})
        finally:
            type(self.of)._big = big

    def names(self):
        return sorted(one.name for one in self.home.glob("*")) if self.home.exists() else []

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_an_engine_in_use_stays_whole(self):
        before = self.names()
        hold = "import sys; f = open(sys.argv[1], 'rb'); print('on', flush=True); sys.stdin.read()"
        with subprocess.Popen([sys.executable, "-c", hold, str(self.home / "a.dll")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as other:
            other.stdout.readline()
            self.clean()
            self.assertEqual(self.names(), before)
            other.stdin.close()
        self.clean()
        self.assertEqual(self.names(), [])

    def test_cancelling_a_model_never_names_its_engine(self):
        plan = SimpleNamespace(copies=(), file=None, engine="llama", nemo=False, strata=False,
                               wanted=lambda _tools: [], engine_folder=lambda _parts: self.home)
        self.of._review = lambda _ask: SimpleNamespace(plan=plan)
        self.assertEqual(self.of._left_by({"ask": {}}, engine=False), set())
        self.assertEqual({one.parent for one in self.of._left_by({"ask": {}})}, {self.home})


if __name__ == "__main__":
    unittest.main()
