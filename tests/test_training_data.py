"""The training data of a run: what is found in a made-up archive, what is left out, that nothing in
the archive changes, and that only the page at this PC gets it."""
import hashlib
import http.client
import io
import json
import time
import unittest
import zipfile

from harness import archive as A
from harness.details import training
from ui import access, identity
from ui.application import DEVICE_HEADER
from ui.life import Life
from ui.server import start_in_thread

from made_up_run import MESSAGE, NOW, OTHER, Run, output

CALL = "<tool_call>\n<function=shell>\nrm important\n</function>\n</tool_call>"


class Case(unittest.TestCase):
    def setUp(self):
        self.run_ = Run(self)

    def export(self, **options):
        out = io.BytesIO()
        self.counts = training.write(self.run_.db, out, training.Options(**options), now=self.run_.ts, room=lambda: 2**40)
        with zipfile.ZipFile(out) as made:
            self.assertEqual(made.namelist(), ["conversations.jsonl", "fixes.jsonl", "README.txt"])
            self.readme = made.read("README.txt").decode()
            read = [[json.loads(line) for line in made.read(name).decode().splitlines()] for name in made.namelist()[:2]]
        self.conversations, self.fixes = [one["messages"] for one in read[0]], read[1]
        self.assertEqual((self.counts["contexts"], self.counts["fixes"]), tuple(map(len, read)))
        return json.dumps(read)


class Conversations(Case):
    def test_thinking_calls_and_results_are_given_as_chat_messages(self):
        run = self.run_
        run.context()
        run.step("ls", 0, "a.txt", think="I look first.", say="Looking.")
        self.export()
        (messages,) = self.conversations
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "tool"])
        reply = messages[2]
        self.assertEqual((reply["reasoning_content"], reply["content"]), ("I look first.", "Looking."))
        self.assertEqual(json.loads(reply["tool_calls"][0]["function"]["arguments"]), {"command": "ls"})
        self.assertEqual(messages[3]["tool_call_id"], reply["tool_calls"][0]["id"])
        self.assertEqual((self.counts["replies"], self.counts["calls"]), (1, 1))

    def test_a_call_written_as_text_is_no_call(self):
        self.run_.context()
        self.run_.reply(say=CALL)
        self.run_.step("ls missing", 2, "ls: cannot access 'missing': No such file")
        self.run_.reply(say="<tool_call>ls missing</tool_call>")
        self.export()
        self.assertEqual((self.counts["calls"], self.counts["fixes"]), (1, 0))
        self.assertNotIn("tool_calls", self.conversations[0][2])

    def test_pictures_become_words(self):
        self.run_.context()
        self.run_.reply(say="Hm.")
        self.run_.row("user", [{"type": "text", "text": "[picture]"}, {"type": "image", "path": "C:\\secret\\a.png"}])
        text = self.export()
        self.assertIn(training.NO_PICTURE, text)
        self.assertNotIn("a.png", text)

    def test_replies_of_another_model_go_with_their_results(self):
        run = self.run_
        run.context()
        run.step("echo old", 0, "said by the older", model=OTHER)
        (slow,) = run.reply(("shell", {"command": "sleep 60; echo late-older"}), model=OTHER)
        run.results((slow, None))
        run.step("echo new", 0, "said by the newer")
        run.late(slow, 1, output(0, "late-older"))
        text = self.export()
        self.assertEqual((self.counts["replies"], self.counts["left_out"]["other_model"]), (1, 2))
        self.assertNotIn("older", text)
        self.assertIn("said by the newer", text)
        self.assertIn(f"only {NOW}", self.readme)
        text = self.export(every_model=True)
        self.assertEqual(self.counts["replies"], 3)
        self.assertIn("late-older", text)

    def test_a_range(self):
        for n in range(1, 5):
            self.run_.context()
            self.run_.reply(say=f"This is context {n}.")
        text = self.export(first=2, last=3)
        self.assertEqual(self.counts["contexts"], 2)
        self.assertNotIn("context 1.", text)
        self.assertNotIn("context 4.", text)
        self.assertIn("Contexts: 2 to 3", self.readme)

    def test_damaged_rows_are_left_out_and_counted(self):
        run = self.run_
        run.context()
        run.row("assistant", "{not json")
        run.row("assistant", [{"type": "tool_use", "id": 5}, 7, {"type": "text"}])
        run.item(A.ACTION, A.SELF, "shell not-json", tool_use_id="x", tool="shell")
        run.db.execute("INSERT INTO items(ts, context_no, kind, source, text, meta) VALUES(1, 1, 'observation', 'machine', 'x', '{')")
        run.reply(say="Whole.")
        run.context()
        run.db.execute("UPDATE contexts SET system_json='[[' WHERE no=2")
        run.reply(say="Whole too.")
        text = self.export()
        self.assertEqual((self.counts["contexts"], self.counts["replies"]), (2, 2))
        self.assertEqual(self.counts["left_out"]["damaged"], 7)
        self.assertIn("Whole.", text)
        self.assertEqual(self.conversations[1][0]["role"], "user")

    def test_an_empty_run(self):
        self.assertEqual(training.overview(self.run_.db)["contexts"], 0)
        self.export()
        self.assertEqual((self.conversations, self.fixes, self.counts["replies"]), ([], [], 0))


