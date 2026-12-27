"""Lessons drafted from fixes: a made-up model server answers, and a made-up run holds the fixes. Nothing is
approved by itself, the mistake stays out, and a live or starting run ends it."""
import hashlib
import http.client
import io
import json
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from harness import lessons as L
from harness.endpoint import EndpointModel
from harness.life_folder import LifeLock
from ui import access, identity, lessons
from ui.application import DEVICE_HEADER
from ui.life import Life
from ui.server import start_in_thread

from made_up_run import MESSAGE, NOW, Run

DRAFT = "<task>\nCount the rows of {0}.csv with python.\n</task>\n<answer>\nRun this:\n\npython count.py {0}.csv --rows\n</answer>\n<mistake>The option was missing.</mistake>"
ALL = {"first": None, "last": None, "every_model": False, "messages": False}


def fix(n=1, failed="python count.py a.csv", working="python count.py a.csv --rows", error="usage: count.py needs --rows here", **more):
    call = lambda text: {"name": "shell", "arguments": {"command": text}}
    return {"context": 1, "items": {"failed_call": n, "error": n + 1, "working_call": n + 2, "result": n + 3}, "why_failed": "exit code 1",
            "failed_call": call(failed), "error": f"[output on your machine; exit code 1]\n{error}", "thinking_between": "",
            "working_call": call(working), "result": "[output on your machine; exit code 0]\n12", "outcome": "ran successfully"} | more


