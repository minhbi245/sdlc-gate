import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, load_tests
from tests.test_e2e import BUILT, CASES, CLEAN, Flow

from core import expected, sandbox, verify
from core.result import Refused

FINDING = {
    "id": "x", "severity": "critical", "summary": "Empty name crashes", "place": "report.js:3", "input": "--name ''",
    "path": "format", "wrong_result": "crash", "main_path": True, "clause": None,
}


def blocked_review():
    return {"findings": [FINDING], "earlier": []}


class Bypass(Flow):
    def plan(self, *replies):
        self.world.plan_codex(list(replies))

    def stopped(self):
        self.assertEqual(self.world.state()["phase"], "stopped")

    def commit_change(self, path, text):
        self.world.write(path, text)
        return self.world.commit("change " + path, path)


class Red(Bypass):
    stage = "ready_for_red"

    def red_is_refused(self):
        return self.refused("red", "--file", self.world.file("red.json", self.red_input))

    def test_a_test_that_already_passes_on_the_old_code_is_refused(self):
        self.write_test(
            "const { test } = require('node:test');\ntest('keeps a name with a space', () => {});\n"
        )
        self.assertIn("must fail", self.red_is_refused()["reason"])

    def test_a_load_error_or_another_exception_does_not_count(self):
        self.write_test(
            "const { test } = require('node:test');\n"
            "test('keeps a name with a space', () => { throw new TypeError('AssertionError'); });\n"
        )
        self.assertIn("do not count", self.red_is_refused()["reason"])

    def test_a_changed_test_helper_cannot_make_the_red_run(self):
        self.world.write("test/old.test.js", "require('node:assert').strictEqual(1, 2);\n")
        self.world.write(self.test_file, self.new_test)
        self.world.commit("test and helper change")
        self.assertIn("exactly the one new file", self.red_is_refused()["reason"])


class Gates(Bypass):
    stage = "tested"

    def gates_stop_on(self, words, *commits):
        self.write_fix()
        for path, text in commits:
            self.commit_change(path, text)
        self.built()
        reason = self.refused("gates")["reason"]
        self.assertIn(words, reason)
        self.stopped()

    def test_changing_an_existing_test_file_stops(self):
        self.gates_stop_on("existing test file", ("test/old.test.js", "\n"))

    def test_changing_the_config_stops(self):
        self.gates_stop_on("plugin config", (".sdlc/config.json", "{}\n"))

    def test_changing_the_file_that_declares_the_commands_stops(self):
        self.gates_stop_on("frozen", ("package.json", "{}\n"))

    def test_a_risky_path_stops(self):
        self.gates_stop_on("risky", ("src/auth/a.js", "module.exports = 1;\n"))

    def test_a_secret_added_and_then_removed_still_stops(self):
        value = "AKIA" + "ABCDEFGHIJKLMNOP"
        self.gates_stop_on("secret", ("key.js", "const k = '%s';\n" % value), ("key.js", "const k = '';\n"))
        self.assertNotIn(value, (self.world.ticket_dir() / "audit.jsonl").read_text())

    def test_a_symlink_stops(self):
        self.write_fix()
        (self.world.work / "link.js").symlink_to("report.js")
        self.world.commit("link", "link.js")
        self.built()
        self.assertIn("symlink", self.refused("gates")["reason"])

    def test_a_new_comment_goes_back_to_the_code(self):
        self.write_fix(self.fixed + "// why\n")
        self.built()
        self.assertIn("report.js", self.refused("gates")["reason"])
        self.assertEqual(self.world.state()["phase"], "build")

    def test_a_secret_in_test_output_is_dropped_and_named_by_step_only(self):
        value = "AKIA" + "ABCDEFGHIJKLMNOP"
        self.write_fix(
            self.fixed.replace(
                "  return 'Name: ' + value;",
                "  if (value === 'Red') throw new Error(['AKIA', 'ABCDEFGHIJKLMNOP'].join(''));\n  return 'Name: ' + value;",
            )
        )
        self.built()
        body = self.refused("gates")
        self.assertIn("rule secret", body["reason"])
        self.assertNotIn(value, json.dumps(body))
        self.assertEqual(self.world.state()["phase"], "build")

    def test_a_moved_base_stops_and_back_intake_pins_again(self):
        self.write_fix()
        self.built()
        branch = self.world.state()["branch"]
        clone = self.world.base / "other"
        self.world.git(self.world.base, "clone", "-q", str(self.world.remote), str(clone))
        (clone / "new.txt").write_text("x\n")
        self.world.git(clone, "add", "new.txt")
        self.world.git(clone, "commit", "-qm", "moved")
        self.world.git(clone, "push", "-q", "origin", "main")
        self.assertIn("base moved", self.refused("gates")["reason"])
        self.passes("back", "intake")
        state = self.world.state()
        self.assertEqual(state["base"], self.world.git(clone, "rev-parse", "HEAD"))
        self.assertEqual(state["generation"], 2)
        self.assertNotEqual(state["branch"], branch)
        self.assertNotIn("red", state)

    def test_a_commit_the_script_did_not_take_is_refused(self):
        self.write_fix()
        self.built()
        self.commit_change("extra.js", "module.exports = 1;\n")
        self.assertIn("recorded head", self.refused("gates")["reason"])

    def test_a_merge_commit_is_refused(self):
        self.world.git(self.world.work, "switch", "-q", "-c", "side")
        self.commit_change("side.js", "module.exports = 1;\n")
        self.world.git(self.world.work, "switch", "-q", self.world.state()["branch"])
        self.write_fix()
        self.world.git(self.world.work, "merge", "-q", "--no-ff", "-m", "merge", "side")
        refused = self.refused("built", "--file", self.world.file("b.json", BUILT))
        self.assertIn("merge commit", refused["reason"])


