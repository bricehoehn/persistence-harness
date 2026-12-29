"""What the fork's own installer has that a copy run from its folder has not: a name of its own, its own page and
key for updates, texts that name who gives it, and night mode as a switch."""
import base64
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from app import night_mode, own
from harness import place

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/release"))
import fork_texts  # noqa: E402
import update_text  # noqa: E402

FORK = json.loads((ROOT / "app/release/fork-product.json").read_text("utf-8"))
ORIGINAL = json.loads((ROOT / "app/product.json").read_text("utf-8"))


class Product(unittest.TestCase):
    def test_nothing_of_it_is_the_originals(self):
        for what in ("name", "id", "publisher", "address", "update_address"):
            self.assertNotEqual(FORK[what], ORIGINAL[what], what)
        self.assertFalse(set(FORK["update_keys"]) & set(ORIGINAL["update_keys"]))
        self.assertTrue(FORK["update_address"].startswith(FORK["address"] + "/releases/latest/download/"))
        self.assertEqual([len(base64.b64decode(key)) for key in FORK["update_keys"]], [384])

    def test_a_copy_from_the_folder_keeps_its_data_folder(self):
        self.assertEqual(ORIGINAL["name"], "Persistence Harness")

    def test_its_number_is_never_below_the_originals(self):
        number = lambda product: [int(part) for part in product["version"].split(".")]  # noqa: E731
        self.assertGreaterEqual(number(FORK), number(ORIGINAL))


class Texts(unittest.TestCase):
    def test_every_change_still_fits(self):
        for file in fork_texts.ONCE:
            text = (ROOT / "app/docs" / file).read_text("utf-8")
            said = fork_texts.changed(file, text, FORK["name"], FORK["address"])
            self.assertNotIn(fork_texts.PAGE + "/", said, file)
            self.assertNotIn("%LOCALAPPDATA%\\Persistence Harness", said, file)
            if "Copyright 2026 Brice Hoehn" in text:
                self.assertIn("Copyright 2026 Brice Hoehn", said, file)

    def test_one_that_does_not_fit_stops_the_build(self):
        with self.assertRaises(ValueError):
            fork_texts.changed("TERMS.md", "Something else.", FORK["name"], FORK["address"])


class UpdateText(unittest.TestCase):
    def test_it_names_the_file_as_it_lies_on_the_page(self):
        with tempfile.TemporaryDirectory() as folder:
            setup = Path(folder) / f"{FORK['name']} {FORK['version']} setup.exe"
            setup.write_bytes(b"made up")
            now = datetime(2026, 1, 1, tzinfo=UTC)
            name = setup.name.replace(" ", "-")
            said = json.loads(update_text.text(FORK, setup, name, "New.", "1.0.0", 365, now))
            with self.assertRaises(ValueError):
                update_text.text({**FORK, "version": "9.9.9"}, setup, name, "", "1.0.0", 365, now)
        self.assertEqual(said["address"], f"{FORK['address']}/releases/download/v{FORK['version']}/{name}")
        self.assertEqual((said["size"], said["ends"]), (7, "2027-01-01T00:00:00Z"))


class NightSwitch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.own = own.Own(self.data, FORK, lambda _: None, list, list, lambda *_: [], signs_in=lambda _: False)

    def test_only_an_installed_copy_has_it_and_it_begins_switched_off(self):
        self.assertNotIn(own.NIGHT, self.own.look())
        self.assertEqual(int(self.own.answer("POST", own.ROUTE, {own.NIGHT: True})[0]), 400)
        with patch.object(place, "INSTALLED", True):
            self.assertIs(self.own.look()[own.NIGHT], False)
            status, said = self.own.answer("POST", own.ROUTE, {own.NIGHT: True})
            self.assertEqual(int(self.own.answer("POST", own.ROUTE, {"night_hours": True})[0]), 400)
        self.assertEqual((int(status), said[own.NIGHT], said["night_hours"]), (200, True, "01:00 to 06:00"))

    def test_the_hours_are_those_of_night_json(self):
        (self.data / "night.json").write_text('{"start": "23:30"}')
        self.assertEqual(night_mode.hours(self.data), "23:30 to 06:00")
        (self.data / "night.json").write_text('{"start": 5}')
        self.assertIn("cannot be read", night_mode.hours(self.data))

    def test_it_watches_in_this_program_and_starts_no_other(self):
        night, asked = night_mode.rules(), []
        folder = night.hw.data_folder
        self.addCleanup(lambda: setattr(night.hw, "data_folder", folder))

        def watch(**given):
            asked.append(given)
            with patch.object(night.hw, "start_host") as started:
                given["program"].ensure()
            started.assert_not_called()
            return 0

        with patch.object(night, "watch", watch):
            night_mode.NightMode(self.data, lambda: True, self.fail).once()
        self.assertEqual((asked[0]["program"].data, night.hw.data_folder(), asked[0]["wanted"]()), (self.data, self.data, True))

    def test_a_fault_is_said_once_and_then_it_waits(self):
        said, waited = [], []
        mode = night_mode.NightMode(self.data, lambda: True, said.append)
        mode.pause = waited.append
        with patch.object(night_mode, "rules", side_effect=OSError("gone")):
            mode.once()
        self.assertEqual((said, waited), (["night mode: OSError: gone"], [night_mode.AGAIN_SECONDS]))

    def test_what_night_mode_started_is_seen_to_after_it_is_switched_off(self):
        mode = night_mode.NightMode(self.data, lambda: False, self.fail)
        self.assertFalse(mode._left_over())
        (self.data / "night").mkdir()
        (self.data / "night" / "memory.json").write_text('{"ours": true, "run": "r1"}')
        self.assertTrue(mode._left_over())


@unittest.skipUnless(sys.platform == "win32", "Windows' own marks")
class Watching(unittest.TestCase):
    def test_the_switch_ends_it_and_the_mark_is_given_back(self):
        night = night_mode.rules()
        with tempfile.TemporaryDirectory() as folder, patch.object(night.hw, "data_folder", lambda: Path(folder)):
            for _ in range(2):
                wanted = iter([True, True, False])
                with patch.object(night, "sample", return_value=("", None)), patch.object(night, "in_night", return_value=False):
                    self.assertEqual(night.watch(wanted=lambda: next(wanted), pause=lambda _: None, program=object()), 0)


if __name__ == "__main__":
    unittest.main()
