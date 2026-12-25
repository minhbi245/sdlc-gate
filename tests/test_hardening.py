import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, World, WorldTest, intake_data, load_tests
from tests.test_e2e import BUILT, CASES, CLEAN, Flow

from core import build, comments, config, diffs, expected, github, guard, junit, sandbox, verify
from core.gitio import Repo
from core.result import Refused, Unchecked

VALUE = "q7Rw2xLm9ZtB4kVnP3sD8a"
QUOTED = "pass" + 'word = "' + VALUE + '"'


def found(path, text, new=False):
    problems, unknown = comments.check(path, text, set(range(1, text.count("\n") + 2)), new)
    return len(problems), unknown


class Hardening(Flow):
    def plan(self, *replies):
        self.world.plan_codex(list(replies))

    def commit_change(self, path, text):
        self.world.write(path, text)
        return self.world.commit("change " + path, path)

    def red_is_refused(self):
        return self.refused("red", "--file", self.world.file("red.json", self.red_input))

    def new_criteria_on_the_same_commits(self, cases):
        red, fix = self.world.state()["red"]["head"], self.world.state()["head"]
        self.passes("back", "intake")
        criteria = intake_data()["criteria"]
        criteria[1] = {"id": "AC-2", "text": "Words are joined with dots."}
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(criteria=criteria)))
        self.world.say(body["say"])
        self.assertIsNone(self.world.ok())
        self.plan(self.reply(cases), self.reply(CLEAN))
        self.passes("expected")
        self.world.git(self.world.work, "merge", "-q", "--ff-only", red)
        self.red()
        self.world.git(self.world.work, "merge", "-q", "--ff-only", fix)
        self.built()
        self.passes("gates")
        self.passes("review")


def other_cases(line):
    cases = json.loads(json.dumps(CASES))
    cases["cases"][1]["lines"] = [line]
    return cases


class VerifyRecords(Hardening):
    stage = "checked"

    def test_new_locked_cases_on_the_same_commit_are_run_again(self):
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.passes("verify")
        self.passes("finish")
        head = self.world.state()["head"]
        self.new_criteria_on_the_same_commits(other_cases("Name: R.e.d"))
        self.assertEqual(self.world.state()["head"], head)
        self.assertIn("FAIL", self.refused("verify")["say"])

    def test_a_fail_on_a_commit_stays_whatever_the_cases_say_later(self):
        state = self.world.ticket_dir() / "state.json"
        data = json.loads(state.read_text())
        data["expected"]["cases"][1]["lines"] = ["Name: wrong"]
        data["expected"]["digest"] = "0" * 64
        state.write_text(json.dumps(data))
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.refused("verify")
        self.new_criteria_on_the_same_commits(CASES)
        self.assertIn("FAIL", self.refused("verify")["say"])


class HiddenCode(Hardening):
    stage = "tested"

    def test_a_code_file_with_a_nul_byte_stops_for_a_person(self):
        self.write_fix()
        self.commit_change("helper.js", "// hidden\nconst a = '\0';\n")
        self.built()
        self.assertIn("helper.js", self.refused("gates")["reason"])
        self.assertEqual(self.world.state()["phase"], "stopped")

    def test_a_binary_data_file_is_listed_as_not_reviewed(self):
        self.write_fix()
        (self.world.work / "icon.png").write_bytes(b"\x89PNG\0\0 hidden-bytes")
        self.world.commit("icon", "icon.png")
        self.built()
        self.passes("gates")
        self.plan(self.reply(CLEAN))
        self.passes("review")
        prompt = self.world.codex_calls()[-1]["prompt"]
        self.assertIn("not reviewed, binary: icon.png", prompt)
        self.assertNotIn("hidden-bytes", prompt)
        self.passes("verify")
        self.passes("finish")
        self.assertIn("icon.png", (self.world.ticket_dir() / "pr.md").read_text().split("Not reviewed, binary")[1])


class Attributes(Hardening):
    world_options = {
        "files": {
            "report.js": "const name = process.argv[process.argv.indexOf('--name') + 1] || '';\n"
            "function format(value) {\n  return 'Name: ' + value.split(' ')[0];\n}\nmodule.exports = { format };\n"
            "if (require.main === module) console.log(format(name));\n",
            "test/old.test.js": "require('node:test').test('keeps a single word', () => {});\n",
            ".gitattributes": "*.js -diff\n",
        }
    }
    stage = "tested"

    def test_attributes_of_the_base_cannot_hide_a_comment(self):
        self.write_fix(self.fixed + "// hidden\n")
        self.built()
        self.assertIn("report.js", self.refused("gates")["reason"])

    def test_attributes_of_the_base_cannot_hide_code_from_the_reviewer(self):
        self.write_fix()
        self.built()
        self.passes("gates")
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.assertIn("+  return 'Name: ' + value;", self.world.codex_calls()[-1]["prompt"])

    def test_colour_settings_cannot_hide_a_comment(self):
        self.world.git(self.world.work, "config", "color.ui", "always")
        self.world.git(self.world.work, "config", "color.diff", "always")
        self.write_fix(self.fixed + "// hidden\n")
        self.built()
        self.assertIn("report.js", self.refused("gates")["reason"])


class Order(unittest.TestCase):
    def test_expected_lines_must_appear_in_their_order(self):
        case = {"lines": ["Ann", "Bob"], "exit": 0}
        self.assertFalse(verify.compare(case, 0, "Bob\nAnn\n"))
        self.assertTrue(verify.compare(case, 0, "Ann\nx\nBob\n"))
        self.assertFalse(verify.compare({"lines": ["a", "a"], "exit": 0}, 0, "a\n"))

    def test_codex_is_told_that_order_counts(self):
        state = {"proposal": {"data": {"criteria": []}}, "text": "x"}
        self.assertIn("in that order", expected.prompt(state, {"usage": "u", "examples": []}))


