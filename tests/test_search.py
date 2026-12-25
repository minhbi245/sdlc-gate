import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import SENTENCE, WorldTest, load_tests

RG = os.environ.get("SDLC_TEST_RG") or shutil.which("rg")
GREPS = [("grep", path) for path in (shutil.which("grep", path="/usr/bin:/bin"),) if path]
GREPS += [("ugrep", path) for path in (os.environ.get("SDLC_TEST_UGREP"),) if path]
SECRETS = (".env", "credentials.json", "deploy/server.pem")
PLAIN = ("a.js", "deploy/notes.txt")

YES, NO = True, False

GREP_TOOL = (
    ({}, YES, NO),
    ({"glob": "*.js"}, NO, NO),
    ({"glob": "*.txt"}, NO, NO),
    ({"glob": "**/*.js"}, NO, NO),
    ({"glob": "*.json"}, YES, YES),
    ({"glob": "*.JSON"}, YES, YES),
    ({"glob": "*.pem"}, YES, YES),
    ({"glob": ".env*"}, YES, YES),
    ({"glob": "deploy/*"}, YES, YES),
    ({"glob": "*.{js,json}"}, YES, YES),
    ({"glob": "*.[p]em"}, YES, YES),
    ({"glob": "*.p?m"}, YES, YES),
    ({"glob": "*.js *.pem"}, YES, YES),
    ({"glob": "*.js,*.pem"}, YES, YES),
    ({"glob": "!*.pem"}, YES, NO),
    ({"glob": "!{credentials.json,server.pem}"}, YES, NO),
    ({"glob": "!{.env,credentials.json,server.pem}"}, NO, NO),
    ({"glob": "!*.{pem,json}"}, YES, YES),
    ({"glob": "!*.p?m"}, YES, YES),
    ({"glob": "!deploy/server.pem"}, YES, NO),
    ({"type": "js"}, YES, YES),
    ({"type": "json"}, YES, YES),
)

RG_ROWS = (
    ("", YES, NO),
    ("-g '*.js'", NO, NO),
    ("-g '*.json'", YES, YES),
    ("-g '*.JSON'", YES, YES),
    ("--iglob '*.JSON'", YES, YES),
    ("--glob='*.pem'", YES, YES),
    ("-g'*.pem'", YES, YES),
    ("-g '.env*'", YES, YES),
    ("-g 'deploy/*'", YES, YES),
    ("-g '*.{js,json}'", YES, YES),
    ("-g '*.[p]em'", YES, YES),
    ("-g '*.p?m'", YES, YES),
    ("-g '*.js' -g '*.pem'", YES, YES),
    ("-g '!*' -g '*.pem'", YES, YES),
    ("-g '!*.pem' -g '*.pem'", YES, YES),
    ("-g '*.js' -g '!*.pem'", YES, YES),
    ("-g '!*.pem'", YES, NO),
    ("-g '!*.pem' -g '!credentials.json'", NO, NO),
    ("--glob=!*.pem --glob=!credentials.json", NO, NO),
    ("-g '!{credentials.json,server.pem}'", NO, NO),
    ("-g '!{credentials.json,server.p?m}'", YES, YES),
    ("-g '!**/server.pem' -g '!credentials.json'", NO, NO),
    ("-g '!deploy/server.pem' -g '!credentials.json'", YES, NO),
    ("-g '!deploy' -g '!credentials.json'", NO, NO),
    ("-t json", YES, YES),
    ("-tjs", YES, YES),
    ("--type json", YES, YES),
    ("-T json", YES, YES),
    ("--type-add 'e:.env*' -t e", YES, YES),
    ("--ignore-file a.js", YES, YES),
    ("--no-such-option", YES, YES),
    ("-g '*.js' --no-such-option", YES, YES),
    ("-u", YES, YES),
    ("-uu", YES, YES),
    ("-uuu", YES, YES),
    ("--hidden", YES, NO),
    ("-.", YES, NO),
    ("--no-ignore", YES, YES),
    ("--no-ignore-vcs", YES, YES),
    ("-u -g '!*.pem' -g '!credentials.json'", NO, NO),
    ("-uu -g '!*.pem' -g '!credentials.json'", YES, YES),
    ("-L -g '*.js'", NO, NO),
    ("-n --no-heading -i -C 2 -m1 -g '*.js'", NO, NO),
)