class Fixes(Case):
    def setUp(self):
        super().setUp()
        self.run_.context()

    def found(self, n=1):
        self.export()
        self.assertEqual(len(self.fixes), n, self.fixes)
        return self.fixes[0] if n else None

    def test_exit_code_1_with_the_evidence(self):
        first = self.run_.step("python report.py --years ten", 1, "ValueError: ten")
        self.run_.reply(("shell", {"command": "ls"}), think="It wants a number.")
        self.run_.step("python report.py --years 10", 0, "done", think="I give it 10.")
        fix = self.found()
        self.assertEqual(fix["failed_call"], {"name": "shell", "arguments": {"command": "python report.py --years ten"}})
        self.assertIn("ValueError: ten", fix["error"])
        self.assertEqual(fix["thinking_between"], "It wants a number.\n\nI give it 10.")
        self.assertEqual(fix["working_call"]["arguments"]["command"], "python report.py --years 10")
        self.assertIn("done", fix["result"])
        self.assertEqual((fix["context"], fix["why_failed"], fix["outcome"]), (1, "exit code 1", "ran successfully"))
        texts = [self.run_.archive.get(fix["items"][name]).text for name in ("failed_call", "error", "working_call", "result")]
        self.assertIn("ten", texts[0])
        self.assertEqual(texts[1::2], [fix["error"], fix["result"]])
        self.assertTrue(first)
        self.assertNotIn("correct", json.dumps(fix) + self.readme)

    def test_124_137_and_a_stop_after_the_time(self):
        self.run_.step("python slow.py", 124)
        self.run_.step("python slow.py --small", 0, "ok")
        self.run_.step("python big.py", 137, "Killed")
        self.run_.step("python big.py --part 1", 0, "ok")
        (use,) = self.run_.reply(("shell", {"command": "python long.py"}))
        self.run_.results((use, "[output on your machine; stopped after 120 seconds]"))
        self.run_.step("python long.py --short", 0, "ok")
        self.found(3)
        self.assertEqual([f["why_failed"] for f in self.fixes],
                         ["exit code 124 (timed out)", "exit code 137 (killed)", "stopped after 120 seconds"])

    def test_a_failure_never_fixed(self):
        self.run_.step("python report.py", 1, "ValueError")
        self.run_.step("cat report.py", 0, "print()")
        self.run_.step("python other.py", 0, "ok")
        self.run_.step("python report.py --help", 0, "usage")
        self.run_.step("python report.py", 1, "ValueError")
        self.found(0)

    def test_a_late_result_goes_with_the_call_that_began_it(self):
        run = self.run_
        (slow, quick) = run.reply(("shell", {"command": "make -C /srv/engine"}), ("shell", {"command": "python quick.py"}))
        run.results((slow, None), (quick, output(0, "quick")))
        run.step("python quick.py --twice", 0, "quick quick")
        run.late(slow, 1, output(2, "make: *** missing separator"))
        run.step("make -C /srv/engine CC=gcc", 0, "built")
        fix = self.found()
        self.assertEqual(fix["failed_call"]["arguments"]["command"], "make -C /srv/engine")
        self.assertIn("missing separator", fix["error"])
        self.assertIn("built", fix["result"])

    def test_a_step_made_before_the_failure_was_seen_fixed_nothing(self):
        run = self.run_
        (slow,) = run.reply(("shell", {"command": "python load.py a"}))
        run.results((slow, None))
        run.step("python load.py b", 0, "ok")
        run.late(slow, 1, output(1, "no a"))
        self.found(0)

    def test_the_same_call_again_needs_a_change_in_between(self):
        self.run_.step("python app.py", 1, "NameError")
        self.run_.step("python app.py", 0, "ok")
        self.found(0)
        self.run_.step("python app.py", 1, "NameError")
        self.run_.step("sed -i s/a/b/ app.py", 0)
        self.run_.step("python app.py", 0, "ok")
        fix = self.found()
        self.assertEqual([c["arguments"]["command"] for c in fix["calls_between"]], ["sed -i s/a/b/ app.py"])

    def test_not_sure_is_left_out(self):
        for failed, later, result in (
            ("pip install foolib", "pip install barkit", "ok"),
            ("python a.py", "python a.py -v 2>&1 | tail -5", "Traceback (most recent call last):"),
            ("python a.py", "nohup python a.py -v &", ""),
            ("git -C /srv/a push", "git -C /srv/a status", "clean"),
            ("grep blue notes.txt", "grep green notes.txt", "green"),
            ("cat /srv/one.txt", "cat /srv/seven.txt", "7"),
            ("python part1.py", "python part2.py", "ok"),
            ("python part_a.py", "python part_b.py", "ok"),
        ):
            with self.subTest(failed):
                self.run_.context()
                self.run_.step(failed, 1)
                self.run_.step(later, 0, result)
        self.found(0)

    def test_the_same_thing_said_better(self):
        for failed, error, later in (
            ("cat /srv/reprot.txt", "cat: /srv/reprot.txt: No such file or directory", "cat /srv/report.txt"),
            ("head -5 /srv/data/a.csv", "No such file or directory", "head -5 /srv/old/a.csv"),
            ("apt-get install -y ffmpeg", "are you root?", "sudo apt-get install -y ffmpeg"),
            ("cd /srv && gcc main.c -o main", "undefined reference to sqrt", "cd /srv && gcc main.c -o main -lm"),
            ("python3 - <<'EOF'\nimport json\nprint(json.load(open('a.json'))['naem'])\nEOF", "KeyError: 'naem'",
             "python3 - <<'EOF'\nimport json\nprint(json.load(open('a.json'))['name'])\nEOF"),
        ):
            with self.subTest(failed):
                self.run_.context()
                self.run_.step(failed, 1, error)
                self.run_.step(later, 0, "fine")
                self.export(first=self.run_.no)
                self.assertEqual(len(self.fixes), 1)

    WRITE = "cat > app.py <<'EOF'\nimport json\nprint({0})\nEOF\npython3 app.py"
    PATCH = "python3 - <<'EOF'\ns = open('app.py').read()\nopen('app.py', 'w').write(s.replace('{0}', '1'))\nEOF\npython3 app.py"

    def test_a_script_written_and_run_and_then_patched(self):
        self.run_.context()
        self.run_.step(self.WRITE.format("x"), 1, "NameError: name 'x' is not defined")
        self.run_.step(self.PATCH.format("x"), 0, "1")
        self.found()

    def test_only_the_last_of_several_failures_is_paired(self):
        self.run_.context()
        self.run_.step(self.WRITE.format("x"), 1, "NameError: name 'x' is not defined")
        self.run_.step(self.PATCH.format("x"), 1, "KeyError: 'y'")
        self.run_.step(self.PATCH.format("y"), 0, "1")
        self.assertIn("KeyError", self.found()["error"])

    def test_another_script_with_the_same_input_is_no_fix(self):
        self.run_.context()
        self.run_.step("python3 one.py words.txt", 1, "TypeError")
        self.run_.step("python3 game.py words.txt", 0, "ok")
        self.found(0)

    def test_the_repair_in_between_is_in_the_evidence(self):
        self.run_.context()
        self.run_.step("python3 app.py", 1, "NameError")
        self.run_.step("ls /srv", 0, "a")
        self.run_.step("sed -i s/a/b/ app.py", 0)
        self.run_.step("python3 app.py 2>&1", 0, "ok")
        self.assertEqual([c["arguments"]["command"] for c in self.found()["calls_between"]], ["sed -i s/a/b/ app.py"])

    def test_an_exit_code_written_into_the_output(self):
        self.run_.context()
        self.run_.step('timeout 5 python3 app.py; echo "exit=$?"', 0, "working\nexit=124")
        self.run_.step('timeout 50 python3 app.py; echo "exit=$?"', 0, "done\nexit=0")
        self.assertEqual(self.found()["why_failed"], "exit code 124 (timed out)")

    def test_a_passage_of_the_notes_that_was_not_there(self):
        for error, many in (("that text is not in the file", 1), ("not saved: the token count was unavailable.", 0)):
            with self.subTest(error):
                self.run_.context()
                (use,) = self.run_.reply(("notes_replace", {"old": "the ship leaves on monday morning", "new": "a"}))
                self.run_.results((use, error, True))
                (use,) = self.run_.reply(("notes_replace", {"old": "the ship leaves on Monday, morning", "new": "b, wholly another text"}))
                self.run_.results((use, "saved: 1 line changed"))
                self.export(first=self.run_.no)
                self.assertEqual(len(self.fixes), many)

    def test_what_the_harness_or_an_outage_did_is_no_mistake(self):
        for text in ("[not run: permission not granted]", "shell failed: your machine could not be reached", training.INTERRUPTED):
            (use,) = self.run_.reply(("shell", {"command": "python a.py"}))
            self.run_.results((use, text, True))
        self.run_.step("python a.py -v", 0, "ok")
        self.found(0)

    def test_an_error_of_the_notes_tool(self):
        old = {"old": "the lighthouse is blu and tall", "new": "the lighthouse is white"}
        (use,) = self.run_.reply(("notes_replace", old))
        self.run_.results((use, "old was not found in the notes", True))
        (use,) = self.run_.reply(("notes_replace", old | {"old": "the lighthouse is blue and tall"}))
        self.run_.results((use, "saved: 1 line changed"))
        self.assertEqual(self.found()["why_failed"], "error")

    def test_both_steps_must_be_of_the_chosen_model(self):
        self.run_.step("python a.py", 1, model=OTHER)
        self.run_.step("python a.py -v", 0, "ok")
        self.found(0)
        self.export(every_model=True)
        self.assertEqual(len(self.fixes), 1)


