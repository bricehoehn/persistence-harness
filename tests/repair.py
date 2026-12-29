"""Offline repair checks with temporary run settings. No models or machines are started."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import first_run, setup
from harness import place


class Repair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name).resolve()  # (Windows may give a short name, as RUNNER~1, that the program refuses)
        self.storage = self.data / "storage"
        self.registry = self.storage / "registry" / "run-selection.db"
        self.registry.parent.mkdir(parents=True)
        self.db = sqlite3.connect(self.registry)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE runs (run_key TEXT, name TEXT, kind TEXT, trashed INTEGER)")
        self.old = self.data / "models" / "strata-compact-test"
        self.model = self.old / "dense.gguf"
        self.files = dict(model_file=self.model, vision_file=self.old / "pictures.gguf",
                          server_program=self.old / "python.exe", strata_config=self.old / "run.json")
        self.run_in("initial", "Old", True, **self.files)

    def run_in(self, kind, name, trash, **files):
        key = f"{self.db.total_changes + 1:032x}"
        folder = {"initial": self.data / first_run.FOLDER,
                  "prepared": self.storage / "prepared" / ("run-" + key),
                  "branch": self.storage / "branches" / ("branch-" + key)}[kind]
        folder.mkdir(parents=True)
        settings = "".join(f"{k} = {json.dumps(str(v))}\n" for k, v in files.items())
        (folder / "life.toml").write_text(settings, encoding="utf-8")
        with self.db:
            self.db.execute("INSERT INTO runs VALUES (?,?,?,?)", (key, name, kind, trash))

    def missing(self):
        return setup.lacking(self.data, place.Place(), {})

    def test_trash_does_not_request_repair_but_still_protects_files(self):
        self.run_in("prepared", "Second", True, model_file=self.model)
        self.run_in("branch", "Copy", True, model_file=self.model)
        self.assertEqual(self.missing(), [])
        self.assertEqual(first_run.needed(self.data, sure=True), set(self.files.values()))

    def test_restore_and_rename(self):
        with self.db:
            self.db.execute("UPDATE runs SET trashed=0, name='Restored'")
        missing = self.missing()
        self.assertEqual(len(missing), 4)
        self.assertTrue(all('run “Restored”' in line for line in missing))

    def test_shared_file_still_needed_by_current_runs_and_catalog(self):
        self.run_in("prepared", "Current", False, model_file=self.model)
        self.run_in("branch", "Sibling", False, model_file=self.model)
        (self.storage / "models.toml").write_text(
            '[[profiles]]\nid="m"\nname="Compact"\nmodel_file=' + json.dumps(str(self.model)))
        self.assertEqual(self.missing(), ['dense.gguf for model “Compact”, run “Current”, run “Sibling”'])
        self.old.mkdir(parents=True)
        self.model.touch()
        self.assertEqual(self.missing(), [])

    def test_unreadable_registry_never_hides_missing_files(self):
        with self.db:
            self.db.execute("DROP TABLE runs")
        self.assertEqual(len(self.missing()), 4)

    def repair(self, problem=""):
        here = place.Place(engine=self.files["server_program"], model=self.model,
                            vision=self.files["vision_file"], embedding=self.data / "models/search",
                            problem=problem)
        kept = {"values": {"model": {"part": "model-compact"}, "machine": {"wanted": False}},
                "tuning": {"for": ["engine", "model-compact", 8], "file": str(self.model)}}
        (self.data / "host").mkdir()
        (self.data / "host/setup.json").write_text(json.dumps(kept))
        tools = setup.Tools(runtime=lambda: {"installed": True}, walls=lambda _: True)
        outside = setup.Outside(place=lambda: here, tools=tools,
                                system=lambda: {"virtualisation": {"processor": "on"}},
                                hardware=lambda: {"processor": {}, "memory": {}, "graphics": []})
        return setup.Setup(self.data, begin=None, again=None, outside=outside, add=True)

    def test_repair_does_not_reinstall_removed_model_or_change_place(self):
        repair = self.repair()
        state = repair.state()
        self.assertEqual(state["missing"], [])
        self.assertEqual(state["lacks"], ["Memory search"])
        self.assertEqual([part["id"] for part in state["review"]["items"]], ["embed"])
        work = repair._make_work(lambda: None)
        self.assertFalse({"prepare", "engine", "unpack-engine"} & {t.id for t in work.tasks})
        with patch("app.setup_work.write_place") as write:
            work._place()
        self.assertEqual(write.call_args.args[1]["model"], self.model)
        self.assertFalse((self.storage / "models.toml").exists())

    def test_named_manual_repair(self):
        self.run_in("prepared", "Live", False, model_file=self.old / "own.gguf")
        state = self.repair().state()
        self.assertIn('own.gguf for run “Live”', state["lacks"])
        self.assertEqual(len(state["missing"]), 1)
        self.assertIn('run “Live”', state["missing"][0])

    def test_referenced_setup_model_stays_available(self):
        self.run_in("branch", "Copy", False, model_file=self.model)
        self.assertIn("model", self.repair().steps)

    def test_damaged_place_does_not_skip_model_setup(self):
        self.assertIn("model", self.repair(problem="Cannot read location").steps)

    def test_custom_engine_can_still_be_chosen_without_reinstalling_compact(self):
        repair = self.repair()
        with patch.object(repair, "_mine", return_value=[{"model": "Custom"}]):
            step = next(s for s in repair.state()["steps"] if s["id"] == "engine")
        self.assertTrue(step["keep"])
        self.assertEqual(step["mine"], [{"model": "Custom"}])
        settings = {"url": "http://127.0.0.1:8099", "context": 32768, "model": "Custom",
                    "vision": False, "program": "engine.exe", "args": [], "folder": "",
                    "model_file": "", "seconds": 300}
        repair._do_step({"step": "engine", "values": settings})
        self.assertIn("model", repair.steps)
        self.assertIsNone(repair._keep_model)
        self.assertEqual(repair._server(), settings)
        self.assertNotIn("model", repair.kept["values"])

    def test_real_repair_choices_remain_without_a_model_download(self):
        repair = self.repair()
        repair.out.tools.runtime = lambda: {"installed": False}
        repair._do_step({"step": "machine", "values": {"wanted": True, "firewall": True}})
        wanted = {name for name, _ in repair._plan().wanted(repair.out.tools)}
        self.assertTrue({"vc-runtime", "qemu", "embed"} <= wanted)
        self.assertNotIn("model-compact", wanted)
