#!/usr/bin/env bash
set -u
unset CDPATH

give_up() {
  echo "gates: $1"
  echo "gates: fail"
  exit 1
}

git_variables="$(command git rev-parse --local-env-vars)" || give_up "git cannot be run"
for name in $git_variables; do
  unset "$name"
done
export GIT_NO_REPLACE_OBJECTS=1

root="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)" ||
  give_up "the repository folder cannot be found"
cd -- "$root" || give_up "the repository folder cannot be entered"
top="$(command git rev-parse --show-toplevel 2>/dev/null)" || give_up "not a git repository"
[ "$top" -ef "$root" ] || give_up "tools/ is not at the top of the repository"
head="$(command git rev-parse --verify --quiet 'HEAD^{commit}')" ||
  give_up "there is no commit to check"

failed=0
problem() {
  echo "gates: $1"
  failed=1
}

hide_folders='
import os
import re
import subprocess
import sys

root, marker, command = sys.argv[1], sys.argv[2], sys.argv[3:]
done = subprocess.run(
    command,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
)
lines = done.stdout.decode("utf-8", "backslashreplace").split("\n")
text = "\n".join(line for line in lines if not marker or line != marker)
if text and not text.endswith("\n"):
    text += "\n"
folders = [(root, ".")]
parent = os.path.dirname(root)
while parent != os.path.dirname(parent):
    folders.append((parent, ".."))
    parent = os.path.dirname(parent)
folders.append((os.path.expanduser("~"), "~"))
for folder, stand_in in folders:
    if len(folder) > 1:
        pattern = r"(?<![\w.~-])" + re.escape(folder) + r"(?![\w.-])"
        text = re.sub(pattern, stand_in, text)
sys.stdout.write(text)
if marker and marker not in lines:
    if done.returncode == 0:
        print("gates: the test run ended early")
    sys.exit(1)
sys.exit(done.returncode if done.returncode >= 0 else 1)
'

run_tests='
import fnmatch
import os
import subprocess
import sys
import unittest

root, marker = os.path.realpath(sys.argv[1]), sys.argv[2]
del sys.argv[1:]
loaded = set()


def is_test_file(path):
    return fnmatch.fnmatchcase(os.path.basename(path), "test*.py")


class Loader(unittest.TestLoader):
    def loadTestsFromModule(self, module, *arguments, **options):
        path = os.path.relpath(os.path.realpath(module.__file__), root)
        if is_test_file(path):
            loaded.add(path)
        return super().loadTestsFromModule(module, *arguments, **options)


class Result(unittest.TextTestResult):
    passed = 0

    def addSuccess(self, test):
        self.passed += 1
        super().addSuccess(test)


def run():
    suite = Loader().discover(os.path.join(root, "tests"))
    if not suite.countTestCases():
        return ["no tests found"]
    result = unittest.TextTestRunner(resultclass=Result).run(suite)
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, stdout=subprocess.PIPE, check=True
    ).stdout
    tracked = {name for name in os.fsdecode(listing).split("\0") if is_test_file(name)}
    problems = []
    if not result.wasSuccessful():
        problems.append("a test did not pass")
    if not result.passed:
        problems.append("no test passed")
    if tracked - loaded:
        problems.append(f"tracked test files not loaded: {len(tracked - loaded)}")
    if loaded - tracked:
        problems.append(f"loaded test files not tracked: {len(loaded - tracked)}")
    return problems


problems = run()
for problem in problems:
    print(f"gates: {problem}", file=sys.stderr)
if not problems:
    print(f"\n{marker}", file=sys.stderr, flush=True)
sys.exit(1 if problems else 0)
'

marker="tests-finished-$$-$RANDOM$RANDOM$RANDOM"
command python3 -I -B -c "$hide_folders" "$root" "$marker" \
  python3 -I -B -c "$run_tests" "$root" "$marker" ||
  problem "the tests failed"

command git rev-parse --verify --quiet 'refs/remotes/origin/main^{commit}' >/dev/null ||
  problem "origin/main is missing; fetch it first"

command python3 -I -B -c "$hide_folders" "$root" "" \
  python3 -I -B "$root/tools/scan.py" \
  --tree --branch --commits 'refs/remotes/origin/main..HEAD'
status=$?
[ "$status" -eq 0 ] || problem "the scan failed with exit $status"

if ! index="$(command git -c core.fsmonitor=false ls-files -v 2>/dev/null)"; then
  problem "the index cannot be read"
elif printf '%s\n' "$index" | grep -qv '^H '; then
  problem "the index hides changes from git status (assume-unchanged, skip-worktree or a conflict)"
fi
if ! changes="$(command git -c core.fsmonitor=false -c core.untrackedCache=false \
  status --porcelain --untracked-files=all --ignore-submodules=none 2>/dev/null)"; then
  problem "the state of the tree cannot be read"
elif [ -n "$changes" ]; then
  problem "the tree has uncommitted changes, so the result would not belong to a commit"
fi
[ "$(command git rev-parse HEAD)" = "$head" ] || problem "HEAD moved during the run"

[ "$failed" -eq 0 ] || {
  echo "gates: fail"
  exit 1
}
echo "gates: pass $(command git rev-parse --short "$head")"