class Scanners(unittest.TestCase):
    def test_a_slash_after_an_operand_is_not_a_regex(self):
        for path, text in (("a.js", "i++ / 2; // c\n"), ("a.js", "i-- / 2; // c\n"), ("a.ts", "x! / 2; // c\n")):
            self.assertEqual(found(path, text), (1, False), text)
        self.assertEqual(found("a.js", "if (!/a\\/b/.test(x)) y();\n"), (0, False))

    def test_shell_arithmetic_and_ansi_quotes_do_not_swallow_the_file(self):
        self.assertEqual(found("a.sh", "y=$((1 << BITS))\n# c\n"), (1, False))
        self.assertEqual(found("a.sh", "(( y = 1 << BITS ))\n# c\n"), (1, False))
        self.assertEqual(found("a.sh", "x=$'it\\'s'\n# c\n"), (1, False))

    def test_a_here_document_without_end_is_unchecked(self):
        self.assertEqual(found("a.sh", "cat <<EOF\nx\n# c\n"), (0, True))

    def test_a_data_name_counts_only_without_a_suffix(self):
        for path in ("version.rb", "version.sql", "license.lua"):
            self.assertEqual(found(path, "x\n"), (0, True), path)
        for path in ("LICENSE", "VERSION", "CHANGELOG.md"):
            self.assertEqual(found(path, "x\n"), (0, False), path)

    def test_a_directive_passes_only_in_its_exact_form(self):
        exact = (
            ("a.py", "x = 1  # noqa\n"), ("a.py", "x = 1  # noqa: E501, W291\n"), ("a.py", "x = 1  # type: ignore[attr]\n"),
            ("a.py", "x = 1  # pragma: no cover\n"), ("a.js", "// eslint-disable-next-line no-console\n"),
            ("a.ts", "// @ts-expect-error\n"), ("a.go", "//nolint:errcheck\n"), ("a.sh", "# shellcheck disable=SC2086\n"),
            ("a.rs", "// SAFETY: the pointer is valid\nunsafe { x() }\n"),
        )
        for path, text in exact:
            self.assertEqual(found(path, text), (0, False), text)
        prose = (
            ("a.py", "x = 1  # noqa because it is long\n"), ("a.py", "x = 1  # type: ignore, see above\n"),
            ("a.js", "// eslint-disable-next-line no-console -- we want it\n"), ("a.ts", "// @ts-ignore for now\n"),
            ("a.go", "//nolint this is fine\n"), ("a.sh", "# shellcheck disable=SC1 it is wrong\n"),
            ("a.rs", "// SAFETY: a note on nothing\nlet x = 1;\n"), ("a.css", "/*! our note */\n"),
        )
        for path, text in prose:
            self.assertEqual(found(path, text), (1, False), text)

    def test_a_license_header_needs_a_license_or_copyright_line(self):
        self.assertEqual(found("a.py", "# see the license of this idea\nx = 1\n", new=True), (1, False))
        self.assertEqual(found("a.py", "# Copyright (c) 2026 A Person\nx = 1\n", new=True), (0, False))
        self.assertEqual(found("a.py", "# Licensed under the MIT License\nx = 1\n", new=True), (0, False))
        self.assertEqual(found("a.py", "# Copyright 2026 A\n\n# our note\nx = 1\n", new=True), (1, False))


class Secrets(Hardening):
    def test_a_secret_quoted_inside_a_json_string_is_found(self):
        self.passes("start", SENTENCE)
        data = intake_data(criteria=[{"id": "AC-1", "text": "Login works with " + QUOTED}])
        body = self.refused("intake", "--file", self.world.file("i.json", data))
        self.assertIn("rule secret", body["reason"])
        self.assertNotIn(VALUE, json.dumps(body))
        self.assertNotIn(VALUE, (self.world.ticket_dir() / "state.json").read_text())

    def test_a_secret_quoted_in_an_answer_of_codex_is_dropped(self):
        bad = json.loads(json.dumps(CASES))
        bad["cases"][0]["lines"] = [QUOTED]
        self.plan(self.reply(bad))
        self.approve()
        body = self.refused("expected")
        self.assertIn("rule secret", body["reason"])
        self.assertNotIn(VALUE, (self.world.ticket_dir() / "state.json").read_text())


class Reach(WorldTest):
    def setUp(self):
        super().setUp()
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(str(self.world.work))

    def program(self, path, body):
        target = self.world.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
        target.chmod(0o755)
        return target

    def test_a_program_in_the_checkout_opens_nothing_around_the_checkout(self):
        self.program("work tree/report.sh", "#!/bin/sh\n")
        folders, files, _ = sandbox.tool_roots(["./report.sh"], self.world.work)
        for path in folders + files:
            self.assertNotEqual(path, str(self.world.base))
            self.assertFalse(path.startswith(str(self.world.work)), path)

    def test_a_tool_outside_a_bin_folder_opens_only_itself(self):
        tool = self.program("clients/app/tool", "#!/bin/sh\n")
        folders, files, _ = sandbox.tool_roots([str(tool)], self.world.work)
        self.assertEqual((folders, files), ([], [str(tool)]))
        tool = self.program("clients/bin/tool", "#!/bin/sh\n")
        folders, _, _ = sandbox.tool_roots([str(tool)], self.world.work)
        self.assertEqual(folders, [str(self.world.base / "clients"), str(self.world.base / "clients" / "bin")])

    def test_a_program_of_the_repo_is_never_started_outside_the_sandbox(self):
        marker = self.world.base / "ran"
        self.program("work tree/python-report", "#!/bin/sh\ntouch '%s'\n" % marker)
        sandbox.tool_roots(["./python-report", str(self.world.work / "python-report")], self.world.work)
        self.assertFalse(marker.exists())


