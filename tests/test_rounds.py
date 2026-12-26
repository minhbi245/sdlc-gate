import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, load_tests
from tests.test_bypass import blocked_review
from tests.test_e2e import CLEAN, Flow

CLI = [sys.executable, "-I", str(ROOT / "core" / "cli.py")]
KILL = (
    "import json,os,pathlib,signal,sys;"
    "os.kill(json.loads(pathlib.Path(sys.argv[1]).read_text())['pending']['pid'],signal.SIGTERM)"
)
CLEARED = {"findings": [], "earlier": [{"id": "R1-F1", "cleared": True, "reason": "fixed"}]}
LIMIT = "Codex failed 6 times on this ticket, which is the limit. A person takes over."


class Launches:
    stage = "checked"
    number, good = 1, CLEAN

    def setUp(self):
        super().setUp()
        self.own = self.world.ticket_dir() / "state.json"
        self.branch = self.state()["branch"]

    def state(self):
        return json.loads(self.own.read_text())

    def counts(self):
        state = self.state()
        return state["review_rounds"], state["failed_launches"]

    def review_with(self, **reply):
        self.world.plan_codex([dict({"mode": "ok", "answer": self.good, "cwd": str(self.world.work)}, **reply)])
        done = subprocess.run(CLI + ["review"], cwd=str(self.world.work), env=self.world.env, capture_output=True)
        return done.returncode

    def lose(self, times=1):
        for _ in range(times):
            self.assertLess(self.review_with(before=[[sys.executable, "-I", "-c", KILL, str(self.own)]]), 0)

    def second_round(self):
        self.world.plan_codex([self.reply(blocked_review())])
        self.assertIn("R1-F1", self.refused("review")["reason"])
        self.fix_with("second fix", "String(value)")

    def fix_with(self, message, expression):
        self.write_fix(self.fixed.replace("'Name: ' + value", "'Name: ' + " + expression), message)
        self.built()
        self.passes("gates")


class EachRound(Launches):
    def assert_no_round_and_then_the_same_round(self):
        before = len(self.world.codex_calls())
        self.assertEqual(self.counts(), (self.number - 1, 1))
        self.assertEqual(self.review_with(), 0)
        self.assertEqual((self.state()["phase"], self.counts()), ("verify", (self.number, 1)))
        self.assertEqual(self.state()["reviews"][-1]["round"], self.number)
        self.assertEqual("R1-F1" in self.world.codex_calls()[before]["prompt"], self.number == 2)

    def test_a_killed_launch_is_no_round(self):
        self.lose()
        self.assert_no_round_and_then_the_same_round()

    def test_a_start_of_another_ticket_during_the_launch_gives_no_round(self):
        self.review_with(before=[["git", "switch", "-q", "main"], CLI + ["start", SENTENCE + " again"]])
        self.assertEqual(len(list((self.world.work / ".git" / "sdlc").glob("*/state.json"))), 2)
        self.world.git(self.world.work, "switch", "-q", self.branch)
        self.assert_no_round_and_then_the_same_round()

    def test_a_switch_of_the_branch_during_the_launch_gives_no_round(self):
        self.assertNotEqual(self.review_with(before=[["git", "switch", "-q", "main"]]), 0)
        self.world.git(self.world.work, "switch", "-q", self.branch)
        self.assert_no_round_and_then_the_same_round()

    def test_a_failed_call_is_no_round(self):
        self.assertNotEqual(self.review_with(mode="nothing"), 0)
        self.assert_no_round_and_then_the_same_round()

    def test_a_call_that_returned_something_and_failed_is_no_round(self):
        self.assertNotEqual(self.review_with(mode="tool"), 0)
        self.assert_no_round_and_then_the_same_round()

    def test_an_answer_in_the_wrong_form_is_no_round(self):
        self.assertNotEqual(self.review_with(answer={"findings": "none"}), 0)
        self.assert_no_round_and_then_the_same_round()


class FirstRound(EachRound, Flow):
    pass


class SecondRound(EachRound, Flow):
    stage = "second"
    number, good = 2, CLEARED

    def reach_second(self):
        self.reach_checked()
        self.own = self.world.ticket_dir() / "state.json"
        self.second_round()


class TheLimit(Launches, Flow):
    def stops_with_no_further_call(self):
        calls = len(self.world.codex_calls())
        self.assertEqual(self.review_with(), 1)
        self.assertEqual(len(self.world.codex_calls()), calls)
        self.assertEqual((self.state()["phase"], self.state()["stopped"]), ("stopped", LIMIT))

    def test_after_five_lost_launches_round_two_is_still_stored_and_reaches_verify(self):
        self.second_round()
        self.lose(5)
        self.good = CLEARED
        self.assertEqual(self.review_with(), 0)
        self.assertEqual((self.state()["phase"], self.counts()), ("verify", (2, 5)))

    def test_the_sixth_lost_launch_stops_the_ticket_also_across_back_build(self):
        self.second_round()
        self.lose(3)
        self.passes("back", "build")
        self.fix_with("third fix", "`${value}`")
        self.lose(3)
        self.assertEqual(self.counts(), (1, 6))
        self.stops_with_no_further_call()

    def test_a_lost_launch_in_round_one_counts_into_the_same_six(self):
        self.lose(2)
        self.second_round()
        self.lose(4)
        self.assertEqual(self.counts(), (1, 6))
        self.stops_with_no_further_call()


if __name__ == "__main__":
    unittest.main()
