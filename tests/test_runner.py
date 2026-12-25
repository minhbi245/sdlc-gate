import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as tree
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, load_tests
from tests.test_e2e import CASES, Flow, PythonRun

RUNNER = ROOT / "core" / "runners" / "unittest_junit.py"
PASSING = "import unittest\n\n\nclass Ok(unittest.TestCase):\n    def test_%s(self):\n        self.assertEqual(1, 1)\n"
FAILING = "import unittest\n\n\nclass Sample(unittest.TestCase):\n    def test_is_red(self):\n        self.assertEqual(1, 2)\n"
BROKEN = "def broken(:\n"


class Runner(unittest.TestCase):
    def run_runner(self, files, start="tests"):
        folder = Path(tempfile.mkdtemp(prefix="sdlc-runner-")).resolve()
        self.addCleanup(shutil.rmtree, str(folder), True)
        for path, text in files.items():
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        report = folder / "junit.xml"
        done = subprocess.run(
            [sys.executable, "-B", str(RUNNER), "-s", start, "-o", str(report)], cwd=str(folder), capture_output=True
        )
        names = [case.get("name") for case in tree.parse(str(report)).getroot().iter("testcase")]
        return done.returncode, done.stderr.decode(), sorted(names)

    def not_run(self, path, folder=None):
        where = "its folder" if folder is None else "the folder %s" % folder
        return "not run: %s: %s has no __init__.py" % (path, where)

    def test_a_fixture_that_fails_is_named_and_left_out(self):
        code, said, names = self.run_runner(
            {"tests/test_a.py": PASSING % "top", "tests/fixtures/test_sample.py": FAILING}
        )
        self.assertEqual((code, names), (0, ["test_top"]))
        self.assertIn(self.not_run("tests/fixtures/test_sample.py"), said)

    def test_a_fixture_that_does_not_parse_is_named_and_left_out(self):
        code, said, names = self.run_runner(
            {"tests/test_a.py": PASSING % "top", "tests/fixtures/test_sample.py": BROKEN}
        )
        self.assertEqual((code, names), (0, ["test_top"]))
        self.assertIn(self.not_run("tests/fixtures/test_sample.py"), said)

    def test_a_package_and_the_top_folder_are_run_as_unittest_runs_them(self):
        code, said, names = self.run_runner(
            {
                "tests/test_a.py": PASSING % "top",
                "tests/unit/__init__.py": "",
                "tests/unit/test_b.py": PASSING % "packaged",
                "tests/plain/deep/__init__.py": "",
                "tests/plain/deep/test_c.py": FAILING,
                "tests/plain/helper.py": BROKEN,
            }
        )
        self.assertEqual((code, names), (0, ["test_packaged", "test_top"]))
        self.assertIn(self.not_run("tests/plain/deep/test_c.py", "tests/plain"), said)
        self.assertNotIn("helper.py", said)

    def test_installed_packages_and_hidden_folders_are_not_listed(self):
        code, said, names = self.run_runner(
            {
                "test_a.py": PASSING % "top",
                "venv/lib/python3/site-packages/pkg/test_x.py": FAILING,
                ".tox/test_y.py": FAILING,
                "node_modules/pkg/test_z.py": FAILING,
            },
            start=".",
        )
        self.assertEqual((code, names), (0, ["test_top"]))
        self.assertNotIn("not run:", said)

    def test_with_every_test_in_such_a_folder_no_test_runs_and_that_is_not_a_pass(self):
        code, said, names = self.run_runner({"tests/unit/test_b.py": PASSING % "hidden"})
        self.assertEqual(names, [])
        self.assertNotEqual(code, 0)
        self.assertIn(self.not_run("tests/unit/test_b.py"), said)


class OnlyUnpackaged(Flow):
    world_options = {
        "config": "python",
        "files": {"report.py": PythonRun.world_options["files"]["report.py"], "tests/notes.txt": "x\n"},
    }
    program = "report.py"
    test_file = "tests/unit/test_name.py"
    new_test = PythonRun.new_test
    red_input = {"file": "tests/unit/test_name.py", "tests": [{"name": "test_keeps_a_space", "criteria": ["AC-1"]}]}

    def test_the_refusal_of_red_names_the_cause(self):
        self.world.plan_codex([self.reply(CASES)])
        self.to_red()
        self.write_test()
        reason = self.refused("red", "--file", self.world.file("red.json", self.red_input))["reason"]
        self.assertIn("No test ran", reason)
        self.assertIn("not run: tests/unit/test_name.py: its folder has no __init__.py", reason)


if __name__ == "__main__":
    unittest.main()
