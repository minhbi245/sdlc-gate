import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import WorldTest, load_tests

SENTENCE_SHOWN = (
    "If you remove the line for secrets/** from never_read, or keep real secrets in a secrets folder below another "
    "folder, those files are open to Claude and to Codex."
)
BUILT_IN = [
    "Read(.env*)", "Read(*.pem)", "Read(*.key)", "Read(*.p12)", "Read(*.pfx)", "Read(*.keystore)", "Read(*.jks)",
    "Read(*.kdbx)", "Read(id_rsa*)", "Read(id_ed25519*)", "Read(id_ecdsa*)", "Read(.npmrc)", "Read(.pypirc)",
    "Read(.netrc)", "Read(credentials.json)", "Read(.aws)", "Read(.ssh)",
]
NEVER_READ = [
    ".env*", "private", "private/", "./private", "db/migrations", "private/**", "config/*.json", "secrets/**",
]
FROM_CONFIG = [
    "Read(private)", "Read(private/)", "Read(/private)", "Read(/db/migrations)", "Read(/private/**)",
    "Read(/config/*.json)", "Read(/secrets/**)",
]
ASK = ["Bash(git push *)", "Bash(gh pr create *)"]


def close(data):
    data.update(never_read=NEVER_READ)


class Rules(WorldTest):
    world_options = {"edit_config": close}

    def setUp(self):
        super().setUp()
        self.settings = self.world.work / ".claude" / "settings.json"

    def put(self, value):
        self.settings.parent.mkdir(exist_ok=True)
        self.settings.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())

    def doctor(self, *args):
        body = self.passes("doctor", *args)
        rows = [row for row in body["checks"] if row["check"] == "Claude Code rules"]
        self.assertEqual(len(rows), 1)
        return rows[0]["state"], body["say"]

    def written(self):
        return json.loads(self.settings.read_text())["permissions"]

    def test_doctor_shows_each_missing_line_and_the_sentence_and_writes_nothing(self):
        state, say = self.doctor()
        self.assertEqual(state, "missing")
        lines = say.splitlines()
        for rule in BUILT_IN + FROM_CONFIG:
            self.assertEqual(lines.count("permissions.deny: " + json.dumps(rule)), 1, rule)
        for rule in ASK:
            self.assertEqual(lines.count("permissions.ask: " + json.dumps(rule)), 1, rule)
        self.assertIn(SENTENCE_SHOWN, lines)
        self.assertFalse(self.settings.parent.exists())

    def test_rules_creates_the_file_says_what_it_wrote_and_the_check_is_then_ok(self):
        state, say = self.doctor("--rules")
        self.assertEqual(state, "ok")
        self.assertEqual(self.written(), {"deny": BUILT_IN + FROM_CONFIG, "ask": ASK})
        for rule in BUILT_IN + FROM_CONFIG + ASK:
            self.assertIn(json.dumps(rule), say)
        self.assertIn("Commit .claude/settings.json", say)
        self.assertEqual(self.doctor()[0], "ok")

    def test_rules_keeps_every_other_key_and_rule_in_its_order(self):
        self.put({
            "model": "x", "permissions": {"allow": ["Bash(ls)"], "deny": ["Read(z)", "Read(.env*)"],
                                          "defaultMode": "plan"},
            "env": {"B": "1", "A": "é"},
        })
        self.doctor("--rules")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(list(data), ["model", "permissions", "env"])
        self.assertEqual(list(data["env"].items()), [("B", "1"), ("A", "é")])
        self.assertEqual(list(data["permissions"]), ["allow", "deny", "defaultMode", "ask"])
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls)"])
        rest = [rule for rule in BUILT_IN + FROM_CONFIG if rule != "Read(.env*)"]
        self.assertEqual(data["permissions"]["deny"], ["Read(z)", "Read(.env*)"] + rest)
        self.assertEqual(data["permissions"]["ask"], ASK)

    def test_a_second_run_writes_nothing(self):
        self.doctor("--rules")
        compact = json.dumps(json.loads(self.settings.read_text())).encode()
        self.settings.write_bytes(compact)
        before = self.settings.stat().st_mtime_ns
        state, say = self.doctor("--rules")
        self.assertEqual((state, self.settings.read_bytes()), ("ok", compact))
        self.assertEqual(self.settings.stat().st_mtime_ns, before)
        self.assertNotIn("Written to", say)

    def test_a_file_that_cannot_be_merged_is_left_as_it_is_and_named(self):
        for raw, why in (
            (b'{"permissions": {', "is not valid JSON"),
            (b"\xff\xfe", "is not valid JSON"),
            (b'{"a": NaN}', "is not valid JSON"),
            (b"[]", "has another shape"),
            (b'{"permissions": []}', "has another shape"),
            (b'{"permissions": null}', "has another shape"),
            (b'{"permissions": {"deny": "Read(x)"}}', "has another shape"),
            (b'{"permissions": {"ask": {}}}', "has another shape"),
            (b'{"permissions": {"deny": [1]}}', "has another shape"),
        ):
            with self.subTest(raw):
                self.put(raw)
                state, say = self.doctor("--rules")
                self.assertEqual((state, self.settings.read_bytes()), ("missing", raw))
                named = [line for line in say.splitlines() if ".claude/settings.json " + why in line]
                self.assertEqual(len(named), 1, say)
                self.assertNotIn("Written to", say)

    def test_without_a_config_on_the_base_nothing_is_compared_or_written(self):
        self.world.git(self.world.work, "rm", "-q", ".sdlc/config.json")
        self.world.commit("no config", ".")
        self.world.git(self.world.work, "push", "-q", "origin", "main")
        state, _ = self.doctor("--rules")
        self.assertEqual(state, "unknown")
        self.assertFalse(self.settings.parent.exists())


if __name__ == "__main__":
    unittest.main()
