import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, load_tests
from tests.test_door import Ticket
from tests.test_e2e import CASES, CLEAN, Flow, PythonRun
from tests.test_rounds import CLEARED, Launches
from tests.test_search import Searched

from core import config, diffs
from core.result import Refused

PRIVATE_NOTE = "Secret note: CONFIDENTIAL_PART_987654\n"
EVERY_BELOW = ("private/**/*", "src/auth/**/*", "**/private/**/*", "private/**/**")


def parsed(**lists):
    data = json.loads((ROOT / "examples" / "config.node.json").read_text())
    data.update(lists)
    return config.parse(json.dumps(data).encode())


class OpusS1(unittest.TestCase):
    def test_opus_s1_a_line_that_left_the_files_of_the_folder_open_is_refused(self):
        for field in ("never_read", "risky_paths"):
            for line in EVERY_BELOW:
                with self.subTest((field, line)):
                    with self.assertRaises(Refused):
                        parsed(**{field: [line]})

    def test_opus_s1_the_advised_line_covers_the_file_directly_in_the_folder(self):
        for field, why in (("never_read", "a never-read file"), ("risky_paths", "a risky path")):
            cfg = parsed(**{field: ["private/**"]})
            self.assertEqual(diffs.forbidden("private/notes.txt", cfg), why)


class OpusB1(Searched):
    def test_opus_b1_common_searches_go_on_in_a_repo_with_a_venv_that_holds_a_pem(self):
        for name in (".venv/lib/python3.13/site-packages/certifi/cacert.pem", "node_modules/pkg/test/cert.pem"):
            self.world.write(name, "KEY\n")
        self.world.write(".git/info/exclude", ".venv/\nnode_modules/\n")
        for given in ({"type": "py"}, {"glob": "*.{py,toml}"}, {"glob": "**/*.{ts,tsx}"}):
            with self.subTest(given):
                self.assertIsNone(self.denied("Grep", pattern="KEY", **given))
        for text in ("rg -t py KEY", "rg KEY"):
            with self.subTest(text):
                self.assertIsNone(self.command(text))


class OpusB2(Launches, Flow):
    def test_opus_b2_round_two_without_an_answer_does_not_end_the_ticket(self):
        self.second_round()
        self.good = CLEARED
        self.lose()
        self.review_with(before=[["git", "switch", "-q", "main"], [sys.executable, "-I", str(ROOT / "core" / "cli.py"),
                                                                    "start", SENTENCE + " again"]])
        self.world.git(self.world.work, "switch", "-q", self.branch)
        self.assertNotEqual(self.review_with(before=[["git", "switch", "-q", "main"]]), 0)
        self.world.git(self.world.work, "switch", "-q", self.branch)
        self.assertEqual(self.review_with(), 0)
        self.assertEqual((self.state()["phase"], self.state()["review_rounds"]), ("verify", 2))


class ReviewRules(unittest.TestCase):
    def sent_with(self, line):
        ticket = Ticket({"REVIEW.md": PRIVATE_NOTE, "report.js": "old\n"}, never_read=(line,))
        self.addCleanup(ticket.close)
        ticket.commit({"report.js": "new\n"})
        return ticket.pack()

    def test_opus_b3_review_rules_covered_by_a_name_pattern_are_not_sent(self):
        for line in ("*.md", "REVIEW.md"):
            with self.subTest(line):
                self.assertNotIn("CONFIDENTIAL_PART", self.sent_with(line))

    def test_neon_1_review_rules_listed_in_never_read_are_not_sent(self):
        self.assertNotIn("CONFIDENTIAL_PART", self.sent_with("REVIEW.md"))


class Neon2(Searched):
    def test_neon_2_a_redirection_neither_opens_a_named_file_nor_closes_a_folder_search(self):
        self.secrets_in_the_repo()
        for text in ("cat .env 2>/dev/null", "grep KEY .env 2>/dev/null"):
            with self.subTest(text):
                self.assertIsNotNone(self.command(text))
        self.assertIsNone(self.command("rg -n KEY 2>/dev/null"))


class OpusNonBlocking1(PythonRun):
    world_options = {
        "config": "python",
        "files": dict(PythonRun.world_options["files"], **{
            "tests/unit/test_other.py": "import unittest\n\nfrom report import format_name\n\n\n"
            "class Other(unittest.TestCase):\n    def test_cuts_at_the_space(self):\n"
            "        self.assertEqual(format_name(\"Red Fox\"), \"Name: Red\")\n",
        }),
    }

    def test_the_python_example_config_runs_from_start_to_pr_text(self):
        left_out = "tests/unit/test_other.py: its folder has no __init__.py"
        self.world.plan_codex([self.reply(CASES), self.reply(CLEAN)])
        self.to_gates()
        said = self.passes("gates")["say"]
        self.assertIn("A person must check", said)
        self.assertIn(left_out, said)
        self.passes("review")
        self.passes("verify")
        self.passes("finish")
        body = (self.world.ticket_dir() / "pr.md").read_text()
        checks = body.split("## Checks a person must do", 1)[1].split("\n## ", 1)[0]
        self.assertIn(left_out, checks)
        self.assertNotIn("- none", checks)


del PythonRun


if __name__ == "__main__":
    unittest.main()
