import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import SENTENCE, WorldTest, load_tests

NAMED_IN_A_COMMAND = (
    "cat .env",
    "grep KEY .env",
    "rg KEY .env",
    "head -n1 deploy/server.pem",
    "cat ./credentials.json",
    "cat deploy/*.pem",
    "cd deploy && cat server.pem",
    "sh -c 'cat .env'",
    "cat .venv/lib/certs/cacert.pem",
    "cp .env notes.txt",
)
STATE_AND_PUBLISHING = (
    "git push",
    "gh pr create",
    "gh pr merge 1",
    "gh api -X POST repos/o/r/issues",
    "echo x > .git/sdlc/x",
    "rm -rf .git/sdlc",
)
NAMED_BY_A_TOOL = (
    ("Read", {"file_path": ".env"}),
    ("Edit", {"file_path": ".env"}),
    ("Write", {"file_path": "deploy/server.pem"}),
    ("Write", {"file_path": ".git/sdlc/x"}),
    ("Glob", {"pattern": "**/*.pem"}),
    ("Glob", {"pattern": "x", "path": ".env"}),
    ("Grep", {"pattern": "KEY", "path": ".env"}),
    ("Grep", {"pattern": "KEY", "path": "deploy/server.pem"}),
    ("Grep", {"pattern": "KEY", "glob": "*.pem"}),
    ("Grep", {"pattern": "KEY", "glob": ".env*"}),
)
SECRETS = (".env", "credentials.json", "deploy/server.pem", ".venv/lib/certs/cacert.pem")


class Searched(WorldTest):
    def setUp(self):
        super().setUp()
        self.passes("start", SENTENCE)

    def denied(self, tool, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def command(self, text):
        return self.denied("Bash", command=text)

    def secrets_in_the_repo(self):
        for name in SECRETS:
            self.world.write(name, "KEY in %s\n" % name)


WHAT_IS_PROTECTED = (
    "Protected: files in never_read, dotenv files and key files are kept out of what the plugin sends to Codex, and "
    "closed to your tests and your program. Not protected: a broad search by Claude can read a secret file inside the "
    "repo, even one in .gitignore."
)


class Told(Searched):
    def test_doctor_says_near_the_top_what_is_protected_and_what_is_not(self):
        lines = self.passes("doctor")["say"].splitlines()
        self.assertEqual(lines[0], WHAT_IS_PROTECTED)


class Named(Searched):
    def test_each_command_that_names_a_protected_thing_is_refused_also_with_errors_thrown_away(self):
        self.secrets_in_the_repo()
        for text in NAMED_IN_A_COMMAND + STATE_AND_PUBLISHING:
            for command in (text, text + " 2>/dev/null"):
                with self.subTest(command):
                    self.assertIsNotNone(self.command(command))

    def test_each_tool_that_names_a_protected_file_is_refused(self):
        self.secrets_in_the_repo()
        for tool, given in NAMED_BY_A_TOOL:
            with self.subTest((tool, given)):
                self.assertIsNotNone(self.denied(tool, **given))

    def test_an_exclude_written_with_an_equals_sign_is_not_taken_for_a_read(self):
        self.assertIsNone(self.command("rg --glob=!server.pem --glob=!credentials.json KEY ."))
        self.assertIsNone(self.command("rg -g!server.pem -g!credentials.json KEY ."))


ORDINARY = (
    ("Grep", {"pattern": "x"}),
    ("Grep", {"pattern": "x", "glob": "*.js"}),
    ("Grep", {"pattern": "x", "glob": "*.{js,ts}"}),
    ("Grep", {"pattern": "x", "glob": "**/*.ts"}),
    ("Grep", {"pattern": "x", "glob": "!node_modules"}),
    ("Grep", {"pattern": "x", "glob": "!**/dist/**"}),
    ("Grep", {"pattern": "x", "glob": "*.js *.md"}),
    ("Grep", {"pattern": "x", "type": "js"}),
    ("Grep", {"pattern": "x", "path": "src"}),
    ("Grep", {"pattern": "config.key/name"}),
    "rg foo",
    "rg -n foo src",
    "rg -g '*.js' foo",
    "rg -g '*.{js,ts}' foo",
    "rg --type js foo",
    "rg -t py -i foo",
    "rg -uu foo",
    "rg --no-ignore --hidden foo",
    "rg -l foo .",
    "rg --files",
    "rg -g '!dist' foo",
    "rg -g '!*' -g '*.md' foo",
    "rg --json foo",
    "rg --no-heading -n foo",
    "rg --brand-new-option foo",
    "rg foo | head -5",
    "cat report.js | rg foo",
    "grep -rn foo .",
    "grep -r foo src",
    "grep -rn --include='*.js' foo .",
    "grep -rn --include='*.{js,ts}' foo .",
    "grep -rn --exclude-dir=node_modules foo .",
    "grep -rniE 'foo|bar' src",
    "grep -c foo report.js",
    "grep -R foo .",
    "grep -rn config.key/name .",
    "grep --color=auto -rn foo . | head",
    "grep -rn 'process.env' src",
    "find . -name '*.js'",
    "find . -type f | xargs grep foo",
    "find src -name '*.json' -exec cat {} +",
    "find . -name node_modules -prune -o -type f -print",
    "cat report.js",
    "cat src/a.js deploy/readme.txt",
    "cat *.md",
    "cat package.json | jq '.env.NODE_ENV // 1'",
    "sed -n 's/config.key/x/p' report.js",
    "sed 's/\\.key/\\.id/' report.js",
    "echo api.key/rotate",
    "git grep foo",
    "git grep -n foo -- '*.js'",
    "git grep --untracked foo src",
    "git log --oneline -5",
)


class NothingToProtect(WorldTest):
    def test_in_a_repo_without_a_never_read_file_no_ordinary_command_is_refused(self):
        self.passes("start", SENTENCE)
        for name in ("src/a.js", "src/b.json", "deploy/readme.txt", "node_modules/pkg/index.js", "dist/out.js"):
            self.world.write(name, "x\n")
        self.world.write("package.json", "{}\n")
        self.world.write(".git/info/exclude", "node_modules/\ndist/\n")
        self.assertGreaterEqual(len(ORDINARY), 40)
        for row in ORDINARY:
            tool, given = row if isinstance(row, tuple) else ("Bash", {"command": row})
            reason = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
            with self.subTest(row):
                self.assertIsNone(reason)



class SearchesBesideASecret(Searched):
    def test_no_search_over_a_folder_is_judged(self):
        self.secrets_in_the_repo()
        self.world.write("src/a.js", "x\n")
        for row in ORDINARY + ("grep -rn KEY .", "rg -u KEY .", "rg -n KEY 2>/dev/null", "grep -r KEY deploy"):
            tool, given = row if isinstance(row, tuple) else ("Bash", {"command": row})
            with self.subTest(row):
                self.assertIsNone(self.denied(tool, **given))
        self.assertIsNone(self.denied("Grep", pattern="KEY"))
        self.assertIsNone(self.denied("Grep", pattern="KEY", path="deploy"))


if __name__ == "__main__":
    unittest.main()