class Environments(WorldTest):
    world_options = {
        "config": "python",
        "files": {
            "report.py": "x = 1\n",
            "tests/__init__.py": "",
            "tests/helpers.py": "VALUE = 1\n",
            "tests/test_old.py": "import unittest\n\nfrom .helpers import VALUE\n\n\nclass Old(unittest.TestCase):\n"
            "    def test_value(self):\n        self.assertEqual(VALUE, 1)\n",
        },
    }

    def box(self, **changes):
        cfg = config.parse((self.world.work / ".sdlc" / "config.json").read_bytes())
        cfg.update(changes)
        repo = Repo(self.world.work)
        box = sandbox.Box(repo, cfg)
        self.addCleanup(box.close)
        return box, cfg, repo.head()

    def test_a_venv_made_by_setup_works_offline_in_each_tree(self):
        box, _, base = self.box(setup="python3 -m venv .venv")
        for _ in range(2):
            tree = box.tree(base, base)
            script = (
                ".venv/bin/python -c 'import mimetypes, report; print(mimetypes.guess_type(\"a.html\")[0])' && "
                ".venv/bin/pip --version"
            )
            done = box.run(["/bin/sh", "-c", script], tree, 1)
            self.assertEqual(done.code, 0, done.out + done.err)
            self.assertIn(b"text/html", done.out)
            self.assertIn(str(tree).encode(), done.out)

    def test_the_runner_takes_relative_imports_in_a_test_package(self):
        box, cfg, base = self.box()
        out = box.fresh("out")
        done = box.run(["/bin/sh", "-c", cfg["test"]], box.tree(base, base), 1, out=out)
        self.assertEqual(done.code, 0, done.err)

    def test_configs_and_databases_of_homebrew_are_closed(self):
        rules = sandbox.profile([], [], [], [], False)
        for folder in ("/opt/homebrew/var", "/opt/homebrew/etc", "/usr/local/var", "/usr/local/etc"):
            self.assertIn('(deny file-read-data (subpath "%s"))' % folder, rules)
        box, _, base = self.box()
        for folder in ("/opt/homebrew/var", "/opt/homebrew/etc"):
            if os.path.isdir(folder):
                done = box.run(["/bin/ls", folder], box.tree(base, base), 1)
                self.assertNotEqual(done.code, 0, folder)

    def test_a_failing_setup_shows_the_end_of_its_output(self):
        from core.result import Unchecked

        box, _, base = self.box(setup="echo the reason it failed; exit 3")
        with self.assertRaises(Unchecked) as raised:
            box.tree(base, base)
        self.assertIn("the reason it failed", str(raised.exception))


class SameName(Hardening):
    world_options = {
        "files": {
            "report.js": "const name = process.argv[process.argv.indexOf('--name') + 1] || '';\n"
            "function format(value) {\n  return 'Name: ' + value.split(' ')[0];\n}\nmodule.exports = { format };\n"
            "if (require.main === module) console.log(format(name));\n",
            "test/a.test.js": "require('node:test').test('works', () => {});\n",
            "test/b.test.js": "require('node:test').test('works', () => {});\n",
            "test/old.test.js": "require('node:test').test('keeps a single word', () => {});\n",
        }
    }
    stage = "tested"

    def test_two_old_tests_with_one_name_do_not_block_the_ticket(self):
        self.write_fix()
        self.built()
        self.passes("gates")


class BrokenBase(Hardening):
    world_options = {
        "files": dict(SameName.world_options["files"], **{
            "test/broken.test.js": "require('node:test').test('broken before', () => { throw new Error('x'); });\n",
        })
    }
    stage = "tested"

    def test_a_test_broken_before_the_ticket_is_named_as_such(self):
        self.write_fix()
        self.built()
        reason = self.refused("gates")["reason"]
        self.assertIn("broken before", reason)
        self.assertIn("also fail on the base", reason)


class WayOn(Hardening):
    stage = "ready_for_red"
    BROKEN = "const { test } = require('node:test');\ntest('keeps a name with a space', () => { missing(); });\n"

    def test_a_refused_red_says_how_to_amend_and_the_way_works(self):
        base = self.world.state()["base"]
        self.write_test(self.BROKEN)
        self.assertIn("git commit --amend", self.red_is_refused()["do"])
        self.world.write(self.test_file, self.new_test)
        self.world.commit("second try", self.test_file)
        advice = self.red_is_refused()["do"]
        self.assertIn("git reset --soft " + base, advice)
        self.world.git(self.world.work, "reset", "-q", "--soft", base)
        self.world.commit("one test", self.test_file)
        self.red()

    def test_a_dirty_tree_at_red_leaves_a_way_on(self):
        self.write_test()
        self.world.write("left over.txt", "x\n")
        self.assertIn("sdlc-gate red again", self.red_is_refused()["do"])

    def test_the_builder_is_told_to_amend(self):
        self.assertIn("--amend", (ROOT / "harness" / "claude" / "agents" / "builder.md").read_text())


class MapErrors(Hardening):
    stage = "tested"

    def test_a_wrong_name_in_the_map_is_corrected_without_a_new_commit(self):
        self.write_fix()
        self.built({"tests": {"AC-1": ["keeps a name with a space"], "AC-2": ["no such test"]}})
        self.assertIn("no new commit is needed", self.refused("gates")["do"])
        self.built()
        self.passes("gates")

    def test_each_refusal_of_built_says_what_to_do(self):
        self.assertIn("Commit", self.refused("built", "--file", self.world.file("b.json", BUILT))["do"])
        self.write_fix()
        self.world.write("left over.txt", "x\n")
        body = self.refused("built", "--file", self.world.file("b.json", BUILT))
        self.assertIn("run sdlc-gate built again", body["do"])
        (self.world.work / "left over.txt").unlink()
        self.world.transcript.write_text("")
        body = self.refused("built", "--file", self.world.file("b.json", BUILT))
        self.assertIn("report to the person", body["do"])
        self.world.say("done")
        body = self.refused("built", "--file", self.world.file("b.json", {"tests": {}}))
        self.assertIn("run sdlc-gate built again", body["do"])
        self.commit_change(self.test_file, "const { test } = require('node:test');\n")
        body = self.refused("built", "--file", self.world.file("b.json", BUILT))
        self.assertIn("git checkout %s -- " % self.world.state()["red"]["head"], body["do"])


