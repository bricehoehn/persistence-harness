"""A model server on this PC, on another one or online: which addresses are taken, and that one
with a key is talked to and nothing else. The server is a stand-in on this PC."""
import json
import ssl
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from app import setup
from harness import approval_session, endpoint, own_engine
from harness.config import Settings
from harness.model import ModelFatal, ModelUnavailable

ASKS = {"model": "mistral", "context": 32768, "vision": False}


def settings(url):
    return Settings(Path("data"), Path("world"), **endpoint.profile(url, "mistral", 32768, False))


class Addresses(unittest.TestCase):
    def test_taken(self):
        for url, base in {
            "http://127.0.0.1:8080/v1": "http://127.0.0.1:8080",
            "http://localhost:8080": "http://127.0.0.1:8080",
            "http://192.168.222.111:8080/v1": "http://192.168.222.111:8080",
            "http://10.0.0.5:1234/v1/": "http://10.0.0.5:1234",
            "http://172.27.80.1:8080/v1": "http://172.27.80.1:8080",
            "http://100.93.104.84:8080/v1": "http://100.93.104.84:8080",
            "https://api.example.com/v1": "https://api.example.com",
            "https://openrouter.ai/api/v1": "https://openrouter.ai/api",
        }.items():
            with self.subTest(url):
                self.assertEqual(endpoint.origin(url), base)
                self.assertEqual(settings(url).server_url, base + "/v1")
                endpoint.validate(settings(url))
                own_engine.make({"url": url, **ASKS}, None)

    def test_refused(self):
        for url in ("http://172.0.0.1:8080/v1", "http://8.8.8.8:8080/v1", "http://example.com/v1",
                    "http://100.128.0.1:80", "http://a:b@192.168.1.2:80/v1", "ftp://192.168.1.2/v1", "192.168.1.2:80", ""):
            with self.subTest(url), self.assertRaises(ValueError):
                endpoint.origin(url)

    def test_a_typing_mistake_is_answered_with_this_pcs_number(self):
        with self.assertRaisesRegex(ValueError, r"http://127\.0\.0\.1:8080/v1 for this PC"):
            endpoint.origin("http://172.0.0.1:8080/v1")

    def test_a_program_that_is_started_here_still_answers_here_only(self):
        start = {"program": "C:\\a.exe", "args": [], "folder": "", "model_file": "", "seconds": 9}
        for url in ("http://192.168.1.20:8080/v1", "https://api.example.com/v1"):
            asks = {"url": url, **ASKS}
            with self.subTest(url), self.assertRaises(own_engine.EngineFileError):
                own_engine.make(asks, start)
            with self.subTest(url), self.assertRaises(ValueError):
                own_engine._checked({"version": 1, "asks": asks, "start": start, "found": {}})

    def test_asking_before_a_tool_call_works_with_another_pc_and_is_unchanged_for_the_cloud(self):
        def run(url, cloud):
            policy = SimpleNamespace(rules=[("a", "ask")])
            return SimpleNamespace(world="none", lock_settings=True, tool_policy=policy, server_url=url, cloud=cloud)
        self.assertTrue(approval_session.eligible(run("http://192.168.1.20:8080/v1", False)))
        self.assertFalse(approval_session.eligible(run("https://api.example.com/v1", True)))


class Page(unittest.TestCase):
    def see(self, url):
        one = object.__new__(setup.Setup)
        one.kept = {"test": {"state": "failed", "text": "401", "for": {}}, "values": {}}
        one.out = SimpleNamespace(tools=SimpleNamespace(parts={}))
        one._keep_model = None
        looks = {"hardware": {"engine_parts": ["x"]}}
        with (
            mock.patch.multiple(setup.Setup, _kind=mock.Mock(), _model=mock.Mock(), _server=mock.Mock(return_value=True),
                                _proposed_engine=mock.Mock(), _mine=mock.Mock(return_value=[])),
            mock.patch.object(setup.strata, "runs_on", return_value=("", "")),
        ):
            return one._see_engine({"url": url, **ASKS}, looks)

    def test_an_earlier_failure_does_not_stand_beside_an_address_that_is_refused(self):
        shown, problems, _ = self.see("http://172.0.0.1:8080/v1")
        self.assertEqual((shown["test"], [one["field"] for one in problems]), (None, ["url"]))

    def test_it_stays_with_a_good_address(self):
        shown, problems, _ = self.see("http://192.168.1.20:8080/v1")
        self.assertEqual((shown["test"]["text"], problems), ("401", []))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.asked.append((self.path, self.headers.get("Authorization")))
        good = self.headers.get("Authorization") == "Bearer right"
        body = json.dumps({"data": [{"id": "mistral"}]} if good else {"error": "no"}).encode()
        self.send_response(200 if good else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Talking(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.asked = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def client(self, key):
        """A client of another PC's address, led to the stand-in."""
        port = self.server.server_address[1]
        client = endpoint.EndpointModel(settings("http://192.168.1.20:8080/v1"), api_key=lambda: key)
        self.addCleanup(client.http.close)
        self.assertEqual(client.url, "http://192.168.1.20:8080")
        client.url = f"http://127.0.0.1:{port}"
        return client

    def test_the_key_goes_with_the_request(self):
        self.assertEqual(self.client("right").models(), ["mistral"])
        self.assertEqual(self.server.asked, [("/v1/models", "Bearer right")])

    def test_a_wrong_key_is_named_as_that(self):
        with self.assertRaisesRegex(ModelFatal, "401: The server did not accept the key"):
            self.client("wrong").models()


class Encrypted(unittest.TestCase):
    def test_a_stop_cuts_the_encrypted_connection_too(self):
        held = [False]
        made = []
        real = httpx.create_ssl_context
        with mock.patch.object(httpx, "create_ssl_context", side_effect=lambda **k: made.append(real(**k)) or made[-1]):
            client = endpoint.EndpointModel(settings("https://api.example.com/v1"), held=lambda: held[0])
        self.addCleanup(client.http.close)
        self.assertEqual(made[0].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(made[0].check_hostname)
        sock = mock.Mock(spec=["close"])
        with mock.patch("socket.socket.shutdown") as shut:
            client._see(sock)
            shut.assert_not_called()
            held[0] = True
            with self.assertRaises(ModelUnavailable):
                client._see(sock)
            shut.assert_called_once()
        sock.close.assert_called_once()
        self.assertIsNot(made[0].sslsocket_class, ssl.SSLSocket)


if __name__ == "__main__":
    unittest.main()
