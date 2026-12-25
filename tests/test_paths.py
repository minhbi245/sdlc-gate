import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, WorldTest, intake_data, load_tests

from core import config, diffs, fence, guard, review, sandbox
from core.gitio import Repo, clean_env
from core.result import Refused

ANY_DEPTH = (["private", "private/a.txt", "x/private/a.txt"], ["private2/a.txt", "myprivate/a.txt", "x/private2"])
FROM_ROOT = (["db/migrations/a.sql", "db/migrations/x/b.sql"],
             ["x/db/migrations/a.sql", "db/migrations2/a.sql", "mydb/migrations/a.sql"])

TABLE = (
    ("private", ["private/a.txt", "x/private/b.txt", "y/private"], ["private2/a.txt", "myprivate/a.txt", "x/private2"]),
    ("private", ["private"], ["private2", "myprivate"]),
    ("private/", ["private/a.txt", "x/private/b.txt"], ["y/private", "private2/a.txt", "myprivate/a.txt"]),
    ("./private", ["private/a.txt"], ["x/private/a.txt", "private2/a.txt", "myprivate/a.txt"]),
    ("./private", ["private"], ["x/private", "private2"]),
    ("./private/", ["private/a.txt"], ["x/private/a.txt", "private2/a.txt"]),
    ("./private/", [], ["private"]),
    ("migrations", ["db/migrations/a.sql"], ["db/migrations2/a.sql", "db/mymigrations/a.sql"]),
    ("db/migrations",) + FROM_ROOT,
    ("db/migrations/",) + FROM_ROOT,
    ("./db/migrations",) + FROM_ROOT,
    ("db/migrations", ["db/migrations"], ["db/migrations2"]),
    ("db/migrations/", [], ["db/migrations"]),
    ("private/**", ["private/a.txt", "private/x/b.txt"], ["x/private/a.txt", "private2/a.txt", "myprivate/a.txt"]),
    ("private/**", [], ["private"]),
    ("private/*", ["private/a.txt", "private/x/b.txt"], ["x/private/a.txt", "private2/a.txt"]),
    ("**/private", ["private/a.txt", "x/private/b.txt"], ["private2/a.txt", "myprivate/a.txt"]),
    ("**/private", ["private"], ["private2"]),
    ("pri*te", ["private/a.txt", "x/prite/b.txt"], ["pri/te", "private2/a.txt", "myprivate/a.txt"]),
    ("src/*/keys", ["src/a/keys/k.txt", "src/b/keys"], ["src/keys/k.txt", "src/a/b/keys/k.txt", "src/a/keys2/k.txt"]),
    ("src/**/keys", ["src/keys/k.txt", "src/a/b/keys/k.txt"], ["src/a/keys2/k.txt", "x/src/a/keys/k.txt"]),
    ("my notes", ["my notes/a.txt", "x/my notes"], ["my notes2/a.txt", "mynotes/a.txt"]),
    ("my notes/a b.txt", ["my notes/a b.txt"], ["my notes/ab.txt", "x/my notes/a b.txt", "my notes/a b.txt2"]),
    ("*.pem", ["a.pem", "x/b.pem", "c.pem/inner.txt"], ["a.pem2", "apem", "x.pemx/inner.txt"]),
    (".env*", [".env.local", "x/.env.d/a.txt"], ["env/a.txt", "x.env"]),
    ("private", ["PRIVATE/a.txt", "x/Private"], ["PRIVATE2/a.txt"]),
    ("Private/Keys", ["private/keys/k.txt"], ["private/keys2/k.txt"]),
    ("*.PEM", ["a.pem", "B.Pem"], ["a.pem2"]),
    (unicodedata.normalize("NFC", "caf\u00e9"), [unicodedata.normalize("NFD", "caf\u00e9/a.txt")], ["cafe/a.txt"]),
    (unicodedata.normalize("NFD", "caf\u00e9"), [unicodedata.normalize("NFC", "caf\u00e9/a.txt")], ["cafe/a.txt"]),
)

REFUSED_LINES = (
    "", ".", "..", "a/../b", "a/./b", "../a", "~", "~/a", "a\\b", " a", "a ", "{a,b}", "a[0]", "a]", "a}", "!a",
    "a\tb", "a\u200bb", "a\x00", "/private", "/private/", "/", "a?b", "a//b", "# keys", "**", "a**b", "private/**/",
    "./", "**/", "./.", "**/**",
)

BUILT_IN_AND_EXAMPLE_FORMS = (".env*", "secrets/**", "**/secrets/**", "src/auth/**", "db/migrations/**", "./a/**")


def base_config():
    return json.loads((ROOT / "examples" / "config.node.json").read_text())


def parsed(**lists):
    data = base_config()
    data.update({"never_read": [], "risky_paths": [], "frozen_paths": []})
    data.update(lists)
    return config.parse(json.dumps(data).encode())


