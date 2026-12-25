import itertools
import json
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, load_tests

from core import config, diffs, doctor, guard, sandbox
from core.gitio import clean_env
from core.result import Refused

FIELDS = ("never_read", "risky_paths", "frozen_paths")
ACCENT = unicodedata.normalize("NFC", "\u00e9")
ALPHABET = ("a", "b*", "*" + ACCENT, "*", "**")
PREFIXES = ("", "./", "/", "**/")
ENDINGS = ("", "/", "/*", "/**")
NAMES = ("a", "A", "a2", "xa", "b2", "xb", ACCENT, ACCENT + "2", unicodedata.normalize("NFD", ACCENT))
SEAT_LINES = ("private/**/*", "src/auth/**/*", "**/private/**/*", "private/**/**")
SEAT_NAMES = ("private", "src", "auth", "a.txt")

ADVICE = (
    (("**/private",), "write private, which already means any depth"),
    (("**/db/migrations",), "write the path from the root of the repo, one line for each place"),
    (("src/**/keys", "src/*/keys"), "write keys for any depth, or one line for each path from the root"),
    (("private/**/*", "private/**/**", "private/*/*", "private/*/**"), "write private/** for everything in that folder"),
    (("*/x",), "write x for any depth, or one line for each path from the root"),
    (("*", "**", "./*", "./**"), "name a file or a folder; a line cannot cover the whole repo"),
    (("a**b",), "write one * inside a name"),
    (("private/**/", "private/*/"), "end the line at /** or /*"),
    (("",), "an empty line covers nothing, so remove it"),
    (("/private",), "write ./private for the root of the repo, or private for any depth"),
    ((".", "a/../b", "a/./b", "../a"), "write the path from the root of the repo, without . or .."),
    (("~", "~/a"), "write the path inside the repo, without ~"),
    (("a\\b",), "write / between folders"),
    (("a[0]", "a]"), "write * in place of the brackets"),
    (("{a,b}", "a}"), "write one line for each name"),
    (("a?b",), "write * in place of ?"),
    (("!a",), "a line cannot take files out, so list only what is covered"),
    (("# keys",), "a comment cannot be a line, so remove it"),
    (("a\tb", "a\u200bb", "a\x00"), "remove the control or invisible character"),
    ((" a", "a "), "remove the space at the start or end"),
    (("a//b", "./"), "name a file or a folder, with one / between folders"),
)
NAMED_IN_ADVICE = ("private", "keys", "private/**", "x", "./private")


def generated_lines():
    found = set()
    for count in (1, 2, 3):
        for parts in itertools.product(ALPHABET, repeat=count):
            for prefix, ending in itertools.product(PREFIXES, ENDINGS):
                found.add(prefix + "/".join(parts) + ending)
    return sorted(found)


def all_paths(names, deepest):
    return ["/".join(parts) for count in range(1, deepest + 1) for parts in itertools.product(names, repeat=count)]


def names_near(line):
    found = {"d"}
    for part in line.split("/"):
        if part.strip("*."):
            for stars in ("", "x", "-y.z"):
                name = part.replace("*", stars)
                if name:
                    found.update((name, name + "2", "x" + name, name.upper()))
    return sorted(found)


class Git:
    def __init__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="sdlc-ignore-"))
        subprocess.run(["git", "init", "--quiet", str(self.folder)], env=clean_env(), check=True)

    def close(self):
        shutil.rmtree(str(self.folder), ignore_errors=True)

    def ignored(self, line, paths):
        pattern = "/" + line[2:] if line.startswith("./") else line
        (self.folder / ".git" / "info" / "exclude").write_bytes((pattern + "\n").encode())
        done = subprocess.run(
            ["git", "-c", "core.ignorecase=false", "-c", "core.precomposeunicode=false", "-c",
             "core.excludesFile=/dev/null", "check-ignore", "--no-index", "-z", "--stdin"],
            cwd=str(self.folder), env=clean_env(), capture_output=True,
            input="".join(path + "\0" for path in paths).encode(),
        )
        if done.returncode not in (0, 1):
            raise AssertionError(done.stderr.decode())
        return set(done.stdout.decode().split("\0")) - {""}


def composed(text):
    return unicodedata.normalize("NFC", text)


def folded(text):
    return composed(unicodedata.normalize("NFD", text).casefold())


def why_more(git, line, extra):
    found = {}
    for reason, same in (("accents", composed), ("case", folded)):
        ignored = git.ignored(same(line), sorted({same(path) for path in extra}))
        for path in extra:
            if same(path) in ignored:
                found.setdefault(path, reason)
    return found