class GhostSessions(Hardening):
    stage = "tested"

    def other_session(self, model):
        path = self.world.transcript.parent / "other.jsonl"
        row = {"type": "assistant", "message": {"model": model, "content": []}}
        path.write_text(json.dumps({"type": "user"}) + "\n" + json.dumps(row) + "\n")
        self.world.hook({"hook_event_name": "UserPromptSubmit", "session_id": "other", "transcript_path": str(path)})

    def test_a_session_without_a_real_answer_adds_no_model(self):
        self.other_session("<synthetic>")
        self.write_fix()
        self.built()

    def test_with_no_real_answer_anywhere_the_writer_stays_unknown(self):
        self.world.transcript.write_text("")
        self.write_fix()
        self.assertIn("unknown", self.refused("built", "--file", self.world.file("b.json", BUILT))["reason"])


class Runner(Hardening):
    world_options = {
        "edit_config": lambda data: data["commands"].update(test="sh tools/test.sh"),
        "files": dict(
            {k: v for k, v in SameName.world_options["files"].items()},
            **{"tools/test.sh": "exec node --test --test-reporter=junit "
               "--test-reporter-destination=\"$SDLC_OUT/junit.xml\" 'test/**/*.test.js'\n"}
        ),
    }
    stage = "tested"

    def test_the_script_that_runs_the_tests_is_frozen(self):
        self.write_fix()
        self.commit_change("tools/test.sh", "exit 0\n")
        self.built()
        self.assertIn("tools/test.sh", self.refused("gates")["reason"])
        self.assertEqual(self.world.state()["phase"], "stopped")


class NamedSource(Hardening):
    world_options = {
        "edit_config": lambda data: data["commands"].update(
            test="node --check report.js && node --test --test-reporter=junit "
            "--test-reporter-destination=\"$SDLC_OUT/junit.xml\" 'test/**/*.test.js'"
        )
    }
    stage = "tested"

    def test_the_stop_names_the_file_and_why_it_cannot_change(self):
        self.write_fix()
        self.built()
        reason = self.refused("gates")["reason"]
        self.assertIn("report.js: the test command names this file, so a ticket cannot change it", reason)


class NamedFiles(unittest.TestCase):
    def test_every_base_file_named_by_a_command_is_found(self):
        files = {"tools/a.sh", "build.mk", "tools/runner.py", "setup.mjs", "scripts/t.js", "run.sh", "report.py"}
        scripts = {"test": "node scripts/t.js"}
        cases = {
            "bash -e ./tools/a.sh": {"tools/a.sh"},
            "make -f build.mk test": {"build.mk"},
            "python3 -m tools.runner -s tests": {"tools/runner.py"},
            "node --import=./setup.mjs --test": {"setup.mjs"},
            "sh -c 'sh run.sh && true'": {"run.sh"},
            "cd tools && sh a.sh": {"tools/a.sh"},
            "npm test": {"scripts/t.js"},
            "python3 -m unittest report": set(),
        }
        for command, wanted in cases.items():
            self.assertEqual(guard.named_files(command, files, scripts), wanted, command)

    def test_more_runner_configs_are_frozen(self):
        for path in (".pytest.ini", "pytest.toml", "jest.setup.js", "vitest.setup.ts", "bunfig.toml", ".gitlab-ci.yml",
                     ".circleci/config.yml"):
            self.assertTrue(guard.frozen(path), path)


class Patterns(WorldTest):
    def test_a_final_slash_covers_the_folder(self):
        for patterns in (["db/migrations/"], ["./db/migrations/"]):
            self.assertTrue(guard.matches("db/migrations/1.sql", patterns), patterns)

    def test_braces_brackets_and_negation_are_refused_in_the_config(self):
        data = json.loads((self.world.work / ".sdlc" / "config.json").read_text())
        for field, pattern in (("risky_paths", "src/{auth,pay}/**"), ("never_read", "a[0-9]"), ("frozen_paths", "!a")):
            with self.assertRaises(Refused, msg=pattern):
                config.parse(json.dumps(dict(data, **{field: [pattern]})).encode())


class Searches(WorldTest):
    def denied(self, tool, **given):
        result = self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})
        return result and result["hookSpecificOutput"]["permissionDecisionReason"]

    def command(self, text):
        return self.denied("Bash", command=text)

    def setUp(self):
        super().setUp()
        self.passes("start", SENTENCE)
        self.world.write("deploy/readme.txt", "x\n")

    def test_a_search_is_allowed_where_no_secret_file_is(self):
        self.world.write(".git/info/exclude", "node_modules/\n")
        self.world.write("node_modules/pkg/deep/.npmrc", "x\n")
        for text in ("rg X", "grep -r x deploy", "grep X report.js", "grep -rn X . --exclude-dir=node_modules"):
            self.assertIsNone(self.command(text), text)
        self.assertIn("--exclude='.npmrc'", self.command("grep -rn X ."))
        self.assertIsNone(self.denied("Grep", pattern="x", path="deploy"))

    def test_a_recursive_search_over_a_secret_file_is_refused_with_the_way_out(self):
        self.world.write("deploy/server.pem", "not a real key\n")
        for text in ("grep -rn X .", "grep -r x deploy", "grep -nR x deploy/", "cd deploy && grep -r x"):
            self.assertIn("--exclude='server.pem'", self.command(text) or "", text)
        self.assertIn("-g '!server.pem'", self.command("rg --no-ignore X") or "")
        self.assertIn("!server.pem", self.denied("Grep", pattern="x", path="deploy") or "")

    def test_the_exclude_option_opens_the_search(self):
        self.world.write("deploy/server.pem", "not a real key\n")
        for text in ("grep -rn X . --exclude='*.pem'", "grep -rn --exclude-dir=deploy X .", "rg -g '!*.pem' X",
                     "grep -rn --include='*.js' X ."):
            self.assertIsNone(self.command(text), text)
        self.assertIsNone(self.denied("Grep", pattern="x", glob="*.js"))

    def test_an_ignored_secret_file_directly_in_the_target_is_still_in_reach(self):
        self.world.write(".git/info/exclude", ".env\n")
        self.world.write(".env", "A=1\n")
        self.assertIsNotNone(self.command("grep -rn X ."))

    def test_more_ways_to_write_a_push_are_refused(self):
        for text in ("if git push; then echo; fi", "timeout 30s git push", 'out="$(git push)"', "while ! git push; do x; done",
                     'echo "a $(gh pr merge 1) b"'):
            self.assertIsNotNone(self.command(text), text)


