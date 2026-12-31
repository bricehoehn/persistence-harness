"""Offline checks of choosing a folder at the PC, for "Add your own model". No window is shown: a
small program stands in for the one that shows Windows' dialog."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import models
from app.folder_dialog import Busy, Dialog, Trouble
from macos import desktop

FOLDER = "D:\\Mod\u00e8les \u6a21\u578b"
AT_WORK = "import time; time.sleep(60)"


def stand_in(code: str, **more) -> Dialog:
    return Dialog([sys.executable, "-I", "-c", code], **more)


def says(answer) -> str:
    return f"print({json.dumps(answer)!r})"


def until(true, seconds=10.0):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            raise AssertionError("it did not come to that")
        time.sleep(0.01)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TheProgram(unittest.TestCase):
    def test_the_folder_as_windows_names_it(self):
        self.assertEqual(stand_in(says({"folder": FOLDER})).choose("t"), FOLDER)

    def test_none_was_chosen(self):
        self.assertIsNone(stand_in(says({"folder": None})).choose("t"))

    def test_the_title_reaches_it(self):
        code = "import json, sys; print(json.dumps({'folder': sys.argv[1]}))"
        self.assertEqual(stand_in(code).choose("a title"), "a title")

    def test_a_fault_is_not_taken_for_a_choice(self):
        for code in ("raise SystemExit(3)", "", says([]), says({"folder": 7}),
                     says({"folder": FOLDER}) + "; raise SystemExit(3)"):
            with self.subTest(code), self.assertRaises(Trouble):
                stand_in(code).choose("t")
        with self.assertRaises(Trouble):
            Dialog([str(Path(tempfile.gettempdir()) / "not-there.exe")]).choose("t")

    def test_one_that_is_forgotten_ends(self):
        self.assertIsNone(stand_in(AT_WORK, seconds=0.2).choose("t"))

    def test_one_at_a_time_and_it_ends_with_the_program(self):
        dialog, said = stand_in(AT_WORK), []
        first = threading.Thread(target=lambda: said.append(dialog.choose("t")), daemon=True)
        first.start()
        until(lambda: dialog._process is not None)
        process = dialog._process
        with self.assertRaises(Busy):
            dialog.choose("t")
        dialog.close()
        first.join(10)
        self.assertEqual(said, [None])
        self.assertIsNotNone(process.poll())
        again = threading.Thread(target=lambda: said.append(dialog.choose("t")), daemon=True)
        again.start()  # (a quit that did not go through: the next one opens)
        until(lambda: dialog._process is not None)
        dialog.close()
        again.join(10)
        self.assertEqual(said, [None, None])


class Asked:
    """A dialog that only counts."""

    def __init__(self, answer=None, fault=None):
        self.answer, self.fault, self.times = answer, fault, 0

    def choose(self, _title):
        self.times += 1
        if self.fault:
            raise self.fault
        return self.answer


class TheRequest(unittest.TestCase):
    def ask(self, dialog, body=None, method="POST", asker=None):
        with tempfile.TemporaryDirectory() as data:
            of = models.Models(Path(data), outside=models.Outside(dialog=dialog))
            return of.answer(method, "/api/models/choose", body or {}, asker)

    def test_at_the_pc(self):
        self.assertIn("/api/models/choose", models.ROUTES)
        for folder in (FOLDER, None):
            page = {"for_run": "r", "from_page": "p"}
            self.assertEqual(self.ask(Asked(folder), page), (200, {"folder": folder}))

    def test_another_device_never_opens_a_window_here(self):
        dialog = Asked(FOLDER)
        status, said = self.ask(dialog, asker=object())
        self.assertEqual((status, said), (409, {"error": models.AT_THE_PC}))
        self.assertEqual(dialog.times, 0)

    def test_only_sent_and_without_anything_else(self):
        dialog = Asked(FOLDER)
        self.assertEqual(self.ask(dialog, method="GET")[0], 405)
        self.assertEqual(self.ask(dialog, {"title": "x"})[0], 400)
        self.assertEqual(dialog.times, 0)

    def test_what_went_wrong_is_said(self):
        for fault, words in ((Busy(), models.CHOOSING), (Trouble(), models.NO_DIALOG)):
            self.assertEqual(self.ask(Asked(fault=fault)), (409, {"error": words}))

    def test_the_mac_app_answers_it_like_every_other_change_of_the_models(self):
        said = [desktop.model_page(None, "POST", f"/api/models/{act}", {}, None)
                for act in ("folders", "choose")]
        self.assertEqual(said[0][0], 409)
        self.assertEqual(said[0], said[1])

    def test_only_a_page_at_a_windows_pc_is_told_that_it_can_choose(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            of = models.Models(data, outside=models.Outside(looks=dict, dialog=Asked()))
            with patch.object(of, "_offers", return_value=[]):
                for asker, can in ((None, True), (object(), False)):
                    said = of.answer("GET", "/api/models/list", None, asker)[1]
                    self.assertIs(said["can_choose"], can)
            mac = SimpleNamespace(models=of, data=data)
            said = desktop.model_page(mac, "GET", "/api/models/list", None, None)
        self.assertEqual(said[0], 200)
        self.assertNotIn("can_choose", said[1])


if __name__ == "__main__":
    unittest.main()
