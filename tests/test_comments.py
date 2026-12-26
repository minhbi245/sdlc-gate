import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import World

from core import comments, diffs, guard
from core.gitio import Repo


def problems(path, text, new=False):
    found, unknown = comments.check(path, text, set(range(1, text.count("\n") + 2)), new)
    return len(found), unknown


class Comments(unittest.TestCase):
    def test_a_comment_is_found_in_each_language(self):
        cases = {
            "a.py": "x = 1  # why\n",
            "a.js": "const a = 1; // why\n",
            "a.ts": "/* why\n more */\nlet a;\n",
            "a.go": "x := 1 // why\n",
            "a.rs": "/// doc\nfn a() {}\n",
            "a.swift": "let a = 1 /* why */\n",
            "a.kt": "val a = 1 // why\n",
            "a.java": "int a; // why\n",
            "a.c": "int a; /* why */\n",
            "a.sh": "echo hi # why\n",
            "a.yml": "a: 1 # why\n",
            "a.toml": "a = 1 # why\n",
            "a.html": "<p></p><!-- why -->\n",
            "a.css": "a { } /* why */\n",
        }
        for path, text in cases.items():
            self.assertEqual(problems(path, text), (1, False), path)

    def test_text_inside_strings_is_not_a_comment(self):
        cases = {
            "a.py": "x = '# no'\ny = \"\"\"\n# no\n\"\"\"\n",
            "a.js": "const a = 'http://x'; const b = `// ${1} /* no */`; const c = /\\/\\/no/;\n",
            "a.go": "x := `// no`\n",
            "a.rs": "let a = r#\"// no\"#; fn f<'a>(x: &'a str) {} let q = '\"';\n",
            "a.sh": "echo \"# no\" '# no' $# ${#x}\ncat <<EOF\n# no\nEOF\n",
            "a.yml": "a: \"# no\"\nrun: |\n  # no\nb: x#no\n",
            "a.toml": "a = \"\"\"\n# no\n\"\"\"\n",
            "a.html": "<a href='//x'>t</a><script>var u = '//no';</script>\n",
            "a.css": "a { background: url('http://x/*'); }\n",
        }
        for path, text in cases.items():
            self.assertEqual(problems(path, text), (0, False), path)

    def test_an_unmatched_quote_does_not_hide_a_later_comment(self):
        self.assertEqual(problems("a.jsx", "const a = <p>it's</p>; // why\n"), (1, False))
        self.assertEqual(problems("a.jsx", "const a = <A x={1} />; // why\n"), (1, False))

    def test_a_rust_string_may_span_lines(self):
        self.assertEqual(problems("a.rs", "let a = \"one\n// no\n\";\n"), (0, False))

    def test_only_added_lines_count(self):
        found, _ = comments.check("a.py", "# old\nx = 2\n", {2}, False)
        self.assertEqual(found, [])

    def test_shebang_directive_and_license_header_are_allowed(self):
        self.assertEqual(problems("a.sh", "#!/bin/sh\n# shellcheck disable=SC1\necho\n"), (0, False))
        self.assertEqual(problems("a.py", "# SPDX-License-Identifier: MIT\nx = 1  # noqa\n", new=True), (0, False))
        self.assertEqual(problems("a.py", "# Copyright someone\nx = 1\n", new=False), (1, False))

    def test_an_unknown_code_type_is_unchecked_and_data_is_not_code(self):
        self.assertEqual(problems("a.sql", "-- x\n"), (0, True))
        self.assertEqual(problems("notes.md", "<!-- x -->\n"), (0, False))


class DiffPaths(unittest.TestCase):
    def report(self, files):
        world = World()
        self.addCleanup(world.close)
        base = world.git(world.work, "rev-parse", "HEAD")
        for name, body in files.items():
            (world.work / name).write_bytes(body)
        world.git(world.work, "add", "-A")
        world.git(world.work, "commit", "-qm", "add")
        repo = Repo(world.work)
        return diffs.comment_report(repo, base, repo.head())

    def test_a_name_that_git_quotes_is_still_checked(self):
        for name in ('quo"te.js', "back\\slash.js", "tab\there.js", "new\nline.js"):
            problems, unchecked = self.report({name: b"let a; // c\n"})
            self.assertEqual((problems, unchecked), ([name + ":1"], []), name)

    def test_a_code_file_with_a_nul_byte_is_unchecked_not_passed(self):
        self.assertEqual(self.report({"nul.js": b"let a; // c\n\0\n"}), ([], ["nul.js"]))

    def test_a_renamed_file_counts_only_its_new_lines(self):
        world = World(files={"a.js": "// old\nlet a = 1;\nlet b = 2;\nlet c = 3;\n"})
        self.addCleanup(world.close)
        base = world.git(world.work, "rev-parse", "HEAD")
        world.git(world.work, "mv", "a.js", "b.js")
        world.git(world.work, "commit", "-qm", "move")
        self.assertEqual(diffs.comment_report(Repo(world.work), base, "HEAD"), ([], []))

    def test_a_newline_in_a_name_does_not_escape_a_path_rule(self):
        self.assertTrue(guard.matches("src/auth/a\nb.js", ["src/auth/**"]))