class Starting(WorldTest):
    def test_a_start_that_died_before_the_branch_was_made_can_go_on(self):
        self.passes("start", SENTENCE)
        branch = self.world.state()["branch"]
        self.world.git(self.world.work, "switch", "-q", "main")
        self.world.git(self.world.work, "branch", "-q", "-D", branch)
        self.passes("start", SENTENCE)
        self.assertEqual(self.world.git(self.world.work, "symbolic-ref", "--short", "HEAD"), branch)


class Protection(unittest.TestCase):
    def test_required_checks_with_an_empty_list_are_missing(self):
        rules = {"required_status_checks": {"strict": True, "contexts": [], "checks": []}}
        self.assertIn("required status checks", github.missing_protection(rules))
        rules = {"required_status_checks": {"contexts": ["ci"]}}
        self.assertNotIn("required status checks", github.missing_protection(rules))


class ManualReason(unittest.TestCase):
    def test_a_manual_check_with_a_blank_reason_is_refused(self):
        entry = {"criterion": "AC-1", "args": None, "stdin": None, "exit": None, "lines": None, "manual": "   "}
        with self.assertRaises(Refused):
            expected.validate({"cases": [entry]}, ["AC-1"], "u")


class HookCommand(WorldTest):
    def run_hook(self, event, cwd, project=None):
        hooks = json.loads((ROOT / "harness" / "claude" / "hooks.json").read_text())["hooks"]
        command = hooks[event][0]["hooks"][0]["command"]
        env = {"PATH": str(self.world.base / "no-tools"), "CLAUDE_PLUGIN_ROOT": str(ROOT), "PWD": str(cwd)}
        if project:
            env["CLAUDE_PROJECT_DIR"] = str(project)
        return subprocess.run(["/bin/sh", "-c", command], cwd=str(cwd), env=env, capture_output=True, input=b"{}").returncode

    def test_without_python_nothing_is_blocked_where_no_ticket_ever_was(self):
        plain = self.world.base / "plain folder"
        plain.mkdir()
        for event in ("PreToolUse", "UserPromptSubmit", "SubagentStop"):
            self.assertEqual(self.run_hook(event, plain), 0, event)
            self.assertEqual(self.run_hook(event, self.world.work), 0, event)

    def test_without_python_the_hook_still_blocks_where_a_ticket_exists(self):
        self.passes("start", SENTENCE)
        tree = self.world.base / "second tree"
        self.world.git(self.world.work, "worktree", "add", "-q", "--detach", str(tree))
        inner = self.world.work / "test"
        for folder in (self.world.work, inner, tree):
            self.assertNotEqual(self.run_hook("PreToolUse", folder), 0, folder)
        self.assertNotEqual(self.run_hook("PreToolUse", self.world.base, project=self.world.work), 0)


FINDING = {
    "id": "x", "severity": "critical", "summary": "Empty name crashes", "place": "report.js:3", "input": "--name ''",
    "path": "format", "wrong_result": "crash", "main_path": True, "clause": None,
}
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
CLI = [sys.executable, "-I", str(ROOT / "core" / "cli.py")]
NODE_TEST = "node --test --test-reporter=junit --test-reporter-destination=\"$SDLC_OUT/junit.xml\" 'test/**/*.test.js'"


class State(Hardening):
    def edit_state(self, change):
        path = self.world.ticket_dir() / "state.json"
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def phase(self):
        return self.world.state()["phase"]


class LaterRounds(State):
    stage = "checked"

    def test_a_late_round_is_told_to_name_a_clause_and_may_not_leave_it_out(self):
        self.edit_state(lambda s: s.update(review_rounds=1))
        self.plan(self.reply({"findings": [FINDING], "earlier": []}))
        self.assertIn("required form", self.refused("review")["reason"])
        self.assertEqual(self.phase(), "review")
        prompt = self.world.codex_calls()[-1]["prompt"]
        self.assertIn("needs a clause", prompt)
        self.assertNotIn("clause is null", prompt)

    def test_a_second_launch_is_refused_while_the_first_runs(self):
        self.plan(self.reply(CLEAN, before=[CLI + ["review"]], cwd=str(self.world.work)), self.reply(CLEAN))
        self.passes("review")
        self.assertEqual(len(self.world.codex_calls()), 2)
        self.assertEqual(self.world.state()["review_rounds"], 1)

    def pending(self, pid, age):
        state = self.world.state()
        attempt = {
            "id": "lost", "step": "review", "phase": "review", "head": state["head"],
            "generation": state["generation"], "pid": pid, "started": time.time() - age,
        }
        self.edit_state(lambda s: s.update(pending=attempt, review_rounds=1))

    def test_a_live_launch_blocks_another(self):
        self.pending(os.getpid(), 0)
        self.plan(self.reply(CLEAN))
        self.assertIn("still running", self.refused("review")["reason"])
        self.assertEqual(len(self.world.codex_calls()), 1)

    def test_a_dead_or_old_launch_is_taken_over_and_keeps_its_round(self):
        gone = subprocess.Popen(["/usr/bin/true"])
        gone.wait()
        for pid, age in ((gone.pid, 0), (os.getpid(), 100000)):
            self.pending(pid, age)
            self.edit_state(lambda s: s.update(phase="review", review=None, reviews=[]))
            self.plan(self.reply(CLEAN))
            self.passes("review")
            self.assertEqual(self.world.state()["review_rounds"], 2)
            self.assertIn("took over the lost launch lost", (self.world.ticket_dir() / "audit.jsonl").read_text())

    def test_a_stored_review_is_taken_only_from_the_same_proposal(self):
        state = self.world.state()
        digest = diffs.diff_digest(Repo(self.world.work), state["base"], state["head"])
        finding = dict(FINDING, id="R1-F1", blocking=True)
        mine = {"round": 1, "diff": digest, "proposal": state["proposal"]["digest"], "findings": [finding],
                "cleared": [], "model": "m", "effort": "e", "binding": {}}
        other = dict(mine, proposal="another", findings=[])
        self.edit_state(lambda s: s.update(reviews=[mine, other], review_rounds=1))
        self.assertIn("R1-F1", self.refused("review")["reason"])
        self.assertEqual(len(self.world.codex_calls()), 1)


