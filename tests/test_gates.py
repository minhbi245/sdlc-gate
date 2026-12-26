import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_scan import (
    BANNED_VAR,
    NAME,
    OUTSIDER,
    PACKAGE_LIST,
    REPO,
    Sandbox,
    fresh_sandbox,
)

PASSING = """import unittest


class Sample(unittest.TestCase):
    def test_passes(self):
        pass
"""
FAILING = PASSING.replace("pass\n", "self.fail('expected')\n").replace(
    "test_passes", "test_fails"
)


def test_module(body, before=""):
    head = f"import os\nimport unittest\n{before}\n\n"
    return head + "class Sample(unittest.TestCase):\n" + body


PASSES = "    def test_passes(self):\n        pass\n"
FAILS = "    def test_fails(self):\n        self.fail('expected')\n"


def publish(box, commit):
    box.git("update-ref", "refs/remotes/origin/main", commit)


def gate_repository(base):
    box = Sandbox(base)
    programs = os.path.join(box.base, "programs")
    os.makedirs(programs)
    wrapper = os.path.join(programs, "python3")
    with open(wrapper, "w", encoding="utf-8") as handle:
        handle.write(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    os.chmod(wrapper, 0o755)
    for name in ("tools/gates.sh", "tools/scan.py"):
        os.makedirs(box.path("tools"), exist_ok=True)
        shutil.copy(os.path.join(REPO, name), box.path(name))
        box.allow(name)
    box.add_listed("tests/test_sample.py", PASSING)
    publish(box, box.commit("chore: tools"))
    return box


class GatesCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gates test ")
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.build(folder.name)

    def build(self, base):
        self.box = fresh_sandbox(base, gate_repository)
        programs = os.path.join(self.box.base, "programs")
        self.box.env["PATH"] = programs + os.pathsep + self.box.env["PATH"]

    def gates(self, root=None, cwd=None, env=None, banned=True):
        root = root or self.box.root
        run_env = dict(self.box.env, **(env or {}))
        if banned:
            run_env.setdefault(BANNED_VAR, self.box.banned)
        done = subprocess.run(
            ["bash", os.path.join(root, "tools", "gates.sh")],
            cwd=cwd or root,
            env=run_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        output = done.stdout.decode("utf-8", "replace")
        self.assertNotIn(NAME.casefold(), output.casefold())
        self.assertNotIn(OUTSIDER, output)
        return done.returncode, output

    def assert_pass(self, **options):
        code, output = self.gates(**options)
        root = options.get("root") or self.box.root
        head = subprocess.run(
            ["git", "-C", root, "rev-parse", "--short", "HEAD"],
            env=self.box.env,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.decode().strip()
        self.assertEqual(
            (code, output.splitlines()[-1]), (0, f"gates: pass {head}"), output
        )
        return output

    def assert_fail(self, **options):
        code, output = self.gates(**options)
        self.assertNotEqual(code, 0, output)
        self.assertEqual(output.splitlines()[-1], "gates: fail", output)
        return output


class Gates(GatesCase):
    def commit_tests(self, content, name="tests/test_sample.py"):
        self.box.add_listed(name, content)
        self.box.commit("test: change")

    def test_test_file_the_run_does_not_load_fails(self):
        self.commit_tests(test_module(FAILS), "tests/unit/test_nested.py")
        self.assertIn("not loaded", self.assert_fail())

    def test_test_file_git_does_not_track_fails(self):
        self.box.write(".git/info/exclude", "test_local.py\n")
        self.box.write("tests/test_local.py", test_module(PASSES))
        self.assertIn("not tracked", self.assert_fail())

    def test_run_that_exits_inside_a_test_fails(self):
        leaves = "    def test_a_leaves(self):\n        os._exit(0)\n"
        self.commit_tests(test_module(leaves + FAILS))
        self.assertIn("ended early", self.assert_fail())

    def test_exit_while_a_class_is_set_up_fails(self):
        leaves = (
            "    @classmethod\n    def setUpClass(cls):\n"
            "        raise SystemExit(0)\n\n"
        )
        self.commit_tests(test_module(leaves + FAILS))
        self.assertIn("ended early", self.assert_fail())

    def test_exit_while_tests_are_loaded_fails(self):
        leaves = "\ndef load_tests(*arguments):\n    raise SystemExit(0)\n"
        self.commit_tests(test_module(FAILS, leaves))
        self.assertIn("ended early", self.assert_fail())

    def test_exit_handler_cannot_turn_a_failed_run_into_a_pass(self):
        leaves = "import atexit\natexit.register(lambda: os._exit(0))\n"
        self.commit_tests(test_module(FAILS, leaves))
        self.assert_fail()

    def test_gate_message_starts_on_its_own_line_after_a_hit(self):
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("docs: add")
        lines = self.assert_fail().splitlines()
        self.assertIn("gates: the scan failed with exit 1", lines)

    def test_only_skipped_tests_fail(self):
        self.commit_tests(test_module("    @unittest.skip('later')\n" + PASSES))
        self.assertIn("no test passed", self.assert_fail())

    def test_index_that_hides_a_replaced_scan_fails(self):
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag):
                self.box.git("update-index", "--" + flag, "tools/scan.py")
                self.box.write("tools/scan.py", "raise SystemExit(0)\n")
                self.assertIn("hides changes", self.assert_fail())
                self.box.git("update-index", "--no-" + flag, "tools/scan.py")
                self.box.git("checkout", "-q", "--", "tools/scan.py")

    def test_file_watcher_that_reports_nothing_does_not_hide_a_change(self):
        hook = os.path.join(self.box.base, "watcher")
        with open(hook, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nprintf 'token\\0'\n")
        os.chmod(hook, 0o755)
        self.box.git("update-index", "--refresh")
        self.box.git("config", "core.fsmonitor", shlex.quote(hook))
        self.box.git("status", "--porcelain")
        self.box.write("README.md", "edited\n")
        self.assertEqual(self.box.git("status", "--porcelain"), "")
        self.assertIn("uncommitted changes", self.assert_fail())

    def test_replaced_commit_does_not_hide_a_staged_scan(self):
        self.box.write("README.md", NAME + "\n")
        leak = self.box.commit("docs: leak")
        self.box.write("tools/scan.py", "raise SystemExit(0)\n")
        self.box.git("add", "tools/scan.py")
        cover = self.box.git(
            "commit-tree", self.box.git("write-tree"), "-p", leak + "^", "-m", "x"
        )
        self.box.git("replace", leak, cover)
        self.assert_fail()

    def gates_with_function(self, definition, name):
        done = subprocess.run(
            ["bash", "-c", f"{definition}; export -f {name}; bash tools/gates.sh"],
            cwd=self.box.root,
            env=dict(self.box.env, **{BANNED_VAR: self.box.banned}),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout.decode().splitlines()[-1], "gates: fail")

    def test_exported_python_function_does_not_replace_python(self):
        self.commit_tests(test_module(FAILS))
        self.gates_with_function("python3() { return 0; }", "python3")

    def test_exported_git_function_does_not_replace_git(self):
        self.box.write("README.md", "edited\n")
        self.gates_with_function(
            'git() { case "$*" in *status*) ;; *) command git "$@";; esac; }', "git"
        )

    def test_folders_above_the_repository_are_not_printed(self):
        self.build(os.path.join(self.folder, NAME + " home"))
        self.commit_tests(test_module(FAILS))
        output = self.assert_fail()
        self.assertIn('File "./tests/test_sample.py"', output)
        self.assertNotIn(self.folder, output)

    def test_hit_path_that_resembles_a_folder_above_is_printed_whole(self):
        top = self.box.root.split(os.sep)[1]
        name = f"a/{top}/notes.md"
        self.box.add_listed(name, NAME + "\n")
        self.box.commit("docs: add")
        self.assertIn(f"{name}:1: banned-name", self.assert_fail())

    def test_branch_name_is_checked(self):
        self.box.git("checkout", "-q", "-b", "topic/" + NAME.lower())
        self.assertIn("branch: banned-name", self.assert_fail())

    def test_commit_made_during_the_run_fails(self):
        commits = (
            "    def test_commits(self):\n"
            "        os.system('git commit -q --allow-empty -m later')\n"
        )
        self.commit_tests(test_module(commits))
        self.assertIn("HEAD moved", self.assert_fail())

    def test_modules_on_pythonpath_are_not_used(self):
        planted = os.path.join(self.box.base, "planted")
        os.makedirs(planted)
        with open(os.path.join(planted, "argparse.py"), "w") as handle:
            handle.write("raise SystemExit(0)\n")
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("docs: add")
        self.assertIn("banned-name", self.assert_fail(env={"PYTHONPATH": planted}))

    def test_clean_repository_passes(self):
        self.box.add_listed("notes.md", "fine\n")
        self.box.commit("docs: notes")
        self.assertIn("Ran 1 test", self.assert_pass())

    def test_failing_test_fails_and_the_scan_still_runs(self):
        self.box.add_listed("tests/test_sample.py", FAILING)
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("test: break")
        output = self.assert_fail()
        self.assertIn("test_fails", output)
        self.assertIn("notes.md:1: banned-name", output)

    def test_test_module_that_exits_on_import_fails(self):
        self.box.add_listed("tests/test_sample.py", "raise SystemExit(0)\n")
        self.box.commit("test: exit")
        self.assert_fail()

    def test_zero_tests_fails(self):
        self.box.remove("tests/test_sample.py")
        self.box.add_listed("tests/notes.txt", "nothing\n")
        self.box.commit("test: none")
        self.assertIn("no tests found", self.assert_fail())

    def test_missing_tests_folder_fails(self):
        self.box.remove("tests/test_sample.py")
        self.box.commit("test: none")
        self.assert_fail()

    def test_modified_file_fails_with_the_reason(self):
        self.box.write("README.md", "edited\n")
        self.assertIn("uncommitted changes", self.assert_fail())

    def test_untracked_file_fails_with_the_reason(self):
        self.box.add_listed("notes.md", "fine\n")
        self.box.git("config", "status.showUntrackedFiles", "no")
        self.assertIn("uncommitted changes", self.assert_fail())

    def test_test_that_changes_the_tree_fails(self):
        writes = PASSING.replace(
            "        pass\n",
            "        open(__file__ + '.left', 'w').close()\n",
        )
        self.box.add_listed("tests/test_sample.py", writes)
        self.box.commit("test: leaves a file")
        self.assertIn("uncommitted changes", self.assert_fail())

    def test_hit_in_history_fails(self):
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("docs: add")
        self.box.remove("notes.md")
        self.box.commit("docs: remove")
        self.assertIn("banned-name", self.assert_fail())

    def test_wrong_author_address_in_range_fails(self):
        self.box.commit("chore: work", GIT_AUTHOR_EMAIL=OUTSIDER)
        self.assertIn("commit-author", self.assert_fail())

    def test_unset_variable_fails(self):
        self.assert_fail(banned=False)

    def test_missing_banned_list_fails(self):
        os.remove(self.box.banned)
        self.assert_fail()

    def test_empty_banned_list_fails(self):
        self.box.write_banned([])
        self.assert_fail()

    def test_missing_package_list_fails(self):
        os.remove(self.box.path(PACKAGE_LIST))
        self.box.commit("chore: drop list")
        self.assert_fail()

    def test_missing_origin_main_fails(self):
        self.box.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertIn("origin/main is missing", self.assert_fail())

    def test_local_branch_named_like_the_remote_does_not_hide_history(self):
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("docs: add")
        self.box.remove("notes.md")
        self.box.commit("docs: remove")
        self.box.git("branch", "origin/main", "HEAD")
        self.assertIn("banned-name", self.assert_fail())

    def test_works_from_another_folder(self):
        self.assert_pass(cwd=self.box.base)

    def test_works_in_a_linked_worktree(self):
        linked = os.path.join(self.box.base, "linked tree")
        self.box.git("worktree", "add", "-q", "-b", "topic", linked)
        self.box.write("stray.txt", "only in the main checkout\n")
        self.assert_pass(root=linked)
        self.assert_fail()

    def test_git_environment_of_another_repository_is_ignored(self):
        other = os.path.join(self.box.base, "other")
        subprocess.run(
            ["git", "init", "-q", other], env=self.box.env, check=True
        )
        self.assert_pass(
            env={
                "GIT_DIR": os.path.join(other, ".git"),
                "GIT_WORK_TREE": other,
                "GIT_INDEX_FILE": os.path.join(other, "index"),
            }
        )


if __name__ == "__main__":
    unittest.main()