class ModelServer:
    """Speaks as a server of the owner's own. `answer`: gets the question and gives the reply."""

    def __init__(self, case):
        self.asked, self.answer, self.hold = [], lambda text: "NO USEFUL LESSON", None
        self.began, self.left = threading.Event(), threading.Event()
        own = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def told(self, value):
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.told({"data": [{"id": NOW}]} if self.path == "/v1/models" else {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/tokenize":
                    return self.told({"tokens": list(range(len(body["content"].split())))})
                own.asked.append(body)
                own.began.set()
                if own.hold:
                    self.connection.settimeout(20)
                    try:
                        self.connection.recv(1)  # (returns once the other side has let go)
                    except OSError:
                        pass
                    return own.left.set()
                text = own.answer(body["messages"][-1]["content"])
                text = text if isinstance(text, str) else text[0]["text"]
                self.send_response(200)
                self.end_headers()
                for choice in ({"delta": {"content": text}}, {"delta": {}, "finish_reason": "stop"}):
                    self.wfile.write(b"data: " + json.dumps({"id": "x", "choices": [{"index": 0} | choice]}).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        case.addCleanup(server.server_close)
        case.addCleanup(server.shutdown)


class TheFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.lessons = L.Lessons(Path(folder.name).resolve() / "mailbox")

    def drafted(self, *texts):
        """One lesson for each (task, answer)."""
        self.lessons.refresh([fix(10 * n, f"tool{n} one", f"tool{n} two", "none") for n in range(1, len(texts) + 1)])
        for task, answer in texts:
            number, _ = self.lessons.next()
            self.lessons.answered(number, {"task": task, "answer": answer, "mistake": "It was wrong."}, 5)

    def decide(self, number, decision=L.APPROVED, **texts):
        one = self.lessons.one(number)
        return self.lessons.decide(number, one["revision"], decision, texts.get("task", one["task"]), texts.get("answer", one["answer"]), 5, False)

    def written(self):
        out = io.BytesIO()
        self.lessons.write(out)
        with zipfile.ZipFile(out) as made:
            self.assertEqual(made.namelist(), ["messages.jsonl", "held-out.jsonl"])
            return [[json.loads(line) for line in made.read(name).decode().splitlines()] for name in made.namelist()]

    def test_reading_never_makes_the_file(self):
        self.assertEqual(self.lessons.counts()[L.OPEN], 0)
        self.assertEqual(self.lessons.page(L.OPEN), ([], False))
        self.assertFalse(self.lessons._path.exists())

    def test_nothing_is_approved_by_itself(self):
        self.drafted(("Do a thing.", "Do it so."))
        self.assertEqual((self.lessons.counts()[L.OPEN], self.lessons.files()[L.TRAINING]), (1, 0))
        self.assertEqual(self.written(), [[], []])

    def test_the_form_of_the_files(self):
        self.drafted(("Do a thing.", "Do it so."), ("Never this one.", "It is rejected."))
        self.decide(1, answer="Do it like this.")
        self.decide(2, L.REJECTED)
        both = sum(self.written(), [])
        self.assertEqual(both, [{"messages": [{"role": "user", "content": "Do a thing."}, {"role": "assistant", "content": "Do it like this."}]}])

    def test_a_lesson_is_asked_for_once_and_goes_on(self):
        self.assertEqual(self.lessons.refresh([fix(1), fix(11), fix(21)]), 3)
        number, _ = self.lessons.next()
        self.lessons.answered(number, None)
        number, _ = self.lessons.next()
        self.lessons.unreadable(number)
        self.assertEqual(self.lessons.refresh([fix(1), fix(11), fix(21)]), 2)
        with self.assertRaises(ZeroDivisionError):
            self.lessons.refresh(1 // 0 for _ in "x")
        self.assertEqual(self.lessons.counts()[L.WAITING], 2)
        self.assertEqual(self.lessons.refresh([fix(21)]), 1)
        self.assertEqual(self.lessons.next()[0], 3)

    def test_a_lesson_never_changes_its_file(self):
        self.drafted(*((f"Task {n} about {'abcdefghij'[n % 10] * 5} number{n}", f"Answer number{n} word{n} thing{n}") for n in range(60)))
        for number in range(1, 61):
            self.decide(number)
        sides = {number: self.lessons.one(number)["side"] for number in range(1, 61)}
        held = sum(side == L.HELD for side in sides.values())
        self.assertTrue(1 <= held <= 14, held)
        for number in range(1, 61):
            self.decide(number, L.REJECTED)
            self.decide(number, answer=f"Changed wholly {number} and again {number}{number}")
        self.assertEqual({number: self.lessons.one(number)["side"] for number in sides}, sides)

    def test_near_duplicates_stay_in_one_file(self):
        same = "Count the rows of the big table of ships in the harbour with the small tool and write the number into a file"
        with mock.patch.object(L, "_side", side_effect=[L.HELD, L.TRAINING, L.TRAINING]):
            self.drafted((same, "Use the tool."), (same + " today", "Use the tool."), ("Something else altogether here.", "Yes, quite another."))
            self.assertEqual(self.lessons.one(1)["like"], [2])
            self.assertEqual([self.decide(n)["side"] for n in (1, 2, 3)], [L.HELD, L.HELD, L.TRAINING])
        # Made alike by a later change: neither moves, and the newer one is left out.
        self.decide(3, task=same, answer="Use the tool.")
        self.assertEqual(self.lessons.files(), {L.TRAINING: 0, L.HELD: 2, "apart": 1})
        self.assertEqual(list(map(len, self.written())), [0, 2])

    def test_a_mistake_in_the_answer_cannot_be_approved(self):
        self.lessons.refresh([fix()])
        number, _ = self.lessons.next()
        self.lessons.answered(number, {"task": "Count.", "answer": "Not python count.py a.csv, but python count.py a.csv --rows", "mistake": "The option was missing."})
        self.assertIn("failed", self.lessons.one(number)["mistake_in_answer"])
        with self.assertRaises(L.LessonError):
            self.decide(number)
        self.decide(number, L.OPEN, answer="Run python count.py a.csv --rows")
        self.assertEqual(self.decide(number)["decision"], L.APPROVED)

    def test_what_counts_as_the_mistake(self):
        for answer, bad in (("Run `python count.py a.csv --rows`.", False), ("Never  Python count.py a.csv .", True),
                            ("It says: usage: count.py needs --rows here", True), ("The option was missing.", True), ("It gives 12.", False)):
            with self.subTest(answer):
                self.assertEqual(bool(L.mistake_in(answer, fix(), "The option was missing.")), bad)
        again = fix(failed="make", working="make", calls_between=[{"name": "shell", "arguments": {"command": "touch a"}}])
        self.assertEqual(L.mistake_in("touch a, then make", again, "A file was missing."), "")
        self.assertEqual(L.mistake_in("Make sure of it: make -j", fix(failed="make", working="make -j"), "It was slow."), "")

    def test_answers_are_read(self):
        self.assertEqual(L.read_answer(DRAFT.format("a"))["mistake"], "The option was missing.")
        self.assertIsNone(L.read_answer("No useful lesson."))
        for text in ("", "<task>x</task><answer>y", "Sure!"):
            with self.assertRaises(ValueError):
                L.read_answer(text)

    def test_a_damaged_file_is_left_as_it_is(self):
        self.lessons._path.parent.mkdir()
        self.lessons._path.write_bytes(b"not a database" * 100)
        with self.assertRaises(L.LessonsUnavailable):
            self.lessons.counts()
        self.assertEqual(self.lessons._path.read_bytes(), b"not a database" * 100)

    def test_changed_in_another_window(self):
        self.drafted(("Do a thing.", "Do it so."))
        self.decide(1)
        with self.assertRaises(L.LessonError):
            self.lessons.decide(1, 1, L.REJECTED, "a", "b", 1, False)


class OnThePage(unittest.TestCase):
    def setUp(self):
        self.model = ModelServer(self)
        self.make(f"http://127.0.0.1:{self.model.port}/v1")

    def make(self, url):
        settings = f'inference = "openai"\nmodel = "{NOW}"\nserver_url = "{url}"\n'
        self.run_ = Run(self, settings)
        self.run_.context()
        self.run_.message(MESSAGE)
        for name in ("ships", "ferries"):
            self.run_.step(f"python count.py {name}.csv", 1, MESSAGE)
            self.run_.step(f"python count.py {name}.csv --rows", 0, "12")
        self.life = Life(life_folder=self.run_.folder)
        self.addCleanup(self.life.db.close)
        self.server, _ = start_in_thread(self.life)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, path, body=None, **more):
        headers = {"Cookie": f"{self.server.cookie_name}={self.server.token}", "Sec-Fetch-Site": "same-origin"} | more
        named, line = self.server.identity.value(), http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=20)
        try:
            if body is None:
                line.request("GET", f"{path}{'&' if '?' in path else '?'}run={named}", headers=headers)
            else:
                headers |= {"Origin": self.server.origin, "Content-Type": "application/json", "X-Window-Token": self.server.token}
                line.request("POST", path, json.dumps(body | {"for_run": named}), headers)
            answer = line.getresponse()
            data = answer.read()
            return answer.status, json.loads(data) if data[:1] == b"{" else data
        finally:
            line.close()

    def until(self, *states):
        end = time.monotonic() + 20
        while (now := self.ask(lessons.ROUTE)[1])["job"]["state"] not in states and time.monotonic() < end:
            time.sleep(0.02)
        self.assertIn(now["job"]["state"], states, now)
        return now

    def find(self):
        status, said = self.ask(lessons.FIND_ROUTE, ALL)
        self.assertEqual(status, 200, said)

    def digest(self):
        names = [r[0] for r in self.run_.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE '%VIRTUAL%' ORDER BY 1")]
        rows = [tuple(row) for name in names for row in self.run_.db.execute(f'SELECT * FROM "{name}"')]
        return hashlib.sha256(repr(rows).encode()).hexdigest()

    def test_from_the_fixes_to_the_download(self):
        self.model.answer = lambda text: DRAFT.format("ships" if "ships" in str(text) else "ferries")
        before, files = self.digest(), {p.relative_to(self.run_.folder) for p in self.run_.folder.rglob("*")}
        self.find()
        self.assertEqual(self.until("done")["counts"]["open"], 2)
        self.assertEqual(self.digest(), before)
        made = {p.relative_to(self.run_.folder).as_posix() for p in self.run_.folder.rglob("*")} - {p.as_posix() for p in files}
        self.assertEqual(made, {"data/mailbox", "data/mailbox/lessons.db"})
        # One fix at a time, without tools, and without the owner's message in the error.
        self.assertEqual(len(self.model.asked), 2)
        for body in self.model.asked:
            self.assertNotIn("tools", body)
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
            self.assertNotIn("lighthouse", json.dumps(body))
        self.assertEqual(self.ask(lessons.DOWNLOAD_ROUTE)[0], 409)
        page = self.ask(f"{lessons.LIST_ROUTE}?show=open")[1]
        self.assertEqual([one["decision"] for one in page["lessons"]], ["open", "open"])
        one = page["lessons"][0]
        self.assertEqual((one["evidence"]["failed_call"], one["evidence"]["working_call"]), ("python count.py ships.csv", "python count.py ships.csv --rows"))
        self.assertFalse(one["counted"])
        given = {"id": one["id"], "revision": one["revision"], "decision": "approved", "task": one["task"], "answer": one["answer"] + "\nIt gives 12."}
        status, said = self.ask(lessons.DECIDE_ROUTE, given)
        self.assertEqual((status, said["lesson"]["decision"], said["lesson"]["edited"]), (200, "approved", True))
        self.assertEqual(self.ask(lessons.DECIDE_ROUTE, given)[0], 409)
        status, data = self.ask(lessons.DOWNLOAD_ROUTE)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as made:
            self.assertIn(b"It gives 12.", made.read("messages.jsonl") + made.read("held-out.jsonl"))
        # Nothing is asked twice.
        self.find()
        self.until("done")
        self.assertEqual(len(self.model.asked), 2)

    def test_the_servers_own_count(self):
        self.model.answer = lambda _: DRAFT.format("ships")
        self.server.lessons.connect = lambda s, **given: EndpointModel(s, **given | {"found": {"answers": True}})
        self.find()
        self.until("done")
        one = self.ask(lessons.LIST_ROUTE)[1]["lessons"][0]
        self.assertEqual((one["counted"], one["tokens"], one["long"]), (True, len(f"{one['task']}\n{one['answer']}".split()), False))

    def test_stopped_and_gone_on_with(self):
        self.model.hold = True
        self.find()
        self.assertTrue(self.model.began.wait(20))
        self.assertEqual(self.ask(lessons.STOP_ROUTE, {})[1]["job"]["state"], "stopped")
        self.assertTrue(self.model.left.wait(10), "the server was let go")
        self.assertFalse(self.server.lessons._working())
        self.assertEqual(self.until("stopped")["counts"]["waiting"], 2)
        self.model.hold = None
        self.find()
        self.assertEqual(self.until("done")["counts"]["none"], 2)

    def test_a_start_ends_it_first(self):
        self.model.hold = True
        self.find()
        self.assertTrue(self.model.began.wait(20))
        seen = []

        def start(*_, **__):
            seen.append((self.server.lessons._working(), self.model.left.wait(10)))
            return {"started": True}

        with mock.patch.object(self.life, "power_start", start):
            self.assertEqual(self.ask("/api/power/start", {})[0], 200)
        self.assertEqual(seen, [(False, True)])
        self.until("stopped")

    def test_never_beside_a_live_run(self):
        with LifeLock(self.life.s.lock_path):
            self.assertEqual(self.ask(lessons.ROUTE)[1]["why_not"], lessons.LIVE)
            self.assertEqual(self.ask(lessons.FIND_ROUTE, ALL)[0], 409)
        with tempfile.TemporaryDirectory() as folder, LifeLock(Path(folder) / "harness.lock"):
            with mock.patch.object(self.server.lessons, "_locks", lambda: [Path(folder) / "harness.lock"]):
                self.assertEqual(self.ask(lessons.FIND_ROUTE, ALL)[0], 409, "another run is live")
        self.assertEqual(self.model.asked, [])
        # One that is started outside this page.
        self.model.hold = True
        self.find()
        self.assertTrue(self.model.began.wait(20))
        with LifeLock(self.life.s.lock_path):
            self.assertIn(lessons.LIVE, self.until("stopped")["job"]["why"])
            self.assertTrue(self.model.left.wait(10))

    def test_only_a_server_of_the_owners_own(self):
        for change, words in (({"inference": "cloud"}, lessons.CLOUD), ({"inference": "managed"}, lessons.WITH_RUN), ({"server_url": "https://models.example.com/v1"}, lessons.CLOUD)):
            with self.subTest(change), mock.patch.multiple(self.life.s, **change):
                self.assertEqual(self.ask(lessons.ROUTE)[1]["why_not"], words)
                self.assertEqual(self.ask(lessons.FIND_ROUTE, ALL)[0], 409)

    def test_a_server_that_is_off(self):
        self.make("http://127.0.0.1:9/v1")
        self.find()
        self.assertIn("did not help", self.until("failed")["job"]["why"])

    def test_an_unreadable_answer_is_asked_for_again(self):
        self.model.answer = lambda _: "Sure, here it is!"
        self.find()
        self.assertEqual(self.until("done")["counts"]["failed"], 2)
        self.find()
        self.until("done")
        self.assertEqual(len(self.model.asked), 4)

    def test_another_device_is_refused(self):
        for path in (*lessons.READS, *lessons.WRITES):
            with self.subTest(path):
                self.assertEqual(access.ROUTES[path], access.OWNER)
                body = None if path in lessons.READS else {}
                self.assertEqual(self.ask(path, body, **{DEVICE_HEADER: "Phone"})[0], 403)
        self.assertTrue(all(map(identity.bound_read, lessons.READS)))


if __name__ == "__main__":
    unittest.main()