class OwnMessages(Case):
    def setUp(self):
        super().setUp()
        run = self.run_
        run.context(system=f"Your notes:\n| They wrote: {MESSAGE}")
        long = run.message(MESSAGE)
        short = run.message("Moin!")
        looks = run.reply(("read_mail", {"item": long}), ("search", {"query": "x"}), ("shell", {"command": "cat a.txt; post read 2"}),
                          ("shell", {"command": "cat log"}), say="Reading.")
        run.results((looks[0], f"[message, item {long}, 2027-01-15 08:00 UTC]\nMoin!"),
                    (looks[1], f'- item {short}, a message that arrived: "Moin!"\n- item {long}: "{MESSAGE[:70]}" ...'),
                    (looks[2], output(0, "| Moin!")), (looks[3], output(1, "| log of\\n" + MESSAGE.replace(" ", "\n| "))))
        run.step("cat log.txt", 0, "kept words of the log")
        run.shown(f"[the mail of context 1 in its last 24 hours]\n[arrived: item {short}, 2027]\n| Moin!\n[end of the mail carried over]")
        run.reply(say="They said Moin! to me.")

    def test_left_out_wherever_the_model_was_shown_them(self):
        text = self.export()
        for word in ("lighthouse", "ferry", "Tuesday"):
            self.assertNotIn(word, text)
        self.assertEqual(text.count("Moin"), 1)
        self.assertIn("They said Moin! to me.", text)
        self.assertIn("kept words of the log", text)
        self.assertIn("log of", text)
        self.assertIn("left out, also where", self.readme)

    def test_included_when_asked(self):
        text = self.export(messages=True)
        self.assertGreater(text.count("lighthouse"), 3)
        self.assertGreater(text.count("Moin"), 5)
        self.assertNotIn(training.NO_MESSAGE, text)


