import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import SENTENCE, WorldTest, intake_data, load_tests


class Pins(WorldTest):
    def test_start_pins_the_base_of_origin_and_makes_the_branch_from_it(self):
        base = self.world.git(self.world.work, "rev-parse", "HEAD")
        self.world.git(self.world.work, "switch", "-q", "-c", "other")
        self.world.write("extra.txt", "local only\n")
        self.world.commit("local only")
        body = self.passes("start", SENTENCE)
        state = self.world.state()
        self.assertEqual(state["base"], base)
        self.assertTrue(state["branch"].startswith("sdlc/local-"))
        self.assertEqual(self.world.git(self.world.work, "rev-parse", "HEAD"), base)
        self.assertIn("intake.json", body["do"])
        self.assertEqual(body["progress"], "0 of 8 steps done, next: proposal")

    def test_the_config_comes_from_the_base_commit_not_the_working_tree(self):
        self.passes("start", SENTENCE)
        digest = self.world.state()["config_digest"]
        self.world.write(".sdlc/config.json", "{}")
        refused = self.refused("intake", "--file", self.world.file("i.json", intake_data()))
        self.assertIn("not clean", refused["reason"])
        self.assertEqual(self.world.state()["config_digest"], digest)

    def test_a_second_start_resumes_and_resets_nothing(self):
        self.propose()
        before = self.world.state()
        body = self.passes("start", SENTENCE)
        self.assertIn("Resuming", body["say"])
        self.assertEqual(self.world.state()["proposal"], before["proposal"])

    def test_a_branch_for_the_same_ticket_without_state_is_a_duplicate(self):
        import hashlib

        name = "sdlc/local-" + hashlib.sha256(SENTENCE.lower().encode()).hexdigest()[:8]
        self.world.git(self.world.work, "branch", name)
        self.assertIn("duplicate", self.refused("start", SENTENCE)["reason"])

    def test_a_request_with_an_apostrophe_can_come_on_stdin(self):
        request = "The report doesn't show a name's second word\n"
        self.passes("start", "-", text=request)
        self.assertEqual(self.world.state()["text"], request.strip())

    def test_an_empty_request_on_stdin_is_refused(self):
        self.assertIn("Say what to fix", self.refused("start", "-", text="  \n")["reason"])

    def test_untracked_files_alone_are_named_with_the_way_on(self):
        self.world.write("scratch one.txt", "x\n")
        self.world.write("notes.md", "x\n")
        reason = self.refused("start", SENTENCE)["reason"]
        for wanted in ("untracked", "scratch one.txt", "notes.md", ".git/info/exclude"):
            self.assertIn(wanted, reason)

    def test_a_changed_tracked_file_is_not_called_untracked(self):
        self.world.write("report.js", "x\n")
        self.world.write("notes.md", "x\n")
        reason = self.refused("start", SENTENCE)["reason"]
        self.assertIn("not clean", reason)
        self.assertIn("report.js", reason)
        self.assertNotIn("info/exclude", reason)

    def test_without_a_config_on_the_base_it_names_the_examples(self):
        self.world.git(self.world.work, "rm", "-q", ".sdlc/config.json")
        self.world.git(self.world.work, "commit", "-qm", "drop")
        self.world.git(self.world.work, "push", "-q", "origin", "main")
        self.assertIn("config.node.json", self.refused("start", SENTENCE)["reason"])

    def test_a_remote_that_does_not_answer_is_exit_2(self):
        self.world.git(self.world.work, "remote", "set-url", "origin", str(self.world.base / "gone.git"))
        self.refused("start", SENTENCE, code=2)

    def test_without_a_remote_it_refuses(self):
        self.world.git(self.world.work, "remote", "remove", "origin")
        self.assertIn("origin", self.refused("start", SENTENCE)["reason"])


class Issues(WorldTest):
    world_options = {"remote_url": "https://github.com/acme/demo.git"}
    ISSUE = {"number": 12, "title": "Name is cut", "body": "Red Fox shows as Red", "state": "OPEN"}

    def test_an_open_issue_becomes_the_ticket(self):
        self.world.plan_gh(issue=self.ISSUE, pulls=[])
        body = self.passes("start", "12")
        self.assertEqual(body["issue"], "Name is cut\n\nRed Fox shows as Red")
        self.assertEqual(self.world.state()["branch"], "sdlc/12-name-is-cut")

    def test_a_closed_issue_stops(self):
        self.world.plan_gh(issue=dict(self.ISSUE, state="CLOSED"), pulls=[])
        self.assertIn("not open", self.refused("start", "12")["reason"])

    def test_an_open_pull_request_for_the_issue_is_a_duplicate(self):
        self.world.plan_gh(issue=self.ISSUE, pulls=[{"number": 3, "title": "fix", "body": "Refs #12", "headRefName": "x"}])
        self.assertIn("already covers", self.refused("start", "12")["reason"])

    def test_unreadable_pull_requests_are_listed_as_not_verified(self):
        self.world.plan_gh(issue=self.ISSUE)
        self.passes("start", "12")
        self.assertIn("not verified", self.world.state()["not_checked"][0])

    def test_an_unreadable_issue_is_exit_2(self):
        self.world.plan_gh()
        self.refused("start", "12", code=2)


