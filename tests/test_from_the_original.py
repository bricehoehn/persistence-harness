"""The original program's own tests that hold here too. Their names do not begin with test_, so they would not be found;
they keep those names, so that a later version of them merges without trouble.

The others of the original are for its Mac version (mac_*, macos_vm, *.swift) or need a finished installer
(windows_update.ps1). folded.mjs, mac_connection.mjs and release_tree.py are run by .github/workflows/tests.yml."""
import os
import unittest

import repair
from repair import Repair  # noqa: F401

from app import setup_work
from harness import peer_store
from ui import managed

if os.name == "nt":
    from windows_vm import WindowsVM  # noqa: F401


class BothTogether(repair.Repair):
    """What the original changed, beside what only this version has."""

    def test_a_plan_can_say_both(self):
        fields = setup_work.Plan.__dataclass_fields__
        self.assertEqual((fields["nemo"].default, fields["keep_model"].default), (False, None))

    def test_a_nemochonk_run_is_repaired_and_a_retired_model_is_not_put_back(self):
        pack = self.data / "nemo" / "main.strata"
        self.run_in("prepared", "Nemo", False, model_file=pack)
        state = self.repair().state()
        self.assertIn("main.strata for run “Nemo”", state["lacks"])
        self.assertFalse([line for line in state["lacks"] if "dense.gguf" in line])
        self.assertNotIn("model-compact", [part["id"] for part in state["review"]["items"]])
        pack.parent.mkdir()
        pack.touch()
        self.assertNotIn("Nemo", " ".join(self.repair_again().state()["lacks"]))

    def repair_again(self):
        (self.data / "host" / "setup.json").unlink()
        (self.data / "host").rmdir()
        return self.repair()

    def test_the_folder_of_the_connections_is_known(self):
        """Settings would else name it under "Files the program does not know"."""
        self.assertEqual(peer_store.FOLDER.parent.name, "storage")
        self.assertIn(peer_store.FOLDER.name, managed._OPTIONAL)


# (its own tests run once, under Repair)
for name in [name for name in vars(Repair) if name.startswith("test_")]:
    setattr(BothTogether, name, None)


if __name__ == "__main__":
    unittest.main()