class Meaning(unittest.TestCase):
    def test_each_written_form_covers_what_the_table_says_and_no_near_miss(self):
        for line, inside, outside in TABLE:
            parsed(never_read=[line], risky_paths=[line], frozen_paths=[line])
            for path in inside:
                self.assertTrue(guard.covers(path, [line]), (line, path))
            for path in outside:
                self.assertFalse(guard.covers(path, [line]), (line, path))

    def test_every_other_form_is_refused_with_the_line_and_what_to_write(self):
        for field in ("never_read", "risky_paths", "frozen_paths"):
            for line in REFUSED_LINES:
                with self.assertRaises(Refused, msg=(field, line)) as caught:
                    parsed(**{field: ["fine", line]})
                reason = caught.exception.reason
                self.assertIn(field, reason)
                self.assertIn(json.dumps(line), reason)

    def test_a_leading_slash_is_told_both_ways_to_write_it(self):
        with self.assertRaises(Refused) as caught:
            parsed(never_read=["/private"])
        self.assertIn("./private for the root of the repo", caught.exception.reason)
        self.assertIn("private for any depth", caught.exception.reason)

    def test_the_forms_already_in_use_stay_accepted(self):
        parsed(never_read=list(BUILT_IN_AND_EXAMPLE_FORMS))
        for line in guard.NEVER_READ + guard.FROZEN:
            guard.meaning(line)

    def test_the_lists_that_allow_something_keep_their_meaning(self):
        data = base_config()
        data["test_paths"] = ["tests"]
        data["verify"]["skip_paths"] = ["docs", "/x"]
        data["verify"]["data"] = ["fixtures"]
        cfg = config.parse(json.dumps(data).encode())
        self.assertFalse(guard.matches("tests/a.py", cfg["test_paths"]))
        self.assertFalse(guard.matches("docs/a.md", cfg["skip_paths"]))
        self.assertEqual(diffs.forbidden("fixtures/a.json", cfg), None)
        self.assertEqual(diffs.forbidden("x/fixtures", cfg), "a frozen file")


class Row:
    def __init__(self, inside, outside, line):
        self.line, self.inside, self.outside = line, inside, outside
        self.base = Path(tempfile.mkdtemp(prefix="sdlc-row-")).resolve()
        self.env = dict(
            clean_env(), GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid", GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL="/dev/null",
        )
        self.git("init", "--quiet", "-b", "main")
        data = base_config()
        data.update(never_read=[line], risky_paths=[line], frozen_paths=[line])
        self.write(".sdlc/config.json", json.dumps(data))
        for path in inside + outside:
            self.write(path, "before MARK<%s>\n" % path)
        self.first = self.commit("base")
        self.changed_inside = self.change(inside, "inside") if inside else None
        self.git("reset", "--quiet", "--hard", self.first)
        self.changed_outside = self.change(outside, "outside")
        self.git("reset", "--quiet", "--hard", self.first)
        folder = self.base / ".git" / "sdlc" / "t"
        folder.mkdir(parents=True)
        state = {"branch": "main", "checkout": str(self.base), "phase": "build", "base": self.first}
        (folder / "state.json").write_text(json.dumps(state))
        self.repo = Repo(self.base)

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=str(self.base), env=self.env, capture_output=True)
        if done.returncode != 0:
            raise AssertionError("git %s: %s" % (args, done.stderr.decode()))
        return done.stdout.decode().strip()

    def write(self, path, text):
        target = self.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, message):
        self.git("add", "--all", "--force", ".")
        self.git("commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD")

    def change(self, paths, word):
        for path in paths:
            self.write(path, "after %s MARK<%s>\n" % (word, path))
        return self.commit(word)

    def close(self):
        shutil.rmtree(str(self.base), ignore_errors=True)