class ShellStrings(unittest.TestCase):
    AFTER = "# a new comment\necho done # and another\n"

    def test_a_comment_after_a_text_over_two_lines_with_an_apostrophe_is_found(self):
        scripts = {
            "report.sh": 'usage="usage: report.sh --name TEXT\n  prints one line, doesn\'t trim"\n',
            "double": 'a="it\'s\nhere"\n',
            "single": "a='a \"quote\nit'\"'\"'s here'\n",
            "ansi": "a=$'it\\'s\nhere'\n",
            "here": "cat <<EOF\nit's\n# not one\nEOF\n",
            "substitution": 'a="$(\n  echo "doesn\'t"\n)"\n',
            "nested": 'a="$(printf \'%s\' "$(echo "it\'s\n)")")"\n',
            "case": 'a="$(case $1 in x) echo "it\'s\n" ;; esac)"\n',
            "backticks": 'a="`echo "it\'s\n"`"\n',
            "arithmetic": 'a="$((1 << 2)) it\'s\n"\n',
        }
        for name, text in scripts.items():
            found, unknown = comments.check(name + ".sh", text + self.AFTER, set(range(1, 40)), False)
            first = text.count("\n") + 1
            path = name + ".sh"
            self.assertEqual((found, unknown), (["%s:%d" % (path, first), "%s:%d" % (path, first + 1)], False), name)

    def test_a_line_of_a_text_that_starts_with_a_mark_is_no_comment(self):
        self.assertEqual(problems("a.sh", 'a="\n# inside the text\n"\n'), (0, False))

    def test_a_quote_that_never_ends_is_unchecked(self):
        for text in ('a="x\n# y\n', "a='x\n# y\n", "a=$'x\n# y\n", 'a="$(x\n# y\n', "a=`x\n# y\n"):
            self.assertEqual(problems("a.sh", text), (0, True), text)

    def test_words_and_marks_that_open_nothing_leave_the_script_checked(self):
        for text in ("a=$(echo case)\n", "a=$(grep case f)\n", "echo `ls # in ticks`\n", "x=$((1 << BITS))\n",
                     "a=$(case $1 in\n  x) echo y\nesac)\n"):
            found, unknown = comments.check("a.sh", text + self.AFTER, set(range(1, 40)), False)
            self.assertFalse(unknown, text)
            self.assertIn("a.sh:%d" % (text.count("\n") + 1), found, text)

    def test_a_here_document_opened_inside_a_substitution_that_closes_first_is_unchecked(self):
        self.assertEqual(problems("a.sh", "a=$(cat <<EOF)\nit's\nEOF\n# y\n"), (0, True))

    def test_an_ignore_file_is_not_read_as_a_shell_program(self):
        self.assertEqual(problems(".gitignore", "it's/\n\"x\n# why\nb # part of the name\n"), (1, False))


class Guard(unittest.TestCase):
    def test_built_in_names_apply_without_config_and_ignore_case(self):
        for path in (".env", "a/.ENV.local", "x/id_rsa", "h/.aws/c", ".ssh/c", "k/server.PEM"):
            self.assertTrue(guard.never_read(path), path)
        for path in ("secrets/a", "internal/secrets/s.go"):
            self.assertFalse(guard.never_read(path), path)
        for path in ("package.json", "a/b/Cargo.lock", "test/conftest.py", ".github/workflows/x.yml", "Makefile"):
            self.assertTrue(guard.frozen(path), path)
        self.assertFalse(guard.never_read("src/env.py"))

    def test_a_secret_is_named_by_rule(self):
        self.assertEqual(guard.secret_rule("key " + "AKIA" + "ABCDEFGHIJKLMNOP"), "secret")
        self.assertIsNone(guard.secret_rule("const token = readToken();"))


if __name__ == "__main__":
    unittest.main()
