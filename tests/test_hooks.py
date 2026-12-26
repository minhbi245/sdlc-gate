import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, WorldTest, intake_data, load_tests
from tests.test_e2e import Flow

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
CAPTURED_SUBAGENT_STOP = {
    "prompt_id": "d139a93b-d893-4dc2-b940-157ce010743a",
    "permission_mode": "auto",
    "hook_event_name": "SubagentStop",
    "stop_hook_active": False,
    "last_assistant_message": "done",
    "model": "claude-sonnet-5-6",
    "effort": {"level": "medium"},
    "context_window": {"context_window_size": 200000},
    "scratchpad_dir": "/nowhere/scratch",
    "background_tasks": [],
    "session_crons": [],
}


class Fence(WorldTest):
    def denied(self, tool, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def test_with_no_open_ticket_it_allows_and_says_nothing(self):
        self.assertIsNone(self.denied("Bash", command="rm -rf .git/sdlc"))

    def test_the_text_of_a_request_on_stdin_is_not_read_as_commands(self):
        self.passes("start", SENTENCE)
        body = "it's broken: rm -rf .git/sdlc"
        self.assertIsNone(self.denied("Bash", command="sdlc-gate start - <<'SDLC_REQUEST'\n%s\nSDLC_REQUEST" % body))
        self.assertTrue(self.denied("Bash", command="sh <<'END'\nrm -rf .git/sdlc\nEND"))
        self.assertTrue(self.denied("Bash", command="sdlc-gate start - <<'END'\nx\nEND\nrm -rf .git/sdlc"))

    def test_the_state_folder_cannot_be_written_but_can_be_read(self):
        self.passes("start", SENTENCE)
        state = self.world.ticket_dir() / "state.json"
        self.assertTrue(self.denied("Write", file_path=str(state)))
        self.assertTrue(self.denied("Edit", file_path=".git/sdlc/x/state.json"))
        self.assertTrue(self.denied("MultiEdit", file_path=str(state)))
        self.assertTrue(self.denied("NotebookEdit", notebook_path=".git/sdlc/x.ipynb"))
        for command in (
            "echo x > .git/sdlc/a/state.json", "rm -rf .git/sdlc", "cp a '%s'" % state, "cd .git && rm -r sdlc",
            "sh -c 'rm -rf .git/sdlc'", 'echo "$(rm -rf .git/sdlc)"', "cat x > .git/sdlc/a", "echo 'x > .git/sdlc/a",
        ):
            self.assertTrue(self.denied("Bash", command=command), command)
        for command in ("cat '%s'" % state, "head -n1 .git/sdlc/a", "grep x .git/sdlc/a", "ls .git/sdlc"):
            self.assertIsNone(self.denied("Bash", command=command), command)
        self.assertIsNone(self.denied("Read", file_path=str(state)))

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


class CapturedStops(Flow):
    stage = "tested"

    def subagent_stops(self, number, agent_type, written):
        agent = "a%016d" % number
        path = self.world.transcript.with_suffix("") / "subagents" / ("agent-%s.jsonl" % agent)
        if written:
            path.parent.mkdir(parents=True, exist_ok=True)
            answer = {"type": "assistant", "message": {"model": "claude-sonnet-5-6", "content": []}}
            path.write_text(json.dumps(answer) + "\n")
        event = dict(CAPTURED_SUBAGENT_STOP, agent_id=agent, agent_type=agent_type, agent_transcript_path=str(path))
        self.world.hook(event)
        return path

    def built_is_refused(self):
        return self.refused("built", "--file", self.world.file("built.json", self.built_input))["reason"]

    def test_a_background_agent_with_no_type_and_no_transcript_does_not_stop_built(self):
        self.write_fix()
        self.subagent_stops(1, "", written=False)
        self.subagent_stops(2, "sdlc:builder", written=True)
        self.subagent_stops(3, "", written=False)
        self.built()
        self.assertEqual(self.world.state()["built"]["models"], ["claude-sonnet-5-6"])

    def test_a_builder_with_no_transcript_at_the_event_stops_built(self):
        self.write_fix()
        self.subagent_stops(1, "sdlc:builder", written=False)
        self.assertIn("missing", self.built_is_refused())

    def test_a_builder_transcript_deleted_after_the_event_stops_built(self):
        self.write_fix()
        self.subagent_stops(1, "sdlc:builder", written=True).unlink()
        self.assertIn("missing", self.built_is_refused())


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

    def test_the_hook_runs_before_bash_and_the_editing_tools_only(self):
        [group] = json.loads((ROOT / "harness" / "claude" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        for tool in ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"):
            self.assertTrue(re.search(group["matcher"], tool), tool)
        for tool in ("Read", "Grep", "Glob"):
            self.assertIsNone(re.search(group["matcher"], tool), tool)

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