class Effects(unittest.TestCase):
    def rows(self):
        for line, inside, outside in TABLE:
            row = Row(inside, outside, line)
            self.addCleanup(row.close)
            yield row

    def test_a_changed_file_stops_the_ticket_in_each_of_the_three_lists(self):
        for row in self.rows():
            for field, why in (("never_read", "a never-read file"), ("risky_paths", "a risky path"),
                               ("frozen_paths", "a frozen file")):
                cfg = parsed(**{field: [row.line]})
                diffs.check_commits(row.repo, cfg, row.first, row.changed_outside)
                for path in row.inside:
                    wanted = "a never-read file" if guard.never_read(path) else why
                    self.assertEqual(diffs.forbidden(path, cfg), wanted, (row.line, path))
                if row.changed_inside:
                    with self.assertRaises(diffs.NeedsPerson, msg=(row.line, field)) as caught:
                        diffs.check_commits(row.repo, cfg, row.first, row.changed_inside)
                    built_in = any(guard.never_read(path) for path in row.inside)
                    self.assertIn("a never-read file" if built_in else why, str(caught.exception))

    def test_a_covered_file_stays_out_of_the_review_text(self):
        for row in self.rows():
            if not row.changed_inside:
                continue
            row.git("reset", "--quiet", "--hard", row.changed_inside)
            row.change(row.outside, "outside")
            data = base_config()
            data["never_read"] = [row.line]
            digest = config.load(row.repo, row.first)[1]
            state = {
                "base": row.first, "head": row.git("rev-parse", "HEAD"), "config_digest": digest, "text": "x",
                "proposal": {"data": {"criteria": []}}, "built": {"map": {}}, "red": {"tests": []},
            }
            text = review.pack(row.repo, state, [], 1)[0]
            for path in row.inside:
                self.assertNotIn("MARK<%s>" % path, text, (row.line, path))
            for path in row.outside:
                self.assertIn("MARK<%s>" % path, text, (row.line, path))

    @unittest.skipUnless(sys.platform == "darwin", "the sandbox exists only on macOS")
    def test_code_under_test_cannot_read_a_covered_file(self):
        for row in self.rows():
            cfg = parsed(never_read=[row.line])
            with sandbox.Box(row.repo, cfg) as box:
                tree = box.tree(row.first, row.first)
                script = 'for f; do cat "./$f"; done 2>/dev/null; true'
                done = box.run(["/bin/sh", "-c", script, "sh", *row.inside, *row.outside], tree, 1)
            read = done.out.decode("utf-8", "replace")
            for path in row.inside:
                self.assertNotIn("MARK<%s>" % path, read, (row.line, path))
            for path in row.outside:
                self.assertIn("MARK<%s>" % path, read, (row.line, path))

    def test_the_hook_refuses_to_read_a_covered_file_and_only_that(self):
        for row in self.rows():
            def refused(tool, **given):
                return fence.refuse(row.repo, tool, given, str(row.base))

            for path in row.inside + row.outside:
                wanted = path in row.inside
                for tool, given in (
                    ("Read", {"file_path": str(row.base / path)}),
                    ("Read", {"file_path": path}),
                    ("Bash", {"command": "cat " + shlex.quote(path)}),
                    ("Bash", {"command": "head -n1 ./" + shlex.quote(path)}),
                ):
                    self.assertEqual(refused(tool, **given) is not None, wanted, (row.line, path, tool, given))
            if row.inside:
                self.assertIsNotNone(refused("Bash", command="grep -rn MARK ."), row.line)
                self.assertIsNotNone(refused("Grep", pattern="MARK"), row.line)


class Commands(WorldTest):
    def config_with(self, **lists):
        path = self.world.work / ".sdlc" / "config.json"
        data = json.loads(path.read_text())
        data.update(lists)
        path.write_text(json.dumps(data))
        self.world.commit("config")
        self.world.git(self.world.work, "push", "-q", "origin", "main")

    def denied(self, tool, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def test_a_wrong_line_refuses_start_and_shows_in_doctor(self):
        self.config_with(never_read=["/private"])
        self.assertIn('"/private"', self.refused("start", SENTENCE)["reason"])
        said = self.passes("doctor")["say"]
        self.assertIn('config on the base: missing', said)
        self.assertIn('"/private"', said)

    def test_a_ticket_whose_pinned_config_has_a_wrong_line_refuses_and_is_never_dropped(self):
        self.passes("start", SENTENCE)
        self.config_with(never_read=["secret[s]"])
        state_path = self.world.ticket_dir() / "state.json"
        state = json.loads(state_path.read_text())
        raw = (self.world.work / ".sdlc" / "config.json").read_bytes()
        state.update(base=self.world.git(self.world.work, "rev-parse", "HEAD"), config_digest=config.digest(raw))
        state.update(head=state["base"])
        state_path.write_text(json.dumps(state))
        for tool, given in (("Read", {"file_path": "report.js"}), ("Grep", {"pattern": "x"}),
                            ("Bash", {"command": "cat report.js"}), ("Bash", {"command": "sdlc-gate status; cat x"})):
            self.assertIn('"secret[s]"', self.denied(tool, **given) or "", (tool, given))
        self.assertIsNone(self.denied("Bash", command="sdlc-gate back intake"))
        handed = self.world.file("i.json", intake_data())
        self.assertIn('"secret[s]"', self.refused("intake", "--file", handed)["reason"])

    def test_doctor_counts_the_files_each_line_covers(self):
        self.world.write("private/a.txt", "x\n")
        self.world.write("x/private/b.txt", "x\n")
        self.config_with(never_read=["private", "nothing/here"], risky_paths=["./private"], frozen_paths=["*.md"])
        body = self.passes("doctor")
        lines = {line["check"]: (line["state"], line["note"]) for line in body["checks"]}
        self.assertEqual(lines['never_read "private"'], ("ok", "covers 2 files"))
        self.assertEqual(lines['never_read "nothing/here"'], ("unknown", "covers no file now"))
        self.assertEqual(lines['risky_paths "./private"'], ("ok", "covers 1 file"))
        self.assertEqual(lines['frozen_paths "*.md"'], ("ok", "covers 1 file"))
        self.assertIn('never_read "nothing/here": unknown - covers no file now', body["say"])


if __name__ == "__main__":
    unittest.main()
