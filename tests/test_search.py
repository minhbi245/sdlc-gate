import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import SENTENCE, WorldTest, load_tests

NORMAL_COMMANDS = r"""
git switch -c fix/secrets
go test ./internal/secrets
go build ./...
go vet ./internal/secrets
curl -s -m 2 http://localhost:39999/api/secrets; true
grep -n "/secrets" src/a.js
grep -rn NEEDLE src
rg -n secrets src
rg --files -g '*.js'
find src -name '*.json'
ls
ls -la
ls internal/secrets
git status --short
git diff
git diff HEAD --stat
git log --oneline -- internal/secrets
git add -A
git commit -q --allow-empty -m "fix: load .env and secrets/ later"
git commit -q --allow-empty -m "private/x is not read"
git ls-files
git stash list
git branch fix/private
git checkout -q -b feature/private/x
echo ".env" >> .gitignore
grep -n ".env" .gitignore
echo '*.pem' >> .gitignore && cat .gitignore
test -f .env && echo there
mkdir -p out && cp src/a.js out/a.js
sed -n 1,5p README.md
cat package.json 2>/dev/null; true
node -e "console.log(1)"
node src/a.js
python3 -c 'print("private/x")'
echo secrets
printf '%s\n' private/x
env | grep -c PATH
wc -l src/a.js
git show HEAD --stat
git switch -q -c only
head -3 go.mod | tail -1
jq -n '{}'
rm -f out/a.js
mv README.md R2.md && mv R2.md README.md
date > out/d.txt
cat out/d.txt
for f in src/*.js; do echo $f; done
cat internal/secrets/s.go
grep -n package internal/secrets/s.go
git commit -q --allow-empty -m 'docs: how to git push and gh pr create'
git stash push -q; true
git log --grep 'git push' --oneline
gh pr list; true
gh --version
""".strip().splitlines()
ALSO_LEFT_ALONE = (
    "git push",
    "git push origin HEAD",
    "gh pr create",
)
FILES = (".env", "private/x", "conf/prod.yml", "secrets/a", "internal/secrets/s.go", "src/a.js")
WHAT_IS_PROTECTED = (
    "These layers prevent accidents and are not a lock. Files in never_read, dotenv files and key files are kept out "
    "of what the plugin sends to Codex and closed to your tests and your program. Claude's own reading is held back by "
    "the Read rules in .claude/settings.json. A search over the whole repo or a script can still read such a file. For "
    "git push and gh the lock is GitHub branch protection."
)


def close(data):
    data.update(never_read=["private", "conf/prod.yml", "secrets/**"])


class NormalWork(WorldTest):
    world_options = {"edit_config": close}

    def setUp(self):
        super().setUp()
        self.passes("start", SENTENCE)
        for name in FILES:
            self.world.write(name, "x\n")

    def said(self, tool, **given):
        return self.world.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": given})

    def test_no_normal_command_is_refused_while_a_ticket_is_open(self):
        for command in NORMAL_COMMANDS + list(ALSO_LEFT_ALONE):
            with self.subTest(command):
                self.assertIsNone(self.said("Bash", command=command))

    def test_a_read_of_a_file_is_not_judged_by_the_hook(self):
        for path in ("internal/secrets/s.go", ".env", "private/x"):
            with self.subTest(path):
                self.assertIsNone(self.said("Read", file_path=str(self.world.work / path)))


class Told(WorldTest):
    def test_doctor_says_near_the_top_what_is_protected_and_what_is_not(self):
        lines = self.passes("doctor")["say"].splitlines()
        self.assertEqual(lines[0], WHAT_IS_PROTECTED)


if __name__ == "__main__":
    unittest.main()