class Stopped(State):
    stage = "blocked"

    def reach_blocked(self):
        self.reach_checked()
        self.plan(self.reply({"findings": [FINDING], "earlier": []}))
        self.refused("review")

    def test_a_stopped_ticket_with_used_rounds_stops_again_before_any_new_call(self):
        self.write_fix(self.fixed.replace("'Name: ' + value", "'Name: ' + String(value)"), "second fix")
        self.built()
        self.passes("gates")
        self.plan(self.reply({"findings": [], "earlier": [{"id": "R1-F1", "cleared": False, "reason": "no"}]}))
        said = self.refused("review")["say"]
        self.assertIn("new ticket", said)
        self.assertIn("back intake", self.refused("back", "build")["reason"])
        self.passes("back", "intake")
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(files=[self.program])))
        self.assertIn("new ticket", body["say"])
        self.assertIn("2 review rounds", body["say"])
        self.assertEqual(self.phase(), "stopped")
        self.assertEqual(len(self.world.codex_calls()), 3)

    def test_two_verify_failures_stop_a_new_run_of_the_same_ticket(self):
        self.edit_state(lambda s: s.update(verify_failures=2))
        self.assertIn("2 times", self.refused("back", "build")["reason"])
        self.passes("back", "intake")
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(files=[self.program])))
        self.assertIn("2 times", body["say"])
        self.assertEqual(self.phase(), "stopped")


class SameDiff(State):
    stage = "checked"

    def reach_checked(self):
        self.reach_tested()
        self.write_fix()
        self.built()
        self.passes("gates")
        state = self.world.ticket_dir() / "state.json"
        data = json.loads(state.read_text())
        data["expected"]["cases"][1]["lines"] = ["Name: wrong"]
        state.write_text(json.dumps(data))

    def failed(self):
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.refused("verify")

    def test_an_empty_commit_after_a_fail_is_not_a_fix(self):
        self.failed()
        self.world.git(self.world.work, "commit", "-q", "--allow-empty", "-m", "noop")
        reason = self.refused("built", "--file", self.world.file("b.json", BUILT))["reason"]
        self.assertIn("no new commit with the fix", reason)

    def test_a_fail_stands_for_the_same_diff_under_another_commit(self):
        self.failed()
        red, fix = self.world.state()["red"]["head"], self.world.state()["head"]
        self.passes("back", "intake")
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(files=[self.program])))
        self.world.say(body["say"])
        self.assertIsNone(self.world.ok())
        self.passes("expected")
        self.world.git(self.world.work, "cherry-pick", "-x", red)
        self.red()
        self.world.git(self.world.work, "cherry-pick", "-x", fix)
        self.built()
        self.passes("gates")
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.assertNotEqual(self.world.state()["head"], fix)
        self.assertIn("FAIL", self.refused("verify")["say"])
        self.assertFalse((self.world.ticket_dir() / "verify" / self.world.state()["head"]).exists())


class Again(State):
    stage = "ready_for_red"

    def test_the_same_proposal_accepted_again_goes_on_to_red(self):
        self.passes("back", "intake")
        body = self.passes("intake", "--file", self.world.file("i.json", intake_data(files=[self.program])))
        self.world.say(body["say"])
        self.assertIsNone(self.world.ok())
        self.assertIn("never written again", self.passes("expected")["say"])
        self.assertEqual(self.phase(), "red")
        self.write_test()
        self.red()

    def test_a_comment_in_the_red_test_is_refused_while_it_can_still_change(self):
        self.write_test("// note\n" + self.new_test)
        body = self.red_is_refused()
        self.assertIn(self.test_file + ":1", body["reason"])
        self.assertIn("git commit --amend", body["do"])
        self.world.write(self.test_file, self.new_test)
        self.world.git(self.world.work, "commit", "-q", "--amend", "-am", "test")
        self.red()

    def test_the_red_test_must_lie_under_the_test_paths(self):
        self.world.write("spec/name.test.js", self.new_test)
        self.world.commit("test elsewhere", "spec/name.test.js")
        self.red_input = dict(self.red_input, file="spec/name.test.js")
        self.assertIn("test_paths", self.red_is_refused()["reason"])


class SessionRecords(State):
    stage = "fresh"

    def test_a_blocked_ok_records_no_session(self):
        self.propose()
        self.world.hook(
            {"hook_event_name": "UserPromptExpansion", "command_name": "sdlc:ok", "command_args": "",
             "session_id": "bad-session", "transcript_path": str(self.world.base / "none.jsonl")}
        )
        rows = self.world.ticket_dir() / "sessions.jsonl"
        self.assertNotIn("bad-session", rows.read_text() if rows.exists() else "")

    def test_answers_are_asked_again_after_back_intake(self):
        question = [{"id": "Q-1", "question": "Trim spaces?", "recommended": "No"}]
        self.passes("start", SENTENCE)
        data = self.world.file("i.json", intake_data(questions=question))
        self.passes("intake", "--file", data)
        self.passes("answers", "--file", self.world.file("a.json", {"answers": [{"id": "Q-1", "answer": "No"}]}))
        self.passes("intake", "--file", data)
        self.passes("back", "intake")
        self.assertIn("Trim spaces?", self.passes("intake", "--file", data)["say"])
        self.assertEqual(self.phase(), "answers")

    def test_a_second_start_checks_the_working_tree_and_the_head(self):
        self.propose()
        self.world.write("untracked.txt", "x\n")
        self.assertIn("not clean", self.refused("start", SENTENCE)["reason"])
        self.world.commit("outside")
        self.assertIn("recorded head", self.refused("start", SENTENCE)["reason"])