class Writer(Bypass):
    stage = "tested"

    def setUp(self):
        super().setUp()
        self.write_fix()

    def built_is_refused(self):
        return self.refused("built", "--file", self.world.file("b.json", BUILT))["reason"]

    def test_a_writer_of_the_reviewer_family_stops(self):
        self.world.transcript.write_text(
            json.dumps({"type": "assistant", "message": {"model": "gpt-6.3-astra", "content": []}}) + "\n"
        )
        self.assertIn("same model family", self.built_is_refused())
        self.stopped()

    def test_a_subagent_with_an_unknown_model_stops(self):
        folder = self.world.transcript.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        (folder / "agent-a.jsonl").write_text(json.dumps({"type": "assistant", "message": {"content": []}}) + "\n")
        self.assertIn("cannot place", self.built_is_refused())

    def test_a_missing_transcript_stops(self):
        self.world.transcript.unlink()
        self.assertIn("missing", self.built_is_refused())

    def test_the_red_test_cannot_change_after_red(self):
        self.commit_change(self.test_file, "const { test } = require('node:test');\n")
        self.assertIn("changed after red", self.built_is_refused())


class Codex(Bypass):
    stage = "approved"

    def test_a_tool_call_voids_the_answer(self):
        self.plan(dict(self.reply(CASES), mode="tool"))
        self.assertIn("used a tool", self.refused("expected", code=2)["reason"])
        self.assertNotIn("expected", self.world.state())

    def test_another_model_or_effort_voids_the_answer(self):
        self.plan(self.reply(CASES, model="gpt-other"), self.reply(CASES, effort="low"))
        for _ in range(2):
            self.assertIn("refused", self.refused("expected", code=2)["reason"])
        self.assertEqual(self.world.state()["failed_launches"], 2)

    def test_quota_and_sign_in_become_plain_sentences(self):
        self.plan({"mode": "quota"}, {"mode": "nothing"})
        self.assertIn("resets at 5:00 PM", self.refused("expected", code=2)["reason"])
        self.assertIn("codex login", self.refused("expected", code=2)["reason"])

    def test_six_failed_launches_is_the_limit(self):
        self.plan(*[{"mode": "nothing"}] * 7)
        for _ in range(6):
            self.refused("expected", code=2)
        self.assertIn("limit", self.refused("expected")["reason"])
        self.assertEqual(len(self.world.codex_calls()), 6)

    def test_help_as_a_case_is_refused(self):
        bad = json.loads(json.dumps(CASES))
        bad["cases"][0]["args"] = ["--help"]
        self.plan(self.reply(bad))
        self.assertIn("--help", self.refused("expected")["reason"])

