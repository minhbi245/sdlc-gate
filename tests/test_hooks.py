import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, WorldTest, intake_data, load_tests

CAPTURED_SUBMIT = {
    "prompt_id": "d139a93b-d893-4dc2-b940-157ce010743a",
    "permission_mode": "auto",
    "hook_event_name": "UserPromptSubmit",
    "prompt": "/ok",
}
CAPTURED_EXPANSION = {
    "prompt_id": "d139a93b-d893-4dc2-b940-157ce010743a",
    "permission_mode": "auto",
    "hook_event_name": "UserPromptExpansion",
    "expansion_type": "slash_command",
    "command_name": "sdlc:ok",
    "command_args": "",
    "command_source": "plugin",
    "prompt": "/sdlc:ok",
}


class Fence(WorldTest):
    def denied(self, tool, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def test_with_no_open_ticket_it_allows_and_says_nothing(self):
        self.assertIsNone(self.denied("Bash", command="git push origin main"))

    def test_publishing_commands_are_refused_while_a_ticket_is_open(self):
        self.passes("start", SENTENCE)
        for command in (
            "git push",
            "git -C '/a b' push --force",
            "cd /tmp && git push origin x",
            "sh -c 'git push'",
            "gh pr create --fill",
            "gh pr merge 3 --squash",
            "env X=1 gh pr merge",
            "gh api -X DELETE repos/a/b",
            "gh api repos/a/b/issues -f title=x",
            "gh api graphql -f query=x",
        ):
            self.assertTrue(self.denied("Bash", command=command), command)
        for command in ("git status", "git commit -m 'push later'", "gh pr view 1", "gh api repos/a/b", "npm test"):
            self.assertIsNone(self.denied("Bash", command=command), command)

    def test_the_text_of_a_request_on_stdin_is_not_read_as_commands(self):
        self.passes("start", SENTENCE)
        body = "it's broken: git push and .env"
        self.assertIsNone(self.denied("Bash", command="sdlc-gate start - <<'SDLC_REQUEST'\n%s\nSDLC_REQUEST" % body))
        self.assertTrue(self.denied("Bash", command="sh <<'END'\ngit push\nEND"))
        self.assertTrue(self.denied("Bash", command="sdlc-gate start - <<'END'\nx\nEND\ngit push"))

    def test_the_state_folder_cannot_be_written_but_can_be_read(self):
        self.passes("start", SENTENCE)
        state = self.world.ticket_dir() / "state.json"
        self.assertTrue(self.denied("Write", file_path=str(state)))
        self.assertTrue(self.denied("Edit", file_path=".git/sdlc/x/state.json"))
        for command in ("echo x > .git/sdlc/a/state.json", "rm -rf .git/sdlc", "cp a '%s'" % state):
            self.assertTrue(self.denied("Bash", command=command), command)
        self.assertIsNone(self.denied("Bash", command="cat '%s'" % state))
        self.assertIsNone(self.denied("Read", file_path=str(state)))

    def test_never_read_files_are_refused_to_file_tools_and_bash(self):
        self.world.write("notes.txt", "x")
        self.passes_after_commit()
        self.world.write(".env", "A=1\n")
        for tool, given in (
            ("Read", {"file_path": str(self.world.work / ".env")}),
            ("Edit", {"file_path": "secrets/token.txt"}),
            ("Grep", {"pattern": "x", "path": ".env"}),
            ("Glob", {"pattern": "**/.env*"}),
            ("Bash", {"command": "cat .env"}),
            ("Bash", {"command": "cat .e*"}),
            ("Bash", {"command": "git show HEAD:.env"}),
            ("Bash", {"command": "head < ~/.ssh/id_rsa"}),
        ):
            self.assertTrue(self.denied(tool, **given), (tool, given))
        self.assertIsNone(self.denied("Read", file_path="report.js"))

    def passes_after_commit(self):
        self.world.commit("notes")
        self.world.git(self.world.work, "push", "-q", "origin", "main")
        self.passes("start", SENTENCE)

    def test_the_hooks_record_the_session_and_the_subagent(self):
        self.passes("start", SENTENCE)
        self.world.hook(dict(CAPTURED_SUBMIT))
        self.world.hook({"hook_event_name": "SubagentStop", "agent_id": "a1", "agent_transcript_path": "/nowhere.jsonl"})
        rows = (self.world.ticket_dir() / "sessions.jsonl").read_text()
        self.assertIn(self.world.session, rows)
        self.assertIn("/nowhere.jsonl", rows)


class CapturedShapes(WorldTest):
    def test_only_the_expansion_event_records_the_ok(self):
        self.world.say(self.propose()["say"])
        attended = {"CLAUDE_CODE_SESSION_ATTENDED": "1"}
        self.world.hook(dict(CAPTURED_SUBMIT), env=attended)
        self.assertEqual(self.world.state()["phase"], "proposal")
        self.world.hook(dict(CAPTURED_EXPANSION, command_name="sdlc:sdlc"), env=attended)
        self.assertEqual(self.world.state()["phase"], "proposal")
        self.assertIsNone(self.world.hook(dict(CAPTURED_EXPANSION), env=attended))
        self.assertEqual(self.world.state()["phase"], "expected")

    def test_the_refusal_of_a_feature_states_both_limits(self):
        self.world.say(self.propose(kind="feature")["say"])
        reason = self.world.ok()["reason"]
        self.assertIn("This preview does not check apps", reason)
        self.assertIn("Features stop after the proposal.", reason)

    def test_a_feature_stays_a_feature_after_going_back(self):
        self.propose(kind="feature")
        self.passes("back", "intake")
        say = self.passes("intake", "--file", self.world.file("i.json", intake_data()))["say"]
        self.assertIn("This stops here: it is a feature", say)


class Manifests(unittest.TestCase):
    def test_ok_cannot_be_called_by_the_model(self):
        text = (ROOT / "harness" / "claude" / "skills" / "ok" / "SKILL.md").read_text()
        self.assertRegex(text.split("---")[1], r"(?m)^disable-model-invocation: true$")

    def test_every_deciding_hook_blocks_on_failure_and_quotes_its_path(self):
        hooks = json.loads((ROOT / "harness" / "claude" / "hooks.json").read_text())["hooks"]
        for event in ("UserPromptExpansion", "PreToolUse"):
            for group in hooks[event]:
                for hook in group["hooks"]:
                    self.assertEqual(hook["onFailure"], "block")
                    self.assertGreater(hook["timeout"], 0)
        for groups in hooks.values():
            for hook in groups[0]["hooks"]:
                self.assertTrue(re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}[^"]*"', hook["command"]))
        self.assertNotIn("Stop", hooks)

    def test_the_ok_hook_fires_for_this_plugin_command_only(self):
        hooks = json.loads((ROOT / "harness" / "claude" / "hooks.json").read_text())["hooks"]
        for group in hooks["UserPromptExpansion"]:
            matcher = group["matcher"]
            self.assertTrue(re.search(matcher, "sdlc:ok"))
            for other in ("sdlc:sdlc", "ok", "other:ok", "sdlc:okay", "compact", ""):
                self.assertIsNone(re.search(matcher, other), other)

    def test_the_sdlc_skill_passes_the_request_on_stdin(self):
        text = (ROOT / "harness" / "claude" / "skills" / "sdlc" / "SKILL.md").read_text()
        self.assertIn("sdlc-gate start - <<'SDLC_REQUEST'", text)

    def test_the_manifests_name_the_plugin_and_the_builder_model(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual((plugin["name"], plugin["version"]), ("sdlc", "0.1.0-preview.1"))
        self.assertEqual((market["name"], market["plugins"][0]["source"]), ("sdlc-gate", "./"))
        builder = (ROOT / "harness" / "claude" / "agents" / "builder.md").read_text()
        self.assertIn("model: claude-sonnet-5-6", builder)


if __name__ == "__main__":
    unittest.main()