GREP_ROWS = (
    ("", YES, YES),
    ("--include='*.js'", NO, NO),
    ("--include '*.txt'", NO, NO),
    ("--include='*.PEM'", YES, YES),
    ("--include='*.[p]em'", YES, YES),
    ("--include='*.{js,json}'", YES, YES),
    ("--include='*.js' --include='*.pem'", YES, YES),
    ("--include='*.js' --exclude='*.pem'", YES, YES),
    ("--exclude='server.pem' --include='*.pem'", YES, YES),
    ("--exclude='*.pem' --exclude=credentials.json --exclude=.env", NO, NO),
    ("--exclude='{server.pem,credentials.json}' --exclude=.env", YES, YES),
    ("--exclude='deploy/server.pem' --exclude=credentials.json --exclude=.env", YES, YES),
    ("--exclude-dir=deploy --exclude=credentials.json --exclude=.env", NO, NO),
    ("--include='*.js' --exclude-dir=deploy", NO, NO),
    ("--exclude-from=a.js", YES, YES),
    ("--recurs", YES, YES),
    ("-S", YES, YES),
    ("-d recurse", YES, YES),
    ("--color=auto -i -w --include='*.js'", NO, NO),
)


class Searched(WorldTest):
    ignored = False

    def setUp(self):
        super().setUp()
        self.passes("start", SENTENCE)
        for name in SECRETS + PLAIN:
            self.world.write(name, "KEY in %s\n" % name)
        if self.ignored:
            self.world.write(".git/info/exclude", "".join(name + "\n" for name in SECRETS))

    def denied(self, tool, env=None, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given}, env=env)
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def command(self, text, env=None):
        return self.denied("Bash", env=env, command=text)

    def listed(self, argv, executable, env=None):
        done = subprocess.run(
            argv, executable=executable, cwd=str(self.world.work), env=dict(self.world.env, **(env or {})),
            capture_output=True, stdin=subprocess.DEVNULL,
        )
        names = done.stdout.decode("utf-8", "replace").splitlines()
        return {name[2:] if name.startswith("./") else name for name in names}

    def real_rg(self, args, env=None):
        if not RG:
            return set()
        return self.listed(["rg", "-l", *args], RG, env)

    def real_grep(self, args, env=None):
        found = set()
        for name, path in GREPS:
            found |= self.listed([name, "-l", *args], path, env)
        return found

    def secrets_read(self, names):
        return sorted(set(names) & set(SECRETS))

    def tool_args(self, given):
        args = ["--no-config", "--hidden", "--glob", "!.git"]
        pattern = given.get("glob") or ""
        for piece in pattern.split():
            pieces = [piece] if "{" in piece else [p for p in piece.split(",") if p]
            for part in pieces:
                args += ["--glob", part]
        if given.get("type"):
            args += ["--type", given["type"]]
        return args + ["KEY", "."]

    def check(self, label, wanted, reason, read):
        with self.subTest(label):
            self.assertEqual(reason is not None, wanted, reason)
            if self.secrets_read(read):
                self.assertIsNotNone(reason, "the real tool reads %s" % self.secrets_read(read))

    def grep_tool_table(self, column):
        for given, *wanted in GREP_TOOL:
            reason = self.denied("Grep", pattern="KEY", **given)
            self.check(given, wanted[column], reason, self.real_rg(self.tool_args(given)))
            if reason:
                followed = {"glob": re.search(r'glob to "([^"]+)"', reason).group(1)}
                with self.subTest("following", given=given):
                    self.assertIsNone(self.denied("Grep", pattern="KEY", **followed))
                    self.assertEqual(self.secrets_read(self.real_rg(self.tool_args(followed))), [])

    def command_table(self, rows, program, real, column):
        base = shlex.split(program)
        for filters, *wanted in rows:
            text = "%s %s KEY ." % (program, filters)
            reason = self.command(text)
            self.check(text, wanted[column], reason, real(base[1:] + shlex.split(filters) + ["KEY", "."]))
            if reason:
                added = re.search(r"add (.+) and run it again", reason).group(1)
                followed = "%s %s KEY ." % (program, added)
                with self.subTest("following", text=followed):
                    self.assertIsNone(self.command(followed))
                    self.assertEqual(self.secrets_read(real(shlex.split(followed)[1:])), [])