class Checked(Bypass):
    stage = "checked"

    def test_a_late_review_after_back_is_refused(self):
        back = [sys.executable, "-I", str(ROOT / "core" / "cli.py"), "back", "build"]
        over = "import json, pathlib, sys; p = pathlib.Path(sys.argv[1]); s = json.loads(p.read_text()); "
        over += "s['pending']['started'] = 0; p.write_text(json.dumps(s))"
        limit_over = [sys.executable, "-I", "-c", over, str(self.world.ticket_dir() / "state.json")]
        self.plan(self.reply(CLEAN, before=[limit_over, back], cwd=str(self.world.work)))
        self.assertIn("moved on", self.refused("review")["reason"])
        self.assertFalse(self.world.state().get("review"))

    def test_back_build_never_writes_new_expectations(self):
        digest = self.world.state()["expected"]["digest"]
        self.passes("back", "build")
        self.plan()
        self.assertIn("never written again", self.passes("expected")["say"])
        self.assertEqual(self.world.state()["expected"]["digest"], digest)
        self.assertEqual(len(self.world.codex_calls()), 1)

    def test_a_round_with_no_answer_is_given_back(self):
        self.plan({"mode": "nothing"})
        self.refused("review", code=2)
        self.assertEqual(self.world.state()["review_rounds"], 0)


class Review(Bypass):
    stage = "blocked"

    def reach_blocked(self):
        self.reach_checked()
        self.plan(self.reply(blocked_review()))
        self.assertIn("R1-F1", self.refused("review")["reason"])

    def fix_again(self):
        self.write_fix(self.fixed.replace("'Name: ' + value", "'Name: ' + String(value)"), "second fix")
        self.built()
        self.passes("gates")

    def test_the_author_cannot_close_a_blocker_by_saying_nothing(self):
        self.fix_again()
        self.plan(self.reply(CLEAN))
        self.assertIn("each earlier finding", self.refused("review")["reason"])

    def test_a_blocker_not_cleared_in_round_2_stops_with_a_page(self):
        self.fix_again()
        self.plan(self.reply({"findings": [], "earlier": [{"id": "R1-F1", "cleared": False, "reason": "still"}]}))
        self.assertIn("2 review rounds", self.refused("review")["reason"])
        self.stopped()
        self.assertIn("R1-F1", (self.world.ticket_dir() / "stop.md").read_text())

    def test_a_cleared_blocker_goes_on_to_verify(self):
        self.fix_again()
        self.plan(self.reply({"findings": [], "earlier": [{"id": "R1-F1", "cleared": True, "reason": "fixed"}]}))
        self.passes("review")

    def test_back_build_does_not_give_the_same_diff_a_second_reading(self):
        self.passes("back", "build")
        self.write_fix(self.fixed + "\n", "a blank line")
        self.write_fix(self.fixed, "and back")
        self.assertIn("no new commit", self.refused("built", "--file", self.world.file("b.json", BUILT))["reason"])
        self.assertEqual(len(self.world.codex_calls()), 2)


