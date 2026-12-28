"""The relay as it is, asked over HTTP on this PC: who gets in, what it keeps and for how long, and
what it does with requests nobody honest makes."""
import base64
import hashlib
import http.client
import json
import socket
import subprocess
import sys
import threading
import time
import unittest

from made_up_peers import ACCESS, ROOT, MadeUpRelay, folder, relay_program

A, B, JOIN = "side-a-token", "side-b-token", "join-token"


def mark(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Asked(unittest.TestCase):
    settings = {}

    def setUp(self):
        self.relay = MadeUpRelay(self, **self.settings)

    def ask(self, method, path, said=None, token="", body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.relay.port, timeout=10)
        try:
            given = body if body is not None else None if said is None else json.dumps(said)
            c.request(method, path, given, (headers or {}) | (
                {"Authorization": f"Bearer {token}"} if token else {}))
            answer = c.getresponse()
            return answer.status, json.loads(answer.read() or b"{}")
        finally:
            c.close()

    def room(self, *, joined=True, life=3600):
        status, got = self.ask("POST", "/v1/rooms", {"side": mark(A), "join": mark(JOIN), "expires_in": life}, ACCESS)
        self.assertEqual(status, 200, got)
        self.at = f"/v1/rooms/{got['room']}"
        if joined:
            self.assertEqual(self.join()[0], 200)
            self.fetched(A, take=True)
        return self.at

    def join(self, token=JOIN, side=B):
        hello = base64.b64encode(b"hello").decode()
        return self.ask("POST", f"{self.at}/join", {"join": token, "side": mark(side), "hello": hello})

    def put(self, token, body):
        return self.ask("POST", f"{self.at}/messages", token=token, body=body)

    def fetched(self, token, *, take=False, wait=0):
        status, got = self.ask("GET", f"{self.at}/messages?wait={wait}", token=token)
        self.assertEqual(status, 200, got)
        if take:
            self.ask("POST", f"{self.at}/ack", {"ids": [m["id"] for m in got["messages"]]}, token)
        return [base64.b64decode(m["body"]) for m in got["messages"]]


class WhoGetsIn(Asked):
    def test_only_the_access_key_makes_a_room(self):
        for key in ("", "wrong", ACCESS + "x", ACCESS[:-1]):
            self.assertEqual(self.ask("POST", "/v1/rooms", {"side": mark(A), "join": mark(JOIN), "expires_in": 3600}, key)[0], 401)

    def test_many_wrong_keys_are_put_off_and_do_not_shut_out_a_connection(self):
        self.room(joined=False)
        for _ in range(relay_program.WRONG_TRIES):
            self.ask("POST", "/v1/rooms", {}, "wrong")
        self.assertEqual(self.ask("POST", "/v1/rooms", {}, "wrong")[0], 429)
        self.assertEqual(self.join()[0], 200)
        self.assertEqual(self.put(B, b"x")[0], 200)

    def test_an_invitation_lets_one_side_in_once(self):
        self.room(joined=False)
        self.assertEqual(self.join(token="guessed")[0], 410)
        self.assertEqual(self.join()[0], 200)
        self.assertEqual(self.join(side="third")[0], 410)
        self.assertEqual(self.ask("GET", f"{self.at}/messages", token="third")[0], 403)

    def test_an_old_invitation_lets_nobody_in(self):
        self.room(joined=False, life=600)
        self.relay.clock.now += 601
        self.assertEqual(self.join()[0], 410)

    def test_a_token_opens_its_own_room_only(self):
        first = self.room()
        status, got = self.ask("POST", "/v1/rooms", {"side": mark("c"), "join": mark("d"), "expires_in": 3600}, ACCESS)
        self.assertEqual(status, 200)
        for token in ("c", ACCESS, "", JOIN):
            for method, what, said in (("GET", "messages", None), ("POST", "messages", {}), ("POST", "ack", {"ids": [1]}), ("POST", "leave", {})):
                self.assertEqual(self.ask(method, f"{first}/{what}", said, token)[0], 403)

    def test_the_tokens_are_not_in_its_store(self):
        self.room()
        self.put(A, b"sealed")
        kept = b"".join(p.read_bytes() for p in self.relay.data.glob("relay.db*"))
        for token in (A, B, JOIN, ACCESS):
            self.assertNotIn(token.encode(), kept)


class WhatItKeeps(Asked):
    def test_in_order_until_they_are_taken_out(self):
        self.room()
        for k in range(5):
            self.assertEqual(self.put(A, b"m%d" % k)[0], 200)
        self.assertEqual(self.fetched(B), [b"m0", b"m1", b"m2", b"m3", b"m4"])
        self.assertEqual(self.fetched(B, take=True)[0], b"m0")
        self.assertEqual(self.fetched(B), [])
        self.assertEqual(self.fetched(A), [])

    def test_the_same_message_twice_is_kept_once(self):
        self.room()
        self.assertEqual([self.put(A, b"same")[1]["new"] for _ in range(2)], [True, False])
        self.assertEqual(self.fetched(B), [b"same"])

    def test_nobody_takes_out_what_is_for_the_other(self):
        self.room()
        self.put(A, b"for b")
        self.ask("POST", f"{self.at}/ack", {"ids": list(range(1, 100))}, A)
        self.assertEqual(self.fetched(B), [b"for b"])

    def test_a_restart_loses_nothing(self):
        self.room()
        self.put(A, b"before")
        self.relay.stop()
        self.relay.start()
        self.assertEqual(self.fetched(B), [b"before"])

    def test_for_the_time_that_is_set(self):
        self.room()
        self.put(A, b"old")
        self.relay.clock.now += self.relay.relay.s.keep + 1
        self.relay.relay.sweep(force=True)
        self.assertEqual(self.fetched(B), [])

    def test_a_clock_that_was_ahead_keeps_nothing_for_ever(self):
        self.room()
        self.relay.clock.now += 40 * 86400
        self.put(A, b"from the future")
        self.relay.clock.now -= 40 * 86400
        self.relay.relay.sweep(force=True)
        self.assertEqual(self.fetched(B), [b"from the future"])
        self.relay.clock.now += self.relay.relay.s.keep + 1
        self.relay.relay.sweep(force=True)
        self.assertEqual(self.fetched(B), [])

    def test_leaving(self):
        self.room()
        self.put(A, b"goodbye")
        self.put(B, b"never read")
        self.assertEqual(self.ask("POST", f"{self.at}/leave", {}, A)[0], 200)
        self.assertEqual(self.ask("GET", f"{self.at}/messages", token=A)[0], 403)
        self.assertEqual(self.put(B, b"more")[0], 410)
        self.assertEqual(self.fetched(B), [b"goodbye"])
        self.ask("POST", f"{self.at}/leave", {}, B)
        for table in ("rooms", "sides", "messages"):
            self.assertEqual(self.relay.relay.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_a_wait_ends_when_something_comes(self):
        self.room()
        got, began = [], time.monotonic()
        waits = threading.Thread(target=lambda: got.extend(self.fetched(B, wait=8)))
        waits.start()
        time.sleep(0.3)
        self.put(A, b"now")
        waits.join(5)
        self.assertEqual(got, [b"now"])
        self.assertLess(time.monotonic() - began, 4)


class Limits(Asked):
    settings = {"RELAY_MAX_MESSAGE_KB": "2", "RELAY_MAX_WAITING": "3", "RELAY_MAX_STORAGE_MB": "1", "RELAY_MAX_ROOMS": "2"}

    def test_the_size_of_a_message(self):
        self.room()
        self.assertEqual(self.put(A, b"x" * 2048)[0], 200)
        self.assertEqual(self.put(A, b"x" * 2049)[0], 413)

    def test_how_many_wait(self):
        self.room()
        self.assertEqual([self.put(A, b"%d" % k)[0] for k in range(4)], [200, 200, 200, 507])
        self.assertEqual(self.put(B, b"the other way still goes")[0], 200)

    def test_all_that_waits_together(self):
        self.room()
        self.relay.relay.s.storage = 3000
        self.assertEqual([self.put(A, b"%d" % k * 1500)[0] for k in range(3)], [200, 200, 507])

    def test_how_many_connections(self):
        self.room(joined=False)
        self.room(joined=False)
        status, _ = self.ask("POST", "/v1/rooms", {"side": mark("e"), "join": mark("f"), "expires_in": 3600}, ACCESS)
        self.assertEqual(status, 507)

    def test_settings_that_make_no_sense(self):
        for wrong in ({"RELAY_KEEP_DAYS": "0"}, {"RELAY_PORT": "x"}, {"RELAY_MAX_ROOMS": "nan"}, {"RELAY_MAX_MESSAGE_KB": "inf"}):
            with self.assertRaises(SystemExit):
                relay_program.Settings(wrong)
        with self.assertRaises(SystemExit):
            relay_program.Relay(relay_program.Settings({"RELAY_DATA": str(folder(self)), "RELAY_KEY": "short"}))


class Nonsense(Asked):
    def test_requests_that_cannot_be_read(self):
        self.room()
        for raw in (b"", b"[]", b"{", b"null", b"[" * 9000, b'{"ids": "x"}', b'{"ids": [true]}', b'{"ids": [1.5]}', b"\xff\xfe"):
            self.assertEqual(self.ask("POST", f"{self.at}/ack", token=A, body=raw)[0], 400, raw[:20])
        for path in ("/v1/rooms/x/messages", "/../etc/passwd", "/v1/rooms/%s/messages/" % ("0" * 32), "/healthy"):
            self.assertEqual(self.ask("GET", path, token=A)[0], 404)
        self.assertEqual(self.ask("GET", "/health")[0], 200)

    def test_what_is_not_http(self):
        for raw in (b"\x16\x03\x01\x02\x00\x01\x00", b"GET / HTTP/1.1\r\n", b"POST /v1/rooms HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\n"):
            with socket.create_connection(("127.0.0.1", self.relay.port), 5) as s:
                s.sendall(raw)
        self.assertEqual(self.ask("GET", "/health")[0], 200)

    def test_what_follows_a_refused_request_is_not_taken_for_the_next_one(self):
        self.room()
        inner = f"POST {self.at}/leave HTTP/1.1\r\nAuthorization: Bearer {A}\r\nContent-Length: 2\r\n\r\n{{}}".encode()
        with socket.create_connection(("127.0.0.1", self.relay.port), 5) as s:
            s.sendall(b"POST /nowhere HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(inner) + inner)
            s.settimeout(5)
            got = b""
            while part := s.recv(4096):
                got += part
        self.assertEqual(got.count(b"HTTP/1.1 "), 1)
        self.assertEqual(self.fetched(A), [])


    def test_the_answer_arrives_when_a_request_is_refused_before_it_was_read(self):
        """A wrong key is answered from the head of the request. Its body, still on the way then, must
        not break the connection off before the answer was read."""
        body = json.dumps({"side": mark(A), "join": mark(JOIN), "expires_in": 3600}).encode()
        head = b"POST /v1/rooms HTTP/1.1\r\nAuthorization: Bearer wrong\r\nContent-Length: %d\r\n\r\n" % len(body)
        with socket.create_connection(("127.0.0.1", self.relay.port), 5) as s:
            s.sendall(head)
            time.sleep(0.3)
            s.sendall(body)
            time.sleep(0.3)
            got = b""
            while part := s.recv(4096):
                got += part
        self.assertTrue(got.startswith(b"HTTP/1.1 401 "), got[:40])
        self.assertIn(b"The access key of the relay is not right.", got)

    def test_a_refused_request_that_never_ends_is_let_go(self):
        began = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.relay.port), 10) as s:
            s.sendall(b"POST /v1/rooms HTTP/1.1\r\nAuthorization: Bearer wrong\r\nContent-Length: 9000\r\n\r\n")
            while s.recv(4096):
                pass
            with self.assertRaises(OSError):
                for _ in range(100):
                    s.sendall(b"x")
                    time.sleep(0.1)
        self.assertLess(time.monotonic() - began, relay_program.REST_SECONDS + 3)


class AsAProgram(unittest.TestCase):
    def test_it_makes_its_own_key_and_says_so_once(self):
        data = folder(self)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = str(free.getsockname()[1])
        env = {"RELAY_DATA": str(data), "RELAY_PORT": port, "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
        said = []
        for _ in range(2):
            program = subprocess.Popen([sys.executable, str(ROOT / "relay" / "relay.py")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                lines = [program.stdout.readline()]
                while "listens" not in lines[-1] and lines[-1]:
                    lines.append(program.stdout.readline())
                for _ in range(50):
                    checked = subprocess.run([sys.executable, str(ROOT / "relay" / "relay.py"), "--check"], env=env, capture_output=True)
                    if checked.returncode == 0:
                        break
                    time.sleep(0.1)
                self.assertEqual(checked.returncode, 0)
            finally:
                program.terminate()
                program.communicate(timeout=15)
            said.append("".join(lines))
        key = (data / "access-key.txt").read_text().strip()
        self.assertGreaterEqual(len(key), 40)
        self.assertIn(key, said[0])
        self.assertNotIn(key, said[1])

    def test_the_files_to_paste_hold_this_very_program(self):
        done = subprocess.run([sys.executable, str(ROOT / "relay" / "paste.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, "run: python relay/paste.py " + done.stderr)


if __name__ == "__main__":
    unittest.main()