class AtThePc(Case):
    """Through the page's own server, as the page asks."""

    def setUp(self):
        super().setUp()
        self.run_.context()
        self.run_.step("python a.py", 1)
        self.run_.step("python a.py -v", 0, "ok")
        self.life = Life(life_folder=self.run_.folder)
        self.addCleanup(self.life.db.close)
        self.server, _ = start_in_thread(self.life)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.named = self.server.identity.value()

    def ask(self, path, body=None, *, site="same-origin", key=True, **more):
        headers = {"Cookie": f"{self.server.cookie_name}={self.server.token}"} if key else {}
        headers |= {"Sec-Fetch-Site": site} if site else {}
        headers |= {name.replace("_", "-"): value for name, value in more.items()}
        line = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=20)
        try:
            if body is None:
                line.request("GET", f"{path}{'&' if '?' in path else '?'}run={self.named}", headers=headers)
            else:
                headers |= {"Origin": self.server.origin, "Content-Type": "application/json", "X-Window-Token": self.server.token}
                line.request("POST", path, json.dumps(body | {"for_run": self.named}), headers)
            answer = line.getresponse()
            return answer.status, answer.read()
        finally:
            line.close()

    def made(self):
        given = {"first": None, "last": None, "every_model": False, "messages": False}
        self.assertEqual(self.ask("/api/training/make", given)[0], 200)
        until = time.monotonic() + 20
        while (made := json.loads(self.ask("/api/training")[1])["made"])["state"] == "working" and time.monotonic() < until:
            time.sleep(0.02)
        return made

    def test_counted_downloaded_and_removed(self):
        made = self.made()
        self.assertEqual((made["state"], made["counts"]["fixes"]), ("ready", 1), made)
        path = f"/api/training/download?number={made['number']}"
        status, data = self.ask(path)
        self.assertEqual((status, len(data)), (200, made["bytes"]))
        with zipfile.ZipFile(io.BytesIO(data)) as found:
            self.assertIsNone(found.testzip())
        until = time.monotonic() + 5
        while self.server.training._file and time.monotonic() < until:
            time.sleep(0.02)
        self.assertIsNone(self.server.training._file)
        self.assertEqual(self.ask(path)[0], 409)

    def test_the_archive_is_unchanged_while_the_run_writes(self):
        def digest():
            rows = [tuple(row) for name in ("items", "messages", "contexts", "calls", "stamps", "state", "tool_runs")
                    for row in self.run_.db.execute(f"SELECT * FROM {name} ORDER BY 1")]
            return hashlib.sha256(repr(rows).encode()).hexdigest()

        self.run_.store.checkpoint()
        before, file = digest(), hashlib.sha256(self.run_.path.read_bytes()).digest()
        self.assertEqual(self.made()["state"], "ready")
        self.assertEqual((digest(), hashlib.sha256(self.run_.path.read_bytes()).digest()), (before, file))
        self.assertEqual(self.run_.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

        # One moment of the archive: what the run writes meanwhile is not in it, and is not held up.
        def step(done, _of, _counts):
            self.run_.context()
            self.run_.reply(say="Written meanwhile.")

        conn, out = self.life.db.connection(), io.BytesIO()
        self.addCleanup(conn.close)
        counts = training.write(conn, out, training.Options(), now=1.0, step=step, room=lambda: 2**40)
        self.assertEqual(counts["contexts"], 1)
        self.assertEqual(self.run_.db.execute("SELECT COUNT(*) FROM contexts").fetchone()[0], 2)

    def test_another_device_is_refused(self):
        given = {"first": None, "last": None, "every_model": False, "messages": False}
        ready = self.made()["number"]
        for what, asks in {
            "an added device": {DEVICE_HEADER: "Phone"},
            "an added device without a name": {DEVICE_HEADER: ""},
            "through a proxy": {"X-Forwarded-For": "100.64.0.9"},
            "not a browser here": {"site": None},
        }.items():
            for path, body in (("/api/training", None), ("/api/training/make", given), ("/api/training/cancel", {}),
                               (f"/api/training/download?number={ready}", None)):
                with self.subTest(what, path=path):
                    status, said = self.ask(path, body, **asks)
                    self.assertEqual(status, 403)
                    self.assertNotIn(b"made", said.replace(b"be made", b""))
        self.assertEqual(self.ask("/api/training", key=False)[0], 403)
        self.assertEqual(self.ask(f"/api/training/download?number={ready}")[0], 200)

    def test_never_for_view_only_and_only_for_the_shown_run(self):
        for path in ("/api/training", "/api/training/make", "/api/training/cancel", "/api/training/download"):
            self.assertEqual(access.ROUTES[path], access.OWNER)
            self.assertFalse(access.may(access.VIEW, path))
        self.assertTrue(identity.bound_read("/api/training") and identity.bound_read("/api/training/download"))
        self.named = "another"
        self.assertEqual(self.ask("/api/training")[0], 409)

    def test_wrong_choices_are_refused(self):
        good = {"first": 1, "last": 2, "every_model": False, "messages": False}
        for wrong in ({"first": 3}, {"first": "1"}, {"last": 0}, {"messages": 1}, {"more": True}):
            with self.subTest(wrong):
                self.assertEqual(self.ask("/api/training/make", good | wrong)[0], 409)

    def test_no_room_and_cancelled(self):
        with self.assertRaises(training.NoSpace):
            training.write(self.run_.db, io.BytesIO(), training.Options(), now=1.0, room=lambda: 10)
        self.made()
        self.assertEqual(self.ask("/api/training/cancel", {})[0], 200)
        self.assertIsNone(self.server.training._file)

    def test_the_private_export_still_holds_no_text(self):
        status, data = self.ask("/api/private-export")
        self.assertEqual(status, 200)
        self.assertNotIn(b"a.py", data)


if __name__ == "__main__":
    unittest.main()
