"""Which login gets which answer at the entry for other devices. Tailscale is never asked, names are invented."""

import http.client
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from app import entry, front
from app.devices import Devices
from app.remote import MARK_HEADER, SignedIn
from ui.server import CLOSED_CSP, _product

HOST, LOGIN, OTHER = "pc.example.org", "owner@example.org", "guest@example.org"
OWN, PHONE = "100.64.0.1", "100.64.0.2"
GOOD = {"Host": HOST, "Tailscale-User-Login": OTHER, "X-Forwarded-For": PHONE,
        "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}


class OtherLogin(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        devices = Devices(lambda: Path(folder.name))
        self.addCleanup(devices.close)
        local = front.Front(0, lambda: None, {}, lambda: "words")
        self.addCleanup(local.server_close)
        self.now = SignedIn(LOGIN, HOST, frozenset({OWN}))
        tailscale = SimpleNamespace(made=lambda *_: True)
        self.entry = entry.Entry(local, devices, entry.Login(lambda: self.now), service=tailscale, port=0)
        self.entry.mark = "the-mark"
        self.assertTrue(self.entry.open(HOST, 443))
        self.addCleanup(self.entry.close)

    def ask(self, method="GET", path="/", *more, **changed):
        given = {**GOOD, **{name.replace("_", "-"): value for name, value in changed.items()}}
        lines = [*((k, v) for k, v in given.items() if v is not None), *more]
        with closing(http.client.HTTPConnection("127.0.0.1", self.entry._front.server_port, timeout=10)) as line:
            line.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in lines:
                line.putheader(name, value)
            line.endheaders()
            got = line.getresponse()
            return got.status, got.read().decode(), dict(got.headers)

    def silent(self, *given, **changed):
        status, body, headers = self.ask(*given, **changed)
        self.assertEqual((status, body), (403, ""), (given, changed))
        self.assertNotIn(MARK_HEADER, headers)
        self.assertNotIn("Set-Cookie", headers)

    def test_opening_the_page_says_that_it_is_the_wrong_account(self):
        status, body, headers = self.ask()
        self.assertEqual((status, headers["Content-Type"]), (403, front.HTML))
        self.assertEqual(headers["Content-Security-Policy"], CLOSED_CSP)
        for words in entry.OTHER_ACCOUNT:
            self.assertIn(words, body)
        told = (body + str(headers)).lower()
        for secret in (LOGIN, OTHER, "example", HOST, OWN, PHONE, "the-mark", self.entry.page_key, *_product()):
            self.assertNotIn(secret.lower(), told)
        self.assertNotIn(MARK_HEADER, headers)
        self.assertNotIn("Set-Cookie", headers)

    def test_nothing_else_from_another_login_gets_a_word(self):
        self.silent("POST")
        self.silent("POST", entry.ASK, Origin=f"https://{HOST}")
        for path in ("/?x", "/api/life", "/static/pair.js", entry.ASK, "*"):
            self.silent("GET", path)
        for mode in (None, "cors", "no-cors"):
            self.silent(Sec_Fetch_Mode=mode)

    def test_no_word_when_anything_else_speaks_against_it(self):
        for changed in (
            {"Tailscale_Funnel_Request": "?1"},
            {"Tailscale_Funnel_Request": ""},
            {"Host": "127.0.0.1"},
            {"Host": f"{HOST}:8443"},
            {"Origin": "https://example.org"},
            {"Sec_Fetch_Site": "cross-site"},
            {"Sec_Fetch_Site": "same-site"},
            {"Transfer_Encoding": "chunked"},
            {"Upgrade": "websocket"},
            {"X_Forwarded_For": OWN},
            {"X_Forwarded_For": None},
            {"Tailscale_User_Login": ""},
            {"Tailscale_User_Login": None},
        ):
            self.silent(**changed)
        self.silent("GET", "/", ("Tailscale-User-Login", LOGIN))
        self.silent("GET", "/", ("Host", HOST))

    def test_no_word_while_the_owner_or_the_name_is_not_known(self):
        for now in (None, SignedIn(LOGIN, "new.example.org", frozenset({OWN}))):
            self.now, self.entry.login._asked = now, -entry.WHO_SECONDS
            self.silent()

    def test_the_owners_login_goes_on_as_before(self):
        status, body, _ = self.ask(Tailscale_User_Login=LOGIN)
        self.assertEqual(status, 200)
        self.assertIn("Ask to connect", body)
        status, body, headers = self.ask(Tailscale_User_Login=LOGIN, X_Forwarded_For=OWN)
        self.assertEqual((status, headers[MARK_HEADER]), (403, "the-mark"))
        self.assertIn(entry.USE_THE_WINDOW[0], body)
        status, body, _ = self.ask(Tailscale_User_Login=LOGIN, Sec_Fetch_Site="cross-site")
        self.assertEqual(status, 403)
        self.assertIn(entry.ELSEWHERE[0], body)


if __name__ == "__main__":
    unittest.main()