class Proposal(WorldTest):
    def test_a_tier_1_bug_asks_for_ok_and_states_both_limits(self):
        say = self.propose()["say"]
        self.assertIn("Tier 1 bug", say)
        self.assertIn("Type /ok", say)
        self.assertIn("This preview does not check apps: verify runs command-line programs only.", say)
        self.assertIn("Features stop after the proposal.", say)

    def test_a_feature_shows_the_proposal_and_stops(self):
        body = self.propose(kind="feature")
        self.assertIn("This stops here: it is a feature", body["say"])
        self.assertNotIn("Type /ok", body["say"])
        self.assertIn("Features stop after the proposal.", body["say"])
        self.world.say(body["say"])
        self.assertIn("block", json.dumps(self.world.ok()))

    def test_unsure_counts_as_yes(self):
        body = self.propose(risk={"answer": "unsure", "reason": "Not clear."})
        self.assertIn("Tier 3", body["say"])

    def test_a_file_missing_at_the_base_is_refused(self):
        self.passes("start", SENTENCE)
        path = self.world.file("i.json", intake_data(files=["nope.js"]))
        self.assertIn("does not exist", self.refused("intake", "--file", path)["reason"])

    def test_a_verdict_other_than_proceed_stops(self):
        self.passes("start", SENTENCE)
        self.refused("intake", "--file", self.world.file("i.json", intake_data(verdict="reject")))
        self.assertEqual(self.world.state()["phase"], "stopped")

    def test_the_tier_never_goes_down_after_answers(self):
        question = [{"id": "Q-1", "question": "Trim?", "recommended": "No"}]
        first = self.propose(questions=question, open={"answer": "yes", "reason": "Trim unclear."})
        self.assertIn("Q-1", first["say"])
        answers = self.world.file("a.json", {"answers": [{"id": "Q-1", "answer": "No"}]})
        self.passes("answers", "--file", answers)
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(questions=question)))
        self.assertIn("Tier 2", body["say"])
        self.assertIn("Trim? -> No", body["say"])

    def test_raise_only_raises(self):
        self.propose()
        self.refused("raise", "--tier", "1")
        self.assertIn("Tier 3", self.passes("raise", "--tier", "3")["say"])
        self.refused("raise", "--tier", "2")


class Approval(WorldTest):
    def blocked(self, result):
        self.assertEqual(result["decision"], "block", result)
        self.assertEqual(self.world.state()["phase"], "proposal")
        return result["reason"]

    def test_a_typed_ok_after_the_shown_proposal_starts_the_run(self):
        self.approve()
        self.assertEqual(self.world.state()["approval"]["by"], "typed command")

    def test_markdown_and_spacing_do_not_matter(self):
        say = self.propose()["say"]
        self.world.say("**Here it is**\n\n> " + say.replace("\n", "\n> ").replace("- ", "* "))
        self.assertIsNone(self.world.ok())

    def test_part_of_the_proposal_is_not_enough(self):
        say = self.propose()["say"]
        self.world.say(say[: len(say) // 2])
        self.assertIn("has not been shown", self.blocked(self.world.ok()))

    def test_a_text_from_before_the_proposal_does_not_count(self):
        say = self.propose()["say"]
        self.world.say(say, at="2020-01-01T00:00:00.000Z")
        self.blocked(self.world.ok())

    def test_text_after_ok_is_refused(self):
        self.world.say(self.propose()["say"])
        self.assertIn("takes no text", self.blocked(self.world.ok(args="but rename it")))

    def test_an_unattended_session_is_refused_with_the_terminal_steps(self):
        self.world.say(self.propose()["say"])
        for value in (None, "0", "true"):
            reason = self.blocked(self.world.ok(attended=value))
            self.assertIn("claude --resume " + self.world.session, reason)
            self.assertIn("cd '%s'" % self.world.work, reason)

    def test_scheduled_and_remote_sessions_are_refused(self):
        self.world.say(self.propose()["say"])
        for name in ("CLAUDE_CODE_HOST_SCHEDULED_RUN", "CLAUDE_CODE_REMOTE"):
            self.blocked(self.world.ok(env={name: ""}))

    def test_an_unreadable_transcript_is_refused(self):
        self.propose()
        self.world.transcript.unlink()
        self.assertIn("transcript", self.blocked(self.world.ok()))

    def test_a_revised_proposal_needs_to_be_shown_again(self):
        self.world.say(self.propose()["say"])
        self.passes("intake", "--file", self.world.file("i.json", intake_data(summary="Another summary.")))
        self.blocked(self.world.ok())


if __name__ == "__main__":
    unittest.main()