class Finished(State):
    stage = "verified"

    def reach_verified(self):
        self.reach_checked()
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.passes("verify")

    def test_evidence_of_another_generation_is_refused_at_finish(self):
        self.edit_state(lambda s: s["gates"]["binding"].update(generation=0))
        self.assertIn("does not belong", self.refused("finish")["reason"])

    def test_a_moved_base_is_refused_at_finish(self):
        clone = self.world.base / "other"
        self.world.git(self.world.base, "clone", "-q", str(self.world.remote), str(clone))
        (clone / "new.txt").write_text("x\n")
        self.world.git(clone, "add", "new.txt")
        self.world.git(clone, "commit", "-qm", "moved")
        self.world.git(clone, "push", "-q", "origin", "main")
        self.assertIn("base moved", self.refused("finish")["reason"])

    def test_a_blocking_finding_is_refused_at_finish(self):
        self.edit_state(lambda s: s["review"].update(findings=[dict(FINDING, id="R1-F1", blocking=True)]))
        self.assertIn("blocking", self.refused("finish")["reason"])

    def test_a_secret_in_the_pr_text_writes_no_pr_text(self):
        self.edit_state(lambda s: s.update(title="x " + KEY))
        self.assertIn("rule secret", self.refused("finish")["reason"])
        self.assertFalse((self.world.ticket_dir() / "pr.md").exists())

    def test_a_raised_tier_withdraws_the_pr_text(self):
        self.passes("finish")
        self.passes("raise", "--tier", "2")
        self.assertFalse((self.world.ticket_dir() / "pr.md").exists())
        self.assertFalse((self.world.ticket_dir() / "pr-title.txt").exists())


class BeforeVerify(State):
    stage = "checked"

    def test_verify_needs_a_clean_review(self):
        self.edit_state(lambda s: s.update(phase="verify"))
        self.assertIn("no clean review", self.refused("verify")["reason"])

    def test_the_second_fail_stops_the_ticket_at_once(self):
        def change(state):
            state["expected"]["cases"][1]["lines"] = ["Name: wrong"]
            state["verify_failures"] = 1

        self.edit_state(change)
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.assertIn("FAIL. Stopped for a person.", self.refused("verify")["say"])
        self.assertEqual(self.phase(), "stopped")

    def test_two_failed_verifies_allow_no_third_run(self):
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.edit_state(lambda s: s.update(verify_failures=2))
        self.assertIn("2 times", self.refused("verify")["reason"])
        self.assertEqual(self.phase(), "stopped")
        self.assertFalse((self.world.ticket_dir() / "verify").exists())


class Checks(State):
    stage = "tested"

    def gates_after(self, change):
        self.write_fix()
        change()
        self.built()
        return self.refused("gates")["reason"]

    def test_a_never_read_file_in_a_commit_stops(self):
        reason = self.gates_after(lambda: self.commit_change("keys/server.pem", "not a real key\n"))
        self.assertIn("never-read", reason)

    def test_a_file_that_cannot_be_checked_stops(self):
        reason = self.gates_after(lambda: self.commit_change("tool.lua", "x = 1\n"))
        self.assertIn("could not be checked", reason)
        self.assertEqual(self.phase(), "stopped")

    def test_a_secret_in_a_commit_message_stops(self):
        def change():
            self.world.git(self.world.work, "commit", "-q", "--allow-empty", "-m", "key " + KEY)

        self.assertIn("message", self.gates_after(change))

    def test_a_submodule_stops(self):
        def change():
            sha = self.world.state()["base"]
            (self.world.work / "vendor").mkdir()
            self.world.git(self.world.work, "update-index", "--add", "--cacheinfo", "160000,%s,vendor" % sha)
            self.world.git(self.world.work, "commit", "-qm", "module")

        self.assertIn("submodule", self.gates_after(change))

    def test_a_mapped_test_that_is_skipped_does_not_count(self):
        self.write_fix()
        self.commit_change("test/later.test.js", "require('node:test').test('later', { skip: true }, () => {});\n")
        self.built({"tests": {"AC-1": ["keeps a name with a space"], "AC-2": ["later"]}})
        self.assertIn("later", self.refused("gates")["reason"])

    def test_a_writer_of_two_families_is_named_as_such(self):
        rows = [{"type": "assistant", "message": {"model": name, "content": []}} for name in ("claude-x", "gemini-x")]
        self.world.transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
        self.write_fix()
        self.built()
        self.passes("gates")
        self.plan(self.reply(CLEAN))
        self.passes("review")
        self.passes("verify")
        self.passes("finish")
        self.assertIn("claude-x, gemini-x, family anthropic, google", (self.world.ticket_dir() / "pr.md").read_text())

    def test_a_secret_printed_by_verify_sends_the_code_back(self):
        fixed = self.fixed.replace(
            "if (require.main === module) console.log(format(name));",
            "if (require.main === module) console.log(['AKIA', 'ABCDEFGHIJKLMNOP'].join(''));",
        )
        self.write_fix(fixed)
        self.built()
        self.passes("gates")
        self.plan(self.reply(CLEAN))
        self.passes("review")
        body = self.refused("verify")
        self.assertIn("rule secret", body["reason"])
        self.assertNotIn(KEY, json.dumps(body))
        self.assertEqual(self.phase(), "build")
        self.assertFalse((self.world.ticket_dir() / "verify").exists())


class ExitCode(State):
    world_options = {
        "edit_config": lambda data: data["commands"].update(
            test=NODE_TEST + "; s=$?; [ ! -e flag.txt ] || exit 3; exit $s"
        )
    }
    stage = "tested"

    def test_a_failing_exit_code_at_the_head_is_not_a_pass(self):
        self.write_fix()
        self.commit_change("flag.txt", "x\n")
        self.built()
        self.assertIn("exit 3", self.refused("gates")["reason"])


class MovedName(State):
    world_options = {
        "files": dict(SameName.world_options["files"], **{
            "test/a.test.js": "if (require('../report.js').format('x y') === 'Name: x')"
            " require('node:test').test('works', () => {});\n",
        })
    }
    stage = "tested"

    def test_an_old_test_that_is_gone_is_missed_even_when_another_takes_its_name(self):
        self.write_fix()
        self.commit_change("test/c.test.js", "require('node:test').test('works', () => {});\n")
        self.built()
        self.assertIn("'works'", self.refused("gates")["reason"])


