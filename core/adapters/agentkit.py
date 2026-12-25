import os
import re
from pathlib import Path

from core.adapters.base import Adapter

STEPS = {
    "plan": "ak-plan",
    "build": "ak-cook",
    "fix": "ak-fix",
    "test": "ak-test",
    "review": "ak-code-review",
    "scenario": "ak-scenario",
    "security": "ak-security",
}
REQUIRED = ("fix", "test")
FOR_STEP = {"red": "test", "build": "fix"}
LABEL = "AgentKit skills"


def work():
    return AgentKit()


def _home():
    return Path(os.path.expanduser("~"))


def _version(skill_file):
    try:
        text = skill_file.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return None
    parts = text.split("---")
    if len(parts) < 3:
        return "unknown"
    found = re.search(r"^\s*version:\s*[\"']?([\w.\-]+)", parts[1], re.MULTILINE)
    return found.group(1) if found else "unknown"


class AgentKit(Adapter):
    name = "agentkit"

    def _folders(self, root):
        home = _home()
        folders = [Path(root) / ".claude" / "skills", Path(root) / ".agents" / "skills"]
        folders += [home / ".claude" / "skills", home / ".agents" / "skills"]
        plugins = home / ".claude" / "plugins"
        for pattern in ("*/skills", "*/*/skills", "cache/*/*/*/skills", "marketplaces/*/skills"):
            folders += sorted(plugins.glob(pattern))
        return folders

    def detect(self, root):
        found = {}
        for folder in self._folders(root):
            for skill in STEPS.values():
                if skill in found:
                    continue
                version = _version(folder / skill / "SKILL.md")
                if version:
                    found[skill] = version
        return found

    def check(self, root):
        found = self.detect(root)
        return [STEPS[step] for step in REQUIRED if STEPS[step] not in found]

    def missing_message(self, missing):
        return "A required AgentKit skill is missing: %s. Install AgentKit, then run this again." % ", ".join(missing)

    def instruction(self, step):
        return (
            "Tell the builder to load the skill %s with the Skill tool and follow it; where the two differ, "
            "the order above wins." % STEPS[FOR_STEP[step]]
        )

    def describe(self):
        return "AgentKit maps each work step to an installed skill: " + ", ".join(
            "%s=%s" % (step, skill) for step, skill in STEPS.items()
        )