def against_git(git, lines, paths_for):
    accepted, refused, missed, unexplained, more = [], [], {}, {}, {}
    for line in lines:
        try:
            guard.meaning(line)
        except guard.BadLine:
            refused.append(line)
            continue
        accepted.append(line)
        paths = paths_for(line)
        ignored = git.ignored(line, paths)
        covered = {path for path in paths if guard.covers(path, (line,))}
        if ignored - covered:
            missed[line] = sorted(ignored - covered)[:3]
        extra = sorted(covered - ignored)
        reasons = why_more(git, line, extra) if extra else {}
        for path in extra:
            if path in reasons:
                more.setdefault(reasons[path], []).append((line, path))
            else:
                unexplained.setdefault(line, []).append(path)
    return accepted, refused, missed, unexplained, more


def parsed(**lists):
    data = json.loads((ROOT / "examples" / "config.node.json").read_text())
    data.update({field: [] for field in FIELDS})
    data["verify"]["data"] = []
    data.update(lists)
    return config.parse(json.dumps(data).encode())


def refusal(field, line):
    try:
        parsed(**{field: [line]})
    except Refused as problem:
        return problem.reason
    return None


class Listed:
    def __init__(self, paths):
        self.entries = [("100644", "blob", "0" * 40, path) for path in paths]

    def files(self, commit):
        return self.entries


class Against(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.git = Git()

    @classmethod
    def tearDownClass(cls):
        cls.git.close()

    def assert_at_least_git(self, lines, paths_for):
        accepted, refused, missed, unexplained, more = against_git(self.git, lines, paths_for)
        self.assertEqual(missed, {}, "git ignores these and the line does not cover them")
        self.assertEqual({k: v[:3] for k, v in unexplained.items()}, {}, "covered for no reason this test knows")
        self.assertLessEqual(set(more), {"case", "accents"})
        return accepted, refused, more

    def test_every_generated_line_is_refused_or_covers_at_least_what_git_ignores(self):
        paths = all_paths(NAMES, 4)
        accepted, refused, more = self.assert_at_least_git(generated_lines(), lambda line: paths)
        self.assertEqual(len(accepted) + len(refused), len(generated_lines()))
        self.assertGreater(len(accepted), 300)
        self.assertEqual(sorted(more), ["accents", "case"])

    def test_the_forms_of_the_review_are_refused_or_cover_what_git_ignores(self):
        paths = all_paths(SEAT_NAMES, 4)
        self.assert_at_least_git(SEAT_LINES, lambda line: paths)

    def test_every_built_in_line_covers_at_least_what_git_ignores(self):
        lines = sorted(set(guard.NEVER_READ + guard.FROZEN))
        accepted, refused, _ = self.assert_at_least_git(lines, lambda line: all_paths(names_near(line), 3))
        self.assertEqual(refused, [])
        self.assertEqual(accepted, lines)


class OneReading(unittest.TestCase):
    def test_the_three_lists_and_each_effect_read_a_generated_line_the_same_way(self):
        paths = all_paths(NAMES, 3)
        listed = Listed(paths)
        for line in generated_lines():
            refusals = [refusal(field, line) for field in FIELDS]
            if refusals[0] is not None:
                for field, reason in zip(FIELDS, refusals):
                    self.assertIn('%s has the line %s, which is refused: ' % (field, json.dumps(line)), reason or "")
                self.assertEqual(len({r.split("which is refused: ")[1] for r in refusals}), 1, line)
                continue
            self.assertEqual(refusals, [None, None, None], line)
            wanted = [path for path in paths if guard.covers(path, (line,))]
            never = parsed(never_read=[line])["never_read"]
            self.assertEqual([p for p in paths if diffs.left_out(p, (), never, {})], wanted, line)
            opened = {entry[3] for entry in sandbox.open_to_tests(listed.files(""), never)}
            self.assertEqual([p for p in paths if p not in opened], wanted, line)
            for field in FIELDS:
                cfg = parsed(**{field: [line]})
                self.assertEqual([p for p in paths if diffs.forbidden(p, cfg)], wanted, (field, line))
                count = doctor._covered(listed, cfg, "")[0]["note"]
                self.assertEqual(count, "covers %d file%s" % (len(wanted), "" if len(wanted) == 1 else "s") if wanted
                                 else "covers no file now", (field, line))


class Advice(unittest.TestCase):
    def test_each_refused_form_names_the_list_the_line_and_what_to_write(self):
        for field in FIELDS:
            for lines, advice in ADVICE:
                for line in lines:
                    expected = "The config at the base commit is not usable: %s has the line %s, which is refused: %s." % (
                        field, json.dumps(line), advice)
                    self.assertEqual(refusal(field, line), expected, (field, line))

    def test_every_line_an_advice_names_is_accepted(self):
        for line in NAMED_IN_ADVICE:
            self.assertTrue(any(line in advice for _, advice in ADVICE), line)
            for field in FIELDS:
                self.assertIsNone(refusal(field, line), line)


if __name__ == "__main__":
    unittest.main()
