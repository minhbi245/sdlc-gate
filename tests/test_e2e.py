import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import NODE_FIXED, NODE_NEW_TEST, WorldTest, load_tests

from core.adapters import agentkit
from core.result import LIMIT_APPS, LIMIT_FEATURES

CASES = {
    "cases": [
        {"criterion": "AC-1", "args": ["--name", "Red Fox"], "stdin": None, "exit": 0, "lines": ["Name: Red Fox"], "manual": None},
        {"criterion": "AC-2", "args": ["--name", "Red"], "stdin": None, "exit": 0, "lines": ["Name: Red"], "manual": None},
    ]
}
CLEAN = {"findings": [], "earlier": []}
RED = {"file": "test/name.test.js", "tests": [{"name": "keeps a name with a space", "criteria": ["AC-1"]}]}
BUILT = {"tests": {"AC-1": ["keeps a name with a space"], "AC-2": ["keeps a single word"]}}


class Flow(WorldTest):
    test_file = "test/name.test.js"
    new_test = NODE_NEW_TEST
    program = "report.js"
    fixed = NODE_FIXED
    red_input = RED
    built_input = BUILT
    cases = CASES

    def setUp(self):
        if sys.platform != "darwin":
            self.skipTest("the sandbox exists only on macOS")
        super().setUp()

    def reach_approved(self):
        self.approve(files=[self.program])

    def reach_ready_for_red(self):
        self.world.plan_codex([self.reply(self.cases)])
        self.to_red()

    def reach_tested(self):
        self.reach_ready_for_red()
        self.write_test()
        self.red()

    def reach_checked(self):
        self.reach_tested()
        self.write_fix()
        self.built()
        self.passes("gates")

    def reply(self, answer, **more):
        return dict({"mode": "ok", "answer": answer}, **more)

    def to_red(self, **changes):
        self.approve(**dict({"files": [self.program]}, **changes))
        self.world.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.passes("expected")

    def write_test(self, text=None):
        self.world.write(self.test_file, text or self.new_test)
        return self.world.commit("add a failing test", self.test_file)

    def red(self):
        return self.passes("red", "--file", self.world.file("red.json", self.red_input))

    def write_fix(self, text=None, message="fix"):
        self.world.write(self.program, text or self.fixed)
        return self.world.commit(message, self.program)

    def built(self, data=None):
        return self.passes("built", "--file", self.world.file("built.json", data or self.built_input))

    def to_gates(self, **changes):
        self.to_red(**changes)
        self.write_test()
        self.red()
        self.write_fix()
        self.built()

    def to_review(self):
        self.to_gates()
        self.passes("gates")


class NodeRun(Flow):
    world_options = {"remote_url": "https://github.com/acme/demo.git"}

    def setUp(self):
        super().setUp()
        self.world.plan_codex([self.reply(CASES), self.reply(CLEAN)])

    def test_one_tier_1_bug_from_start_to_pr_text(self):
        self.to_review()
        self.passes("review")
        verify = self.passes("verify")
        self.assertTrue(verify["say"].startswith("PASS"), verify["say"])
        done = self.passes("finish")
        say = done["say"]
        self.assertEqual(done["progress"], "8 of 8 steps done")
        self.assertNotIn("Draft", say)
        self.assertIn("git push -u origin sdlc/local-", say)
        self.assertIn("gh pr create", say)
        self.assertIn(LIMIT_APPS, say)
        self.assertIn(LIMIT_FEATURES, say)
        body = (self.world.ticket_dir() / "pr.md").read_text()
        for wanted in ("## Goal", "| AC-1 |", "Red run: keeps a name with a space", "gpt-6.3-astra", "claude-sonnet-5-6",
                       "no new comments", "Names are not trimmed."):
            self.assertIn(wanted, body)
        self.assertNotIn("do not show the original bug", body)
        saved = json.loads((self.world.ticket_dir() / "verify" / self.world.state()["head"] / "AC-1.json").read_text())
        self.assertEqual(saved["base"]["status"], "FAIL")
        remote = self.world.git(self.world.remote, "for-each-ref", "--format=%(refname)")
        self.assertEqual(remote, "refs/heads/main")
        calls = self.world.codex_calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            args = call["args"]
            self.assertEqual(call["cwd_entries"], [])
            for flag in ("--ignore-user-config", "--ignore-rules", "read-only", 'web_search="disabled"', "shell_tool", "hooks"):
                self.assertIn(flag, args)
        self.assertIn("write the test report themselves", calls[1]["prompt"])

    def test_incomplete_protection_prints_no_push_command(self):
        self.world.plan_gh(unprotected=True, pulls=[])
        self.to_review()
        self.passes("review")
        self.passes("verify")
        say = self.passes("finish")["say"]
        self.assertIn("is missing", say)
        self.assertNotIn("git push -u", say)


