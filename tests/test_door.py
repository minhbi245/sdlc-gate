import ast
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import NODE_FIXED, NODE_NEW_TEST, NODE_OLD_TEST, NODE_PROGRAM, ROOT, load_tests
from tests.test_e2e import CASES, CLEAN, Flow

from core import config, review
from core.adapters import codex
from core.gitio import Repo, clean_env

MARK = "COVERED-CONTENT"
DOOR = ROOT / "core" / "adapters" / "codex.py"
PUBLIC = {"Codex", "CodexFailed", "Diff", "Notes", "compose", "marker_stays_closed"}


class Ticket:
    def __init__(self, files, never_read=("private",), ignored=()):
        self.base = Path(tempfile.mkdtemp(prefix="sdlc-door-")).resolve()
        self.env = dict(
            clean_env(), GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid", GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL="/dev/null",
        )
        self.git("init", "--quiet", "-b", "main")
        data = json.loads((ROOT / "examples" / "config.node.json").read_text())
        data.update(never_read=list(never_read))
        (self.base / ".git" / "info" / "exclude").write_text("".join(path + "\n" for path in ignored))
        self.first = self.commit(dict(files, **{".sdlc/config.json": json.dumps(data)}))

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=str(self.base), env=self.env, capture_output=True)
        if done.returncode != 0:
            raise AssertionError("git %s: %s" % (args, done.stderr.decode()))
        return done.stdout.decode().strip()

    def write(self, path, text):
        target = self.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text if isinstance(text, bytes) else text.encode())

    def commit(self, changes):
        for path, text in changes.items():
            if text is None:
                (self.base / path).unlink()
            else:
                self.write(path, text)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def pack(self, earlier=()):
        repo = Repo(self.base)
        state = {
            "base": self.first, "head": self.git("rev-parse", "HEAD"), "text": "x",
            "config_digest": config.load(repo, self.first)[1], "proposal": {"data": {"criteria": []}},
            "built": {"map": {}}, "red": {"tests": []},
        }
        return review.pack(repo, state, list(earlier), 2 if earlier else 1)[0]

    def close(self):
        shutil.rmtree(str(self.base), ignore_errors=True)