class Plain(Searched):
    def test_the_grep_tool_reads_nothing_the_hook_lets_through(self):
        self.grep_tool_table(0)

    def test_rg_reads_nothing_the_hook_lets_through(self):
        self.command_table(RG_ROWS, "rg", self.real_rg, 0)

    def test_grep_reads_nothing_the_hook_lets_through(self):
        self.command_table(GREP_ROWS, "grep -rn", self.real_grep, 0)


class Ignored(Searched):
    ignored = True

    def test_the_grep_tool_reads_nothing_the_hook_lets_through(self):
        self.grep_tool_table(1)

    def test_rg_reads_nothing_the_hook_lets_through(self):
        self.command_table(RG_ROWS, "rg", self.real_rg, 1)

    def test_grep_reads_nothing_the_hook_lets_through(self):
        self.command_table(GREP_ROWS, "grep -rn", self.real_grep, 1)


class Hidden(Searched):
    def clear(self):
        for name in SECRETS:
            (self.world.work / name).unlink()

    def refused_as_the_tool_reads(self, text, secret, env=None, program="rg"):
        real = self.real_rg if program == "rg" else self.real_grep
        args = shlex.split(text)[1:]
        if RG if program == "rg" else GREPS:
            self.assertIn(secret, real(args, env), text)
        self.assertIsNotNone(self.command(text, env=env), text)

    def test_a_secret_deep_in_an_ignored_folder_is_in_reach_of_grep_and_rg_u(self):
        self.clear()
        self.world.write(".git/info/exclude", "node_modules/\n")
        self.world.write("node_modules/pkg/test/cert.pem", "KEY\n")
        for text, program in (("grep -rn KEY .", "grep"), ("rg -u KEY .", "rg")):
            self.refused_as_the_tool_reads(text, "node_modules/pkg/test/cert.pem", program=program)
        self.assertIsNone(self.command("rg KEY ."))
        self.assertIsNone(self.denied("Grep", pattern="KEY"))

    def test_an_ignored_folder_named_as_the_target_is_read(self):
        self.clear()
        self.world.write(".git/info/exclude", "build/\n")
        self.world.write("build/out/built.pem", "KEY\n")
        for target in ("build", "build/out"):
            self.refused_as_the_tool_reads("rg KEY " + target, "build/out/built.pem")
            self.assertIsNotNone(self.denied("Grep", pattern="KEY", path=target), target)

    def test_a_name_that_a_negation_brings_back_is_read(self):
        self.clear()
        self.world.write(".git/info/exclude", ".env\n!.env.example\n!.conf/\n")
        self.world.write(".env.example", "KEY\n")
        self.refused_as_the_tool_reads("rg KEY .", ".env.example")
        (self.world.work / ".env.example").unlink()
        self.world.write(".conf/server.pem", "KEY\n")
        self.refused_as_the_tool_reads("rg KEY .", ".conf/server.pem")

    def test_an_ignore_file_of_rg_that_brings_files_back_is_honoured(self):
        self.clear()
        self.world.write(".git/info/exclude", "keys/\n")
        self.world.write("keys/server.pem", "KEY\n")
        self.world.write(".ignore", "!keys/\n")
        self.refused_as_the_tool_reads("rg KEY .", "keys/server.pem")

    def test_options_taken_from_the_environment_count(self):
        self.clear()
        self.world.write(".git/info/exclude", "keys/\n")
        self.world.write("keys/server.pem", "KEY\n")
        rc = self.world.base / "rgrc"
        rc.write_text("# comment\n--no-ignore\n")
        self.refused_as_the_tool_reads("rg KEY .", "keys/server.pem", env={"RIPGREP_CONFIG_PATH": str(rc)})
        self.assertIsNotNone(self.command("grep KEY .", env={"GREP_OPTIONS": "-r"}))
        self.assertIsNotNone(self.command("RIPGREP_CONFIG_PATH=x rg KEY ."))
        self.assertIsNone(self.command("rg KEY ."))

    def test_an_exclude_in_the_config_file_of_rg_does_not_widen_an_include(self):
        rc = self.world.base / "rgrc"
        rc.write_text("--no-ignore-global\n--glob=!report.xml\n-g\n!*.log\n")
        env = {"RIPGREP_CONFIG_PATH": str(rc)}
        self.assertIsNone(self.command("rg -g '*.js' KEY .", env=env))
        self.assertIsNone(self.denied("Grep", env=env, pattern="KEY", glob="*.js"))
        self.assertIsNotNone(self.command("rg KEY .", env=env))

    def test_a_followed_link_is_searched(self):
        self.clear()
        outside = self.world.base / "outside"
        outside.mkdir()
        (outside / "server.pem").write_text("KEY\n")
        os.symlink(str(outside), str(self.world.work / "linked"))
        self.refused_as_the_tool_reads("rg -L KEY .", "linked/server.pem")
        for text in ("grep -rS KEY .", "grep -R KEY .", "grep -r KEY linked", "rg KEY linked"):
            self.assertIsNotNone(self.command(text), text)

    def test_a_followed_link_to_a_very_large_folder_outside_is_not_walked_to_the_end(self):
        self.clear()
        outside = self.world.base / "large"
        outside.mkdir()
        for number in range(20001):
            (outside / ("f%d" % number)).touch()
        os.symlink(str(outside), str(self.world.work / "linked"))
        self.assertIn("too large", self.command("grep -R KEY ."))
        self.assertIsNone(self.command("grep -r KEY ."))

    def test_a_repo_inside_the_repo_is_searched(self):
        self.clear()
        inner = self.world.work / "vendor" / "lib"
        inner.mkdir(parents=True)
        self.world.git(inner, "init", "--quiet")
        (inner / "server.pem").write_text("KEY\n")
        self.refused_as_the_tool_reads("rg KEY .", "vendor/lib/server.pem")

    def test_an_exclude_written_with_an_equals_sign_is_not_taken_for_a_read(self):
        self.assertIsNone(self.command("rg --glob=!server.pem --glob=!credentials.json KEY ."))
        self.assertIsNone(self.command("rg -g!server.pem -g!credentials.json KEY ."))

    def test_a_name_that_is_not_plain_is_excluded_by_a_plain_form_that_works(self):
        self.clear()
        self.world.write("my keys/a b.pem", "KEY\n")
        reason = self.command("rg KEY .")
        added = re.search(r"add (.+) and run it again", reason).group(1)
        self.assertNotIn(" b", " ".join(shlex.split(added)))
        self.assertIsNone(self.command("rg %s KEY ." % added))
        if RG:
            self.assertNotIn("my keys/a b.pem", self.real_rg(shlex.split(added) + ["KEY", "."]))

    def test_a_folder_that_is_never_read_is_excluded_as_a_folder(self):
        self.clear()
        config = json.loads((self.world.work / ".sdlc" / "config.json").read_text())
        config["never_read"] = ["private"]
        self.world.write(".sdlc/config.json", json.dumps(config))
        self.world.commit("config", ".sdlc/config.json")
        state = self.world.ticket_dir() / "state.json"
        data = json.loads(state.read_text())
        data["base"] = self.world.git(self.world.work, "rev-parse", "HEAD")
        state.write_text(json.dumps(data))
        for number in range(8):
            self.world.write("private/n%d.txt" % number, "KEY\n")
        self.assertIn("--exclude-dir='private'", self.command("grep -rn KEY ."))
        self.assertIn("-g '!private'", self.command("rg KEY ."))
        self.assertIn('"!private"', self.denied("Grep", pattern="KEY"))
        self.assertIsNone(self.command("grep -rn --exclude-dir='private' KEY ."))
        self.assertIsNone(self.command("rg -g '!private' KEY ."))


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


if __name__ == "__main__":
    unittest.main()
