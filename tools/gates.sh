#!/usr/bin/env bash
set -u
unset CDPATH

give_up() {
  echo "gates: $1"
  echo "gates: fail"
  exit 1
}

git_variables="$(git rev-parse --local-env-vars)" || give_up "git cannot be run"
for name in $git_variables; do
  unset "$name"
done

root="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)" ||
  give_up "the repository folder cannot be found"
cd -- "$root" || give_up "the repository folder cannot be entered"
top="$(git rev-parse --show-toplevel)" || give_up "not a git repository"
[ "$top" -ef "$root" ] || give_up "tools/ is not at the top of the repository"
head="$(git rev-parse --verify --quiet 'HEAD^{commit}')" ||
  give_up "there is no commit to check"

failed=0
problem() {
  echo "gates: $1"
  failed=1
}

run_tests='
import sys
import unittest

suite = unittest.defaultTestLoader.discover(sys.argv[1])
if not suite.countTestCases():
    sys.exit("gates: no tests found")
sys.exit(0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1)
'
python3 -I -B -c "$run_tests" "$root/tests" </dev/null ||
  problem "the tests failed"

git rev-parse --verify --quiet 'refs/remotes/origin/main^{commit}' >/dev/null ||
  problem "origin/main is missing; fetch it first"

python3 -I -B "$root/tools/scan.py" \
  --tree --commits 'refs/remotes/origin/main..HEAD'
status=$?
[ "$status" -eq 0 ] || problem "the scan failed with exit $status"

if ! changes="$(git status --porcelain --untracked-files=all --ignore-submodules=none)"; then
  problem "the state of the tree cannot be read"
elif [ -n "$changes" ]; then
  problem "the tree has uncommitted changes, so the result would not belong to a commit"
fi
[ "$(git rev-parse HEAD)" = "$head" ] || problem "HEAD moved during the run"

[ "$failed" -eq 0 ] || {
  echo "gates: fail"
  exit 1
}
echo "gates: pass $(git rev-parse --short "$head")"