class Pack(unittest.TestCase):
    def ticket(self, files, **options):
        ticket = Ticket(files, **options)
        self.addCleanup(ticket.close)
        return ticket

    def assert_nothing_of(self, text, *names):
        self.assertNotIn(MARK, text)
        for name in names:
            self.assertNotIn(name, text)
        self.assertIn("OPEN-CHANGE", text)

    def test_a_covered_file_that_changed_was_added_or_was_deleted_stays_out_with_its_name(self):
        ticket = self.ticket({"private/changed.txt": MARK + " 1\n", "private/deleted.txt": MARK + " 2\n"})
        ticket.commit({"private/changed.txt": MARK + " 3\n", "private/added.txt": MARK + " 4\n",
                       "private/deleted.txt": None, "open.txt": "OPEN-CHANGE\n"})
        self.assert_nothing_of(ticket.pack(), "private/", "changed.txt", "added.txt", "deleted.txt")

    def test_a_covered_binary_data_file_gives_neither_content_nor_name(self):
        ticket = self.ticket({})
        ticket.commit({"private/logo.png": b"\x00" + MARK.encode(), "open.txt": "OPEN-CHANGE\n"})
        self.assert_nothing_of(ticket.pack(), "logo.png")

    def test_a_file_renamed_out_of_a_covered_folder_stays_out(self):
        ticket = self.ticket({"private/a.txt": MARK + "\n"})
        ticket.commit({"private/a.txt": None, "moved.txt": MARK + "\n", "open.txt": "OPEN-CHANGE\n"})
        self.assert_nothing_of(ticket.pack(), "private/a.txt", "moved.txt")

    def test_a_plain_copy_stays_out_whether_the_covered_file_is_tracked_or_ignored(self):
        ticket = self.ticket({"private/a.txt": MARK + " tracked\n"}, ignored=("keys/",))
        ticket.write("keys/server.pem", MARK + " ignored\n")
        ticket.commit({"notes.txt": MARK + " tracked\n", "other.txt": MARK + " ignored\n", "open.txt": "OPEN-CHANGE\n"})
        self.assert_nothing_of(ticket.pack(), "notes.txt", "other.txt")

    def test_a_copy_of_what_a_covered_file_held_in_any_commit_of_the_ticket_stays_out(self):
        ticket = self.ticket({"private/a.txt": "old\n"})
        ticket.commit({"private/a.txt": MARK + "\n"})
        ticket.commit({"private/a.txt": "old\n", "notes.txt": MARK + "\n", "open.txt": "OPEN-CHANGE\n"})
        self.assert_nothing_of(ticket.pack(), "notes.txt")

    def test_review_rules_that_are_never_read_are_named_as_left_out_and_not_sent(self):
        for line in ("REVIEW.md", "*.md", "./REVIEW.md", "review.md"):
            with self.subTest(line):
                ticket = self.ticket({"REVIEW.md": MARK + "\n"}, never_read=(line,))
                ticket.commit({"open.txt": "OPEN-CHANGE\n"})
                text = ticket.pack()
                self.assert_nothing_of(text)
                self.assertIn("REVIEW.md is never read here, so it was left out.", text)

    def test_review_rules_that_are_open_are_sent(self):
        ticket = self.ticket({"REVIEW.md": "THE-RULES\n"})
        ticket.commit({"open.txt": "OPEN-CHANGE\n"})
        self.assertIn("THE-RULES", ticket.pack())

    def test_an_earlier_finding_that_names_a_covered_file_brings_no_content(self):
        ticket = self.ticket({"private/a.txt": MARK + "\n"})
        ticket.commit({"open.txt": "OPEN-CHANGE\n"})
        finding = {"id": "R1-F1", "severity": "critical", "place": "private/a.txt:1", "summary": "see private/a.txt"}
        text = ticket.pack(earlier=[finding])
        self.assertIn("private/a.txt:1", text)
        self.assertNotIn(MARK, text)


class Door(unittest.TestCase):
    def test_codex_takes_no_plain_string_and_only_compose_makes_a_text(self):
        with self.assertRaises(TypeError):
            codex.Codex().run("a plain string", {}, "model", "high", 1)
        with self.assertRaises(TypeError):
            codex.Text(object(), "x", [], [])

    def test_no_other_code_starts_codex_or_builds_the_text(self):
        sources = sorted(path for folder in ("core", "harness") for path in (ROOT / folder).rglob("*.py"))
        self.assertIn(DOOR, sources)
        for path in sources:
            if path == DOOR:
                continue
            nodes = list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
            imports = any(
                isinstance(node, ast.ImportFrom) and node.module == "core.adapters"
                and "codex" in [alias.name for alias in node.names]
                for node in nodes
            )
            for node in nodes:
                where = "%s:%d" % (path.relative_to(ROOT), getattr(node, "lineno", 0))
                if imports and isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "codex":
                    self.assertIn(node.attr, PUBLIC, where)
                if isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, "core.adapters.codex", where)
                if isinstance(node, (ast.List, ast.Tuple)) and node.elts and getattr(node.elts[0], "value", None) == "codex":
                    self.assertIsInstance(node, ast.Tuple, where)
                    self.assertEqual([e.value for e in node.elts], ["codex", "openai"], where)
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "which":
                    self.assertNotIn("codex", [getattr(a, "value", None) for a in node.args], where)

    def test_inside_the_door_a_text_and_a_launch_have_one_maker_each(self):
        users = {}
        for function in ast.walk(ast.parse(DOOR.read_text(encoding="utf-8"))):
            if isinstance(function, ast.FunctionDef):
                for node in ast.walk(function):
                    if isinstance(node, ast.Call):
                        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                        users.setdefault(name, set()).add(function.name)
        self.assertEqual(users["Text"], {"compose"})
        self.assertEqual(users["_boxed"], {"run", "marker_stays_closed"})
        self.assertEqual(users["Popen"], {"_launch"})


