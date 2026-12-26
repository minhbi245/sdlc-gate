import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import cli, config, junit

GUIDE = ROOT / "docs" / "guide.md"
SAMPLE = ROOT / "examples" / "first-run"
PLUGIN = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
FENCE = re.compile(r"^```(\w*)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
SCRIPT_COMMAND = re.compile(r"(?<![\w@./~-])sdlc-gate +([a-z]+)(?: +([a-z]+))?")
SLASH_COMMAND = re.compile(r"(?<![\w./~-])/(sdlc:[a-z-]+|sdlc(?![\w:-])|ok(?![\w-]))")
needs_node = unittest.skipUnless(shutil.which("node"), "node is not installed")


def code_lines(text):
    blocks = [line for _, block in FENCE.findall(text) for line in block.splitlines()]
    return blocks + re.findall(r"`([^`\n]+)`", FENCE.sub("", text))


def sample_config():
    return config.parse((SAMPLE / ".sdlc" / "config.json").read_bytes())


class Guide(unittest.TestCase):
    def setUp(self):
        self.text = GUIDE.read_text(encoding="utf-8")

    def test_the_config_example_is_accepted(self):
        examples = [block for language, block in FENCE.findall(self.text) if language == "json"]
        self.assertEqual(len(examples), 1)
        config.parse(examples[0].encode("utf-8"))

    def test_every_script_command_named_exists(self):
        known = {form.split()[0]: form.split()[1:] for form in cli.USAGE.split(" | ")}
        named = [found for line in code_lines(self.text) for found in SCRIPT_COMMAND.findall(line)]
        self.assertTrue(named)
        for command, argument in named:
            self.assertIn(command, known)
            if command == "back":
                self.assertIn(argument, known["back"][0].strip("<>").split("|"))

    def test_every_slash_command_named_exists(self):
        named = {name for line in code_lines(self.text) for name in SLASH_COMMAND.findall(line)}
        self.assertTrue({"sdlc", "ok", "sdlc:status", "sdlc:doctor"} <= named, named)
        for name in named:
            skill = ROOT / PLUGIN["skills"] / name.split(":")[-1] / "SKILL.md"
            self.assertTrue(skill.is_file(), name)

    def test_the_version_is_the_one_of_the_plugin(self):
        named = re.findall(r"(?<![\d.])\d+\.\d+\.\d+-[a-z]+\.\d+", self.text)
        self.assertEqual(set(named), {PLUGIN["version"]})

    def test_the_two_limits_stand_near_the_top(self):
        self.assertIn("\n## 1.", self.text)
        top = self.text.split("\n## 1.")[0].lower()
        self.assertIn("does not check apps yet", top)
        self.assertIn("features stop after the proposal", top)


class Sample(unittest.TestCase):
    def test_the_config_is_accepted(self):
        sample_config()

    @needs_node
    def test_its_own_tests_pass(self):
        cfg = sample_config()
        with tempfile.TemporaryDirectory() as base:
            copy, out = Path(base) / "sample", Path(base) / "out"
            shutil.copytree(str(SAMPLE), str(copy))
            out.mkdir()
            done = subprocess.run(
                ["/bin/sh", "-c", cfg["test"]],
                cwd=str(copy),
                env=dict(os.environ, SDLC_OUT=str(out)),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            cases = junit.parse((out / cfg["junit"]).read_bytes())
        self.assertEqual({case.status for case in cases}, {"passed"})

    @needs_node
    def test_its_bug_is_there(self):
        done = subprocess.run(
            [*sample_config()["program"], "--name", "Ann Lee"],
            cwd=str(SAMPLE),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(done.stdout.decode(), "Name: Ann\n", done.stderr)


if __name__ == "__main__":
    unittest.main()
