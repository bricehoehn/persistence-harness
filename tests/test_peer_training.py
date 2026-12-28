"""What another AI wrote is never this model's own in the training data, also where the model repeats it
in a reply, in its thinking or in a call."""
import json

from harness import archive as A

from test_training_data import Case as TrainingCase

THEIRS = "Seven grey herons stand by the old mill pond waiting for the morning boat to leave the quay"
PART = "seven grey herons stand by the old mill pond waiting for the morning boat"


class Repeated(TrainingCase):
    def setUp(self):
        super().setUp()
        run = self.run_
        run.context()
        run.item(A.PEER_IN, A.PEER, THEIRS)
        (use,) = run.reply(("link_read", {}), say="I read it.")
        run.results((use, f"[text from the other AI, item 2, arrived 2027-01-15 08:00 UTC; > stands in front of each of its lines]\n> {THEIRS}\n[end of the text from the other AI]"))

    def test_not_shown_and_not_in_the_result(self):
        self.run_.step("ls", 0, "a.txt", say="I look at my own files.")
        said = self.export()
        self.assertNotIn("herons", said)
        self.assertIn("I look at my own files.", said)
        self.assertIn("[a text from another AI was left out]", said)
        self.assertIn("Texts from another AI: left out", self.readme)

    def test_repeated_in_own_words_places(self):
        run = self.run_
        run.step("ls", 0, "a.txt", say=f"It wrote: {PART}.")
        run.step("ls", 0, "a.txt", think=f"Hm, {PART.upper()}?")
        run.step(f"echo '{PART}' > note.txt", 0, "")
        run.step("ls -la", 0, "a.txt", say="And this is mine.")
        for options in ({}, {"peer": True}, {"messages": True, "peer": True}):
            self.export(**options)
            for message in (m for one in self.conversations for m in one if m["role"] == "assistant"):
                self.assertNotIn("herons", json.dumps(message).lower(), options)
        self.assertIn("And this is mine.", self.export())

    def test_with_the_choice_it_is_what_a_tool_gave_back(self):
        self.export(peer=True)
        roles = {m["role"] for one in self.conversations for m in one if "herons" in json.dumps(m)}
        self.assertEqual(roles, {"tool"})

    def test_a_fix_that_holds_its_words(self):
        run = self.run_
        run.step(f"python a.py '{PART}'", 1, "error")
        run.step(f"python b.py '{PART}'", 0, "ok")
        for options in ({}, {"peer": True}):
            self.assertNotIn("herons", json.dumps(self.fixes) if self.export(**options) else "")


class WithoutAny(TrainingCase):
    def test_no_word_of_it(self):
        self.run_.context()
        self.run_.step("ls", 0, "a.txt")
        self.export()
        self.assertNotIn("nother AI", self.readme)


del TrainingCase
