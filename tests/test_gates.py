import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_scan import BANNED_VAR, NAME, OUTSIDER, PACKAGE_LIST, REPO, Sandbox

PASSING = """import unittest


class Sample(unittest.TestCase):
    def test_passes(self):
        pass
"""
FAILING = PASSING.replace("pass\n", "self.fail('expected')\n").replace(
    "test_passes", "test_fails"
)


class GatesCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gates test ")
        self.addCleanup(folder.cleanup)
        self.box = Sandbox(folder.name)
        programs = os.path.join(self.box.base, "programs")
        os.makedirs(programs)
        wrapper = os.path.join(programs, "python3")
        with open(wrapper, "w", encoding="utf-8") as handle:
            handle.write(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        os.chmod(wrapper, 0o755)
        self.box.env["PATH"] = programs + os.pathsep + self.box.env["PATH"]
        for name in ("tools/gates.sh", "tools/scan.py"):
            os.makedirs(self.box.path("tools"), exist_ok=True)
            shutil.copy(os.path.join(REPO, name), self.box.path(name))
            self.box.allow(name)
        self.box.add_listed("tests/test_sample.py", PASSING)
        self.publish(self.box.commit("chore: tools"))

    def publish(self, commit):
        self.box.git("update-ref", "refs/remotes/origin/main", commit)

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