class PythonRun(Flow):
    world_options = {
        "config": "python",
        "files": {
            "report.py": "import sys\n\n\ndef format_name(value):\n    return \"Name: \" + value.split(\" \")[0]\n\n\n"
            "if __name__ == \"__main__\":\n    print(format_name(sys.argv[sys.argv.index(\"--name\") + 1]))\n",
            "tests/__init__.py": "",
            "tests/test_old.py": "import unittest\n\nfrom report import format_name\n\n\nclass Old(unittest.TestCase):\n"
            "    def test_keeps_a_single_word(self):\n        self.assertEqual(format_name(\"Red\"), \"Name: Red\")\n",
        },
    }
    test_file = "tests/test_name.py"
    new_test = (
        "import unittest\n\nfrom report import format_name\n\n\nclass Name(unittest.TestCase):\n"
        "    def test_keeps_a_space(self):\n        self.assertEqual(format_name(\"Red Fox\"), \"Name: Red Fox\")\n"
    )
    program = "report.py"
    fixed = (
        "import sys\n\n\ndef format_name(value):\n    return \"Name: \" + value\n\n\nif __name__ == \"__main__\":\n"
        "    print(format_name(sys.argv[sys.argv.index(\"--name\") + 1]))\n"
    )
    red_input = {"file": "tests/test_name.py", "tests": [{"name": "test_keeps_a_space", "criteria": ["AC-1"]}]}
    built_input = {"tests": {"AC-1": ["test_keeps_a_space"], "AC-2": ["test_keeps_a_single_word"]}}

    def test_the_python_example_config_runs_from_start_to_pr_text(self):
        self.world.plan_codex([self.reply(CASES), self.reply(CLEAN)])
        self.to_review()
        self.passes("review")
        self.assertTrue(self.passes("verify")["say"].startswith("PASS"))
        self.passes("finish")


class Shown(Flow):
    def test_each_locked_case_is_shown_before_any_code(self):
        cases = {"cases": [CASES["cases"][0], {
            "criterion": "AC-2", "args": None, "stdin": None, "exit": None, "lines": None, "manual": "Open the report."}]}
        self.world.plan_codex([self.reply(cases)])
        self.approve()
        say = self.passes("expected")["say"]
        self.assertIn("AC-1: node report.js --name 'Red Fox' -> exit 0, lines: \"Name: Red Fox\"", say)
        self.assertIn("AC-2: check by hand: Open the report.", say)
        self.assertIn("Name: Red Fox", self.passes("expected")["say"])

    def test_the_build_step_names_the_fix_skill(self):
        self.world.plan_codex([self.reply(CASES)])
        self.to_red()
        self.write_test()
        self.assertIn("load the skill %s " % agentkit.STEPS["fix"], self.red()["do"])


class NoProgram(Flow):
    world_options = {"edit_config": lambda data: data.pop("verify")}

    def test_without_a_program_the_result_is_a_draft_that_lists_each_manual_check(self):
        self.world.plan_codex([self.reply(CLEAN)])
        self.to_review()
        self.passes("review")
        verify = self.passes("verify")
        self.assertTrue(verify["say"].startswith("BLOCKED"), verify["say"])
        done = self.passes("finish")
        title = (self.world.ticket_dir() / "pr-title.txt").read_text()
        body = (self.world.ticket_dir() / "pr.md").read_text()
        self.assertTrue(title.startswith("Draft:"))
        self.assertTrue(body.startswith("Not verified: AC-1"), body[:100])
        self.assertIn("BLOCKED", done["say"])
        self.assertIn("Draft", done["say"])
        for text in (verify["say"], done["say"], body):
            self.assertNotIn("PASS", text)
            self.assertIn("AC-1", text)
            self.assertIn("AC-2", text)
        self.assertEqual(len(self.world.codex_calls()), 1)


if __name__ == "__main__":
    unittest.main()