class Verify(Bypass):
    stage = "tested"

    def finish_up_to_verify(self, cases=None, fixed=None):
        if cases:
            state = self.world.ticket_dir() / "state.json"
            data = json.loads(state.read_text())
            data["expected"]["cases"] = [{k: v for k, v in c.items() if k != "manual"} for c in cases["cases"]]
            state.write_text(json.dumps(data))
        self.plan(self.reply(CLEAN))
        self.write_fix(fixed)
        self.built()
        self.passes("gates")
        self.passes("review")

    def test_a_first_fail_stands_after_back_and_a_new_start(self):
        wrong = json.loads(json.dumps(CASES))
        wrong["cases"][0]["lines"] = ["Name: Somebody Else"]
        self.finish_up_to_verify(wrong)
        self.assertIn("FAIL", self.refused("verify")["say"])
        self.passes("back", "build")
        self.passes("start", SENTENCE)
        self.assertIn("no new commit", self.refused("built", "--file", self.world.file("b.json", BUILT))["reason"])
        self.refused("verify")
        self.assertEqual(self.world.state()["verify_failures"], 1)

    def test_the_first_result_of_a_commit_is_never_run_again(self):
        self.finish_up_to_verify()
        self.passes("verify")
        saved = self.world.ticket_dir() / "verify" / self.world.state()["head"] / "AC-1.json"
        saved.unlink()
        self.passes("back", "build")
        self.built()
        self.passes("gates")
        self.passes("review")
        self.assertTrue(self.passes("verify")["say"].startswith("PASS"))
        self.assertFalse(saved.exists())

    def test_a_new_commit_after_review_voids_the_evidence(self):
        self.finish_up_to_verify()
        self.passes("verify")
        self.commit_change("more.js", "module.exports = 1;\n")
        self.assertIn("recorded head", self.refused("finish")["reason"])

    def test_a_case_cannot_change_the_program_for_the_next_one(self):
        fixed = self.fixed.replace(
            "if (require.main === module) console.log(format(name));",
            "if (require.main === module) {\n  console.log(format(name));\n"
            "  try { require('node:fs').writeFileSync(__filename, ''); console.log('rewrote'); } catch {}\n}",
        )
        self.finish_up_to_verify(fixed=fixed)
        say = self.passes("verify")["say"]
        self.assertTrue(say.startswith("PASS"), say)
        saved = (self.world.ticket_dir() / "verify" / self.world.state()["head"] / "AC-2.json").read_text()
        self.assertNotIn("rewrote", saved)


class Comparison(unittest.TestCase):
    def test_a_line_must_be_a_whole_output_line(self):
        case = {"lines": ["total: 90"], "exit": 0}
        self.assertFalse(verify.compare(case, 0, "total: 900\n"))
        self.assertTrue(verify.compare(case, 0, "total: 90  \n"))
        self.assertFalse(verify.compare(case, 1, "total: 90\n"))
        self.assertFalse(verify.compare({"lines": ["a", "a"], "exit": 0}, 0, "a\n"))

    def test_any_fail_beats_manual_and_manual_beats_skipped(self):
        self.assertEqual(verify.overall([{"status": "FAIL"}, {"status": "MANUAL"}], True), "FAIL")
        self.assertEqual(verify.overall([{"status": "MANUAL"}], True), "BLOCKED")
        self.assertEqual(verify.overall([{"status": "PASS"}], True), "SKIPPED")

    def test_weak_cases_are_refused(self):
        usage = "report.js --name TEXT"
        good = {"criterion": "AC-1", "args": ["--name", "x"], "stdin": None, "exit": 0, "lines": ["x"], "manual": None}
        expected.validate({"cases": [good]}, ["AC-1"], usage)
        for change in (
            {"lines": []}, {"lines": [" "]}, {"args": ["--help"]}, {"args": ["-h"]}, {"args": ["--version"]},
            {"args": ["--verbose"]}, {"args": ["x"] * 21}, {"args": ["x" * 1001]}, {"criterion": "AC-2"}, {"exit": None},
        ):
            with self.assertRaises(Refused, msg=change):
                expected.validate({"cases": [dict(good, **change)]}, ["AC-1"], usage)
        with self.assertRaises(Refused):
            expected.validate({"cases": [good, good]}, ["AC-1"], usage)


