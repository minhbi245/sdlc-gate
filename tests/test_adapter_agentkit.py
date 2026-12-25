import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, WorldTest
from tests.test_e2e import CASES

from core.adapters import agentkit


class AgentKitAdapter(WorldTest):
    def skill(self, step):
        return self.world.home / ".claude" / "skills" / agentkit.STEPS[step] / "SKILL.md"

    def test_a_missing_required_skill_stops_at_start_and_is_named(self):
        self.skill("test").unlink()
        self.assertIn("ak-test", self.refused("start", SENTENCE)["reason"])

    def test_skills_are_found_in_plugin_folders_too(self):
        self.skill("fix").unlink()
        folder = self.world.home / ".claude" / "plugins" / "cache" / "market" / "kit" / "1.0" / "skills" / "ak-fix"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: ak-fix\nversion: 9.9.9\n---\n")
        self.passes("start", SENTENCE)

    def test_a_turned_off_adapter_stops_at_start(self):
        path = self.world.home / ".config" / "sdlc-gate" / "adapters.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"disabled": ["codex"]}')
        self.assertIn("turned off", self.refused("start", SENTENCE)["reason"])

    def test_red_and_build_tell_the_builder_which_skill_to_follow(self):
        self.approve()
        red = self.passes_expected()["do"]
        self.assertIn("load the skill %s " % agentkit.STEPS["test"], red)
        self.assertIn("the order above wins", red)
        build = agentkit.work().instruction("build")
        self.assertIn("load the skill %s " % agentkit.STEPS["fix"], build)

    def passes_expected(self):
        self.world.plan_codex([{"mode": "ok", "answer": CASES}])
        return self.passes("expected")

    def test_the_builder_can_load_a_skill(self):
        builder = (ROOT / "harness" / "claude" / "agents" / "builder.md").read_text()
        self.assertRegex(builder.split("---")[1], r"(?m)^tools: .*\bSkill\b")

    def test_doctor_saves_the_choice_only_when_asked(self):
        path = self.world.home / ".config" / "sdlc-gate" / "adapters.json"
        self.passes("doctor")
        self.assertFalse(path.exists())
        self.passes("doctor", "--accept")
        self.assertIn('"work": "agentkit"', path.read_text())


if __name__ == "__main__":
    unittest.main()