WITH_SECRETS = {
    "report.js": NODE_PROGRAM, "test/old.test.js": NODE_OLD_TEST, "private/a.txt": MARK + " in a\n",
    "data.txt": MARK + " in data\n", ".gitignore": ".env\n",
}


def close_private(data):
    data.update(never_read=["private", ".env*"])


class Whole(Flow):
    world_options = {"files": WITH_SECRETS, "edit_config": close_private}
    stage = "tested"

    def setUp(self):
        super().setUp()
        self.world.write(".env", MARK + " in env\n")

    def gates_stop(self, *words):
        self.write_fix()
        self.built()
        reason = self.refused("gates")["reason"]
        for word in words:
            self.assertIn(word, reason)
        self.assertEqual(self.world.state()["phase"], "stopped")
        calls = self.world.codex_calls()
        self.assertEqual(len(calls), 1)
        self.assertNotIn(MARK, json.dumps(calls))

    def moved(self, old, new):
        (self.world.work / new).parent.mkdir(exist_ok=True)
        self.world.git(self.world.work, "mv", old, new)
        self.world.git(self.world.work, "commit", "--quiet", "-m", "move")

    def test_a_rename_out_of_a_covered_folder_stops_before_codex(self):
        self.moved("private/a.txt", "notes.txt")
        self.gates_stop("never-read file", "private/a.txt")

    def test_a_rename_into_a_covered_folder_stops_before_codex(self):
        self.moved("data.txt", "private/data.txt")
        self.gates_stop("never-read file", "private/data.txt")

    def test_a_copy_of_a_covered_file_stops_with_both_names(self):
        shutil.copy(str(self.world.work / "private" / "a.txt"), str(self.world.work / "notes.txt"))
        self.world.commit("copy", "notes.txt")
        self.gates_stop("notes.txt", "private/a.txt")

    def test_a_copy_of_an_ignored_covered_file_stops_with_both_names(self):
        shutil.copy(str(self.world.work / ".env"), str(self.world.work / "notes.txt"))
        self.world.commit("copy", "notes.txt")
        self.gates_stop("notes.txt", ".env")

    def test_a_covered_file_changed_and_put_back_stops_before_codex(self):
        for text in ("changed\n", MARK + " in a\n"):
            self.world.write("private/a.txt", text)
            self.world.commit("change", "private/a.txt")
        self.gates_stop("never-read file", "private/a.txt")


PRINTS = "console.log(['PRINTED', 'BY'].join('-') + ' %s');\n"


class Output(Flow):
    stage = "approved"
    fixed = NODE_FIXED + PRINTS % "THE PROGRAM"
    new_test = NODE_NEW_TEST + PRINTS % "THE TEST"

    def test_what_tests_and_the_program_print_is_in_no_text_for_codex(self):
        self.world.plan_codex([self.reply(CASES), self.reply(CLEAN)])
        self.world.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.passes("expected")
        self.write_test()
        self.red()
        self.write_fix()
        self.built()
        self.passes("gates")
        self.passes("review")
        self.passes("verify")
        calls = self.world.codex_calls()
        self.assertEqual(len(calls), 2)
        self.assertNotIn("PRINTED-BY", json.dumps(calls))


def close_the_config(data):
    data.update(never_read=["*.json", ".sdlc"])


class Config(Flow):
    world_options = {"edit_config": close_the_config}
    stage = "approved"

    def test_a_covered_config_is_still_read_and_only_usage_and_examples_are_sent(self):
        self.world.plan_codex([self.reply(CASES)])
        self.world.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.passes("expected")
        sent = self.world.codex_calls()[0]["prompt"]
        data = json.loads((self.world.work / ".sdlc" / "config.json").read_text())
        self.assertIn(data["verify"]["usage"], sent)
        for hidden in ("--test-reporter", "never_read", "risky_paths", "allowed_tools"):
            self.assertNotIn(hidden, sent)


del Flow


if __name__ == "__main__":
    unittest.main()