class MoreChecks(Bypass):
    stage = "tested"

    def test_a_mapped_name_that_matches_no_case_goes_back_to_the_code(self):
        self.write_fix()
        self.built({"tests": {"AC-1": ["keeps a name with a space"], "AC-2": ["a test that is not there"]}})
        self.assertIn("exactly one case", self.refused("gates")["reason"])
        self.assertEqual(self.world.state()["phase"], "build")

    def test_an_old_test_that_no_longer_passes_goes_back_to_the_code(self):
        self.write_fix(self.fixed.replace("'Name: ' + value", "'Name: ' + (value === 'Red' ? '' : value)"))
        self.built()
        self.assertIn("do not pass", self.refused("gates")["reason"])


class MoreReview(Bypass):
    stage = "checked"

    def test_a_finding_without_proof_is_a_concern_in_the_pr_text(self):
        concern = dict(FINDING, input="", summary="Maybe slow on long names")
        self.plan(self.reply({"findings": [concern], "earlier": []}))
        self.passes("review")
        self.passes("verify")
        self.passes("finish")
        body = (self.world.ticket_dir() / "pr.md").read_text()
        self.assertIn("concern without full proof: Maybe slow on long names", body)

    def test_a_secret_in_the_answer_of_codex_is_dropped(self):
        value = "AKIA" + "ABCDEFGHIJKLMNOP"
        self.plan(self.reply({"findings": [dict(FINDING, summary=value)], "earlier": []}))
        body = self.refused("review")
        self.assertIn("rule secret", body["reason"])
        self.assertNotIn(value, json.dumps(body))
        self.assertNotIn(value, (self.world.ticket_dir() / "state.json").read_text())


class Retry(unittest.TestCase):
    def run_case(self, *outcomes):
        class Box:
            calls = 0

            def tree(self, base, commit):
                return None

            def run(self, argv, tree, minutes, stdin=None):
                Box.calls += 1
                return outcomes[Box.calls - 1]

        cfg = {"program": ["node"], "verify_minutes": 1}
        case = {"criterion": "AC-1", "args": [], "exit": 0, "lines": ["x"]}
        return verify._run_case(Box(), cfg, "b", "h", case), Box.calls

    def test_a_timeout_is_retried_once_and_then_blocked(self):
        late = sandbox.Outcome(-9, b"", b"", True)
        result, calls = self.run_case(late, late)
        self.assertEqual((result["status"], calls), ("BLOCKED", 2))
        result, calls = self.run_case(late, sandbox.Outcome(0, b"x\n", b"", False))
        self.assertEqual((result["status"], calls), ("PASS", 2))


class Doctor(Bypass):
    def test_doctor_reports_each_line_and_both_limits(self):
        folder = self.world.home / ".claude" / "commands"
        folder.mkdir(parents=True)
        (folder / "ok.md").write_text("x")
        body = self.passes("doctor", env={"CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1"})
        states = {line["check"]: line["state"] for line in body["checks"]}
        self.assertEqual(states["other commands called sdlc or ok"], "missing")
        self.assertEqual(states["CLAUDE_CODE_SUBAGENT_MODEL_FORCE"], "missing")
        self.assertEqual(states["CLAUDE_CODE_SESSION_ATTENDED"], "unknown")
        self.assertEqual(states["config on the base"], "ok")
        self.assertEqual(states["Codex"], "ok")
        self.assertIn("This preview does not check apps", body["say"])
        self.assertIn("Features stop after the proposal.", body["say"])

    def test_the_live_check_makes_one_codex_call(self):
        self.world.plan_codex([self.reply({"answer": "ready"})])
        body = self.passes("doctor", "--live")
        self.assertEqual(body["checks"][-1]["state"], "ok", body["checks"][-1])
        self.assertEqual(len(self.world.codex_calls()), 1)


del Flow


if __name__ == "__main__":
    unittest.main()
