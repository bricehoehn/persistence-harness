"""A copy that runs from its folder is never offered the original program's installer as its update.

app/product.json is the original's, with the address of its updates. All else here is made up."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import own, updates
from harness import place

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = json.loads((ROOT / "app" / "product.json").read_text("utf-8"))


class FromItsFolder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def look(self):
        """What Settings, Application is told."""
        return own.Own(self.data, PRODUCT, lambda _: None, list, list, lambda *_: [], signs_in=lambda _: False).look()

    def test_this_checkout_is_one(self):
        self.assertFalse(place.INSTALLED)
        self.assertTrue(PRODUCT["update_address"])  # else there would be nothing to keep away

    def test_it_looks_for_no_update_and_says_so(self):
        self.assertFalse(updates.possible(PRODUCT))
        said = self.look()
        self.assertTrue(said["from_folder"])
        self.assertNotIn(own.NEWER, said)
        self.assertIn("now.from_folder", (ROOT / "ui/static/settings.js").read_text("utf-8"))

    def test_the_page_cannot_ask_for_one(self):
        woken = []
        its = updates.Updates(updates.possible(PRODUCT), lambda: "", lambda: woken.append(1))
        for act in updates.ACTS:
            status, answer = its.answer("POST", updates.ROUTE, {"act": act})
            self.assertEqual((int(status), answer), (409, {"error": updates.NEVER}))
        self.assertEqual((its.wish["act"], woken, its.look()), ("", [], None))

    def test_an_installed_one_looks_as_before(self):
        with patch.object(place, "INSTALLED", True):
            self.assertTrue(updates.possible(PRODUCT))
            self.assertFalse(updates.possible({**PRODUCT, "update_address": ""}))
            said = self.look()
        self.assertIs(said[own.NEWER], True)
        self.assertNotIn("from_folder", said)


class NotOfTheOriginal(unittest.TestCase):
    def test_nothing_here_needs_its_mac_files(self):
        """They came along unused: only a Mac may ask for them, and they are not in the Windows package."""
        kinds = (ROOT / "app/release/tree.txt").read_text("utf-8").splitlines()
        self.assertFalse([kind for kind in kinds if kind.startswith(("macos", "mac_", "*"))])
        for folder in ("app", "harness", "ui", "vm", "scripts"):
            for file in (ROOT / folder).rglob("*.py"):
                lines = file.read_text("utf-8").splitlines()
                for at, line in enumerate(lines):
                    if line.lstrip().startswith(("from macos", "import macos", "import macproc", "import mac_window")):
                        deep = len(line) - len(line.lstrip())
                        above = next(x for x in reversed(lines[:at]) if x.strip() and len(x) - len(x.lstrip()) < deep)
                        self.assertIn('sys.platform == "darwin"', above, f"{file.name}, line {at + 1}")


if __name__ == "__main__":
    unittest.main()