class NoisySetup(State):
    world_options = {"edit_config": lambda data: data["commands"].update(setup="echo boom-reason >&2; exit 1")}
    stage = "ready_for_red"

    def test_a_failed_setup_is_shown_and_saved(self):
        self.write_test()
        reason = self.refused("red", "--file", self.world.file("r.json", self.red_input), code=2)["reason"]
        self.assertIn("boom-reason", reason)
        logs = sorted((self.world.ticket_dir() / "logs").iterdir())
        self.assertIn(str(logs[-1]), reason)
        self.assertIn("boom-reason", logs[-1].read_text())


class ScanRules(WorldTest):
    def started_with(self, scan):
        plugin = self.world.base / "plugin"
        for folder in ("core", "examples"):
            shutil.copytree(str(ROOT / folder), str(plugin / folder), ignore=shutil.ignore_patterns("__pycache__"))
        if scan is not None:
            (plugin / "tools").mkdir()
            (plugin / "tools" / "scan.py").write_text(scan)
        done = subprocess.run(
            [sys.executable, "-I", str(plugin / "core" / "cli.py"), "start", SENTENCE],
            cwd=str(self.world.work), env=self.world.env, capture_output=True,
        )
        shutil.rmtree(str(plugin))
        return done.returncode, json.loads(done.stdout.decode())

    def test_a_missing_or_broken_scanner_refuses(self):
        for scan in (None, "def has_secret(:\n", "x = 1\n", "def has_secret(line):\n    raise ValueError\n"):
            code, body = self.started_with(scan)
            self.assertEqual((code, body["ok"]), (2, False), scan)
            self.assertIn("tools/scan.py", body["reason"], scan)
        self.assertFalse((self.world.work / ".git" / "sdlc").exists() and list((self.world.work / ".git" / "sdlc").glob("*/state.json")))


class Blocked(unittest.TestCase):
    def test_the_output_of_a_blocked_case_is_shown_but_kept_out_of_the_reason(self):
        late = sandbox.Outcome(-9, b"why it hangs\n", b"", True)

        class Box:
            def tree(self, base, commit):
                return None

            def run(self, argv, tree, minutes, stdin=None):
                return late

        cfg = {"program": ["node"], "verify_minutes": 1}
        result = verify._run_case(Box(), cfg, "b", "h", {"criterion": "AC-1", "args": [], "exit": 0, "lines": ["x"]})
        self.assertNotIn("why it hangs", result["why"])
        record = {"criteria": {"AC-1": result}}
        self.assertIn("why it hangs", verify._summary(record))


class ToolRecord(Hardening):
    stage = "approved"

    def test_a_tool_call_in_the_session_file_voids_the_answer(self):
        rows = [{"type": "response_item", "payload": {"type": "function_call"}}]
        self.plan(dict(self.reply(CASES), record=rows))
        self.assertIn("used a tool", self.refused("expected", code=2)["reason"])


class Inside(WorldTest):
    def test_the_repo_stays_closed_inside_a_wider_tool_folder(self):
        if sys.platform != "darwin":
            self.skipTest("the sandbox exists only on macOS")
        cfg = config.parse((self.world.work / ".sdlc" / "config.json").read_bytes())
        repo = Repo(self.world.work)
        (self.world.base / "open.txt").write_text("x\n")
        with sandbox.Box(repo, cfg) as box:
            box.folders.append(str(self.world.base))
            tree = box.tree(repo.head(), repo.head())
            self.assertEqual(box.run(["/bin/cat", str(self.world.base / "open.txt")], tree, 1).code, 0)
            self.assertNotEqual(box.run(["/bin/cat", str(self.world.work / "report.js")], tree, 1).code, 0)


class Small(unittest.TestCase):
    def folder(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        return Path(holder.name).resolve()

    def test_home_is_never_a_tool_folder(self):
        home = self.folder()
        (home / "bin").mkdir()
        (home / "bin" / "tool").write_text("#!/bin/sh\n")
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(home)
        self.addCleanup(os.environ.__setitem__, "HOME", old)
        folders, _, _ = sandbox.tool_roots([str(home / "bin" / "tool")], self.folder())
        self.assertEqual(folders, [])

    def test_a_linked_report_is_not_read(self):
        out = self.folder()
        (out / "other.xml").write_text("<testsuite/>")
        (out / "junit.xml").symlink_to("other.xml")
        self.assertIsNone(build.read_report(out, {"junit": "junit.xml"}))

    def test_approval_after_the_last_push_is_required(self):
        rules = {"required_pull_request_reviews": {"required_approving_review_count": 1}}
        self.assertIn("approval by someone other than the last pusher", github.missing_protection(rules))

    def test_a_test_file_is_part_of_the_name_of_a_case(self):
        data = b'<testsuites><testcase name="a" classname="test" file="/t/tree/test/x.js"/></testsuites>'
        self.assertEqual(junit.parse(data, "/t/tree")[0].key, ((), "test", "a", "test/x.js"))

    def test_tests_below_a_folder_without_an_init_file_are_named_and_not_run(self):
        top = self.folder()
        case = "import unittest\n\nclass %s(unittest.TestCase):\n    def test_%s(self):\n        pass\n"
        for path, name in (("tests/test_a.py", "a"), ("tests/sub/test_b.py", "b"), ("tests/sub/deep/test_c.py", "c")):
            (top / path).parent.mkdir(parents=True, exist_ok=True)
            (top / path).write_text(case % (name.upper(), name))
        for packages, wanted in ((False, ["test_a"]), (True, ["test_a", "test_b", "test_c"])):
            if packages:
                for folder in ("tests", "tests/sub", "tests/sub/deep"):
                    (top / folder / "__init__.py").write_text("")
            out = top / "out.xml"
            done = subprocess.run(
                [sys.executable, str(ROOT / "core" / "runners" / "unittest_junit.py"), "-s", "tests", "-o", str(out)],
                cwd=str(top), check=True, capture_output=True,
            )
            self.assertEqual(sorted(c.name for c in junit.parse(out.read_bytes())), wanted)
            self.assertEqual(b"not run: tests/sub/test_b.py" in done.stderr, not packages)


if __name__ == "__main__":
    unittest.main()
