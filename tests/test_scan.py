import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN = os.path.join(REPO, "tools", "scan.py")
BANNED_VAR = "SDLC_GATE_BANNED_NAMES"
PACKAGE_LIST = "tools/package-files.txt"

NAME = "Zor" + "blat" + "wick"
ACCENTED = "Qu\u1ea3ng " + "Zyxo"
PATTERN = "proj-" + "qz" + r"\d+"
PATTERN_SAMPLE = "PROJ-" + "QZ" + "4471"
IGNORED_NAME = "Commented" + "Out" + "Name"
AUTHOR = "1234+dev@users.noreply.github.com"
OUTSIDER = "someone" + "@" + "mail.invalid"

MIXED = "q7Rm2Xv9Lp4Ns8Tz"


def assign(name, value, op="="):
    return name + op + value


def quoted(value):
    return '"' + value + '"'


def mac_path(user):
    return "/Use" + "rs/" + user + "/work"


def linux_path(user):
    return "/ho" + "me/" + user + "/work"


def windows_path(user):
    return "C:" + "\\Use" + "rs\\" + user + "\\work"


KEY_NAME = "API_" + "KEY"
PASS_NAME = "pass" + "word"
TOKEN_NAME = "auth_" + "token"
SECRET_NAME = "client_" + "secret"

SECRETS = {
    "private key": "-----BEGIN " + "RSA PRIVATE" + " KEY-----",
    "openssh key": "-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----",
    "github classic": "gh" + "p_" + "a1B2c3D4" * 5,
    "github fine": "github" + "_pat_" + "a1B2c3D4_" * 5,
    "gitlab": "gl" + "pat-" + "a1B2c3D4e5" * 2,
    "slack": "xo" + "xb-" + "1234567890-abcdefGHIJkl",
    "openai project": "sk" + "-proj-" + "a1B2c3D4" * 5,
    "openai legacy": "sk" + "-" + "a1B2c3D4" * 6,
    "anthropic": "sk" + "-ant-api03-" + "a1B2c3D4" * 5,
    "google": "AI" + "za" + "a1B2c" * 7,
    "aws": "AK" + "IA" + "ABCD2345EFGH6789",
    "npm": "np" + "m_" + "a1B2c3" * 6,
    "stripe": "sk" + "_live_" + "a1B2c3" * 4,
    "jwt": ".".join(["ey" + "J" + "hbGciOiJI", "ey" + "J" + "zdWIiOiIx", "c2lnbmF0dXJl"]),
    "connection": "postgres" + "://app:" + MIXED + "@db.test/app",
    "env assignment": assign(KEY_NAME, MIXED),
    "env words": assign("DB_" + "PASSWORD", "correcthorse"),
    "yaml password": assign(PASS_NAME, "hunter2abc", ": "),
    "quoted assignment": assign(TOKEN_NAME, quoted(MIXED), " = "),
    "json assignment": assign(quoted("api" + "Token"), quoted("9f8e7d6c5b4a3210"), ": "),
    "yaml assignment": assign(SECRET_NAME, MIXED, ": "),
    "typed assignment": assign(KEY_NAME + ": str", quoted(MIXED), " = "),
    "go assignment": assign("api" + "Key", quoted(MIXED), " := "),
    "password words": assign(PASS_NAME, quoted("sunshine day"), " = "),
}

PLACEHOLDERS = [
    assign(KEY_NAME, "your-key-here"),
    assign(KEY_NAME, "<token>"),
    assign(KEY_NAME, "$NAME"),
    assign(KEY_NAME, "${NAME}"),
    assign(KEY_NAME, ""),
    assign(KEY_NAME, '""'),
    assign(TOKEN_NAME, quoted("<token>"), " = "),
    assign(TOKEN_NAME, quoted("$TOKEN"), " = "),
    assign(TOKEN_NAME, quoted("${{ secrets.TOKEN }}"), ": "),
    assign(PASS_NAME, quoted("changeme"), " = "),
    assign(PASS_NAME, quoted("********"), " = "),
    assign(SECRET_NAME, quoted("xxxxxxxxxxxxxxxx"), ": "),
    assign(PASS_NAME, "str", ": "),
    assign(PASS_NAME, "self.password", " = "),
    assign(PASS_NAME, "self.password2", " = "),
    assign(PASS_NAME, "get_password_v2", " = "),
    assign(TOKEN_NAME, 'os.environ["GH_TOKEN"]', " = "),
    assign("GH_" + "TOKEN", "${{ github.token }}", ": "),
    assign("GH_" + "TOKEN", quoted("$(gh auth token)")),
    assign("cache_" + "key", "f" + quoted("{repo}:{sha}"), " = "),
    assign(TOKEN_NAME, "response.token", " = "),
    assign(TOKEN_NAME, "read_token(path)", " = "),
    assign("sort_" + "key", quoted("created_at"), " = "),
    assign(quoted("primary" + "Key"), quoted("userIdentifier"), ": "),
    assign("sorted(items, " + "key", "str.lower)"),
    "if " + assign(TOKEN_NAME, "expected_value2", " == "),
    assign("max_" + "token", "4096", " = "),
    "postgres" + "://app:<password>@db.test/app",
    "postgres" + "://app:${DB_PASS}@db.test/app",
    "postgres" + "://app@db.test/app",
    "git@github.com:owner/repo.git",
    "risk-assessment-of-the-whole-release-process-and-more",
    "gh" + "p_short",
    "-----BEGIN " + "PUBLIC KEY-----",
]


def clean_env(home):
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GIT_") and name != BANNED_VAR
    }
    env.update(
        HOME=home,
        XDG_CONFIG_HOME=os.path.join(home, ".config"),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    return env


class Sandbox:
    def __init__(self, base):
        self.base = os.path.realpath(base)
        self.root = os.path.join(self.base, "repo with space")
        self.banned = os.path.join(self.base, "banned names.txt")
        home = os.path.join(self.base, "home")
        os.makedirs(self.root)
        os.makedirs(home)
        self.env = clean_env(home)
        self.write_banned(
            ["# " + IGNORED_NAME, "", NAME, ACCENTED, "re:" + PATTERN]
        )
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "dev")
        self.git("config", "user.email", AUTHOR)
        self.listed = []
        self.add_listed("README.md", "sample\n")
        self.base_commit = self.commit("chore: start")

    def git(self, *args, **env):
        done = subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=dict(self.env, **env),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return done.stdout.decode().strip()

    def path(self, name):
        return os.path.join(self.root, name)

    def write(self, name, content):
        full = self.path(name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        encoding = None if isinstance(content, bytes) else "utf-8"
        with open(full, mode, encoding=encoding) as handle:
            handle.write(content)

    def allow(self, *names):
        self.listed = sorted(set(self.listed) | set(names) | {PACKAGE_LIST})
        self.write(PACKAGE_LIST, "".join(name + "\n" for name in self.listed))

    def add_listed(self, name, content):
        self.write(name, content)
        self.allow(name)

    def remove(self, name):
        os.remove(self.path(name))
        self.listed.remove(name)
        self.allow()

    def commit(self, message, **env):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, **env)
        return self.git("rev-parse", "HEAD")

    def write_banned(self, lines):
        with open(self.banned, "w", encoding="utf-8") as handle:
            handle.write("".join(line + "\n" for line in lines))

    def write_outside(self, content, name="body.txt"):
        full = os.path.join(self.base, name)
        with open(full, "wb") as handle:
            handle.write(content.encode() if isinstance(content, str) else content)
        return full


class ScanCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="scan test ")
        self.addCleanup(folder.cleanup)
        self.box = Sandbox(folder.name)
        self.sensitive = [NAME, ACCENTED, PATTERN, PATTERN_SAMPLE, MIXED, OUTSIDER]
        self.sensitive += SECRETS.values()

    def scan(self, *args, banned=True, env=None, cwd=None):
        run_env = dict(self.box.env, **(env or {}))
        if banned:
            run_env.setdefault(BANNED_VAR, self.box.banned)
        done = subprocess.run(
            [sys.executable, "-I", "-B", SCAN, *args],
            cwd=cwd or self.box.root,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        output = (done.stdout + done.stderr).decode("utf-8", "replace")
        for text in self.sensitive:
            self.assertNotIn(text.casefold(), output.casefold())
        self.assertNotIn("Traceback", output)
        return done.returncode, done.stdout.decode("utf-8", "replace").splitlines()

    def assert_clean(self, *args, **options):
        self.assertEqual(self.scan(*args, **options), (0, []))

    def assert_hits(self, hits, *args, **options):
        code, lines = self.scan(*args, **options)
        self.assertEqual((code, sorted(lines)), (1, sorted(hits)))

    def assert_cannot_check(self, *args, **options):
        code, _ = self.scan(*args, **options)
        self.assertEqual(code, 2)

    def text(self, content):
        return ("--text", self.box.write_outside(content))

    def range(self):
        return ("--commits", self.box.base_commit + "..HEAD")

    def short(self, commit):
        return commit[:12]


class BannedNameRule(ScanCase):
    def test_name_in_content_is_found_in_any_case(self):
        self.box.add_listed("notes.md", "fine\nfor " + NAME.upper() + " only\n")
        self.assert_hits(["notes.md:2: banned-name"], "--tree")

    def test_part_of_a_name_passes(self):
        self.box.add_listed("notes.md", "Zorblat works here\n")
        self.assert_clean("--tree")

    def test_commented_list_line_is_not_a_name(self):
        self.box.add_listed("notes.md", IGNORED_NAME + "\n")
        self.assert_clean("--tree")

    def test_regular_expression_entry_matches(self):
        self.assert_hits(["text:1: banned-name"], *self.text(PATTERN_SAMPLE))

    def test_text_the_regular_expression_does_not_match_passes(self):
        self.assert_clean(*self.text("proj-qz-none"))

    def test_decomposed_accents_still_match(self):
        decomposed = "Qua\u0309ng Zyxo"
        self.assert_hits(["text:1: banned-name"], *self.text(decomposed))

    def test_name_in_a_path_is_reported_by_number(self):
        self.box.add_listed("a/" + NAME + ".md", "fine\n")
        self.box.commit("docs: add")
        code, lines = self.scan("--tree")
        self.assertEqual(code, 1)
        self.assertIn("path #2: banned-name", lines)
        self.assertIn("tools/package-files.txt:2: banned-name", lines)

    def test_hits_inside_a_banned_path_do_not_print_the_path(self):
        self.box.add_listed("a-" + NAME + ".md", NAME + "\n")
        _, lines = self.scan("--tree")
        self.assertIn("path #2:1: banned-name", lines)

    def test_name_in_commit_message_author_and_address(self):
        self.box.write("README.md", "changed\n")
        commit = self.box.commit(
            "fix: subject\n\nfor " + NAME,
            GIT_AUTHOR_NAME=NAME,
            GIT_COMMITTER_EMAIL=NAME.lower() + "@users.noreply.github.com",
        )
        short = self.short(commit)
        self.assert_hits(
            [
                f"commit {short} message:3: banned-name",
                f"commit {short} author: banned-name",
                f"commit {short} committer: banned-name",
            ],
            *self.range(),
        )

    def test_name_in_a_history_path_is_reported_by_number(self):
        self.box.add_listed("z-" + NAME + ".md", NAME + "\n")
        commit = self.box.commit("docs: add")
        short = self.short(commit)
        _, lines = self.scan(*self.range())
        self.assertIn(f"commit {short} path #2: banned-name", lines)
        self.assertIn(f"commit {short} path #2:1: banned-name", lines)


class MachinePathRule(ScanCase):
    def test_home_folders_of_three_systems_are_found(self):
        samples = [
            mac_path("jdoe"),
            linux_path("jdoe"),
            windows_path("jdoe"),
            windows_path("jdoe").replace("\\", "\\\\"),
            windows_path("jdoe").replace("\\", "/"),
            "file://" + mac_path("jdoe"),
            "/mnt/c" + mac_path("jdoe"),
        ]
        hits = [f"text:{n}: machine-path" for n in range(1, len(samples) + 1)]
        self.assert_hits(hits, *self.text("\n".join(samples)))

    def test_placeholders_and_other_paths_pass(self):
        samples = [
            mac_path("<name>"),
            linux_path("$USER"),
            windows_path("%USERNAME%"),
            mac_path("username"),
            mac_path("..."),
            "src" + linux_path("index"),
            "https://site.test" + linux_path("index"),
            "/usr/local/bin",
        ]
        self.assert_clean(*self.text("\n".join(samples)))


class SecretRule(ScanCase):
    def test_every_kind_of_secret_is_found(self):
        code, lines = self.scan(*self.text("\n".join(SECRETS.values())))
        found = {line for line in lines}
        missed = [
            kind
            for number, kind in enumerate(SECRETS, 1)
            if f"text:{number}: secret" not in found
        ]
        self.assertEqual((code, missed, len(lines)), (1, [], len(SECRETS)))

    def test_placeholders_and_code_pass(self):
        code, lines = self.scan(*self.text("\n".join(PLACEHOLDERS)))
        flagged = [PLACEHOLDERS[int(line.split(":")[1]) - 1] for line in lines]
        self.assertEqual((code, flagged), (0, []))

    def test_unclosed_quote_after_many_backslashes_finishes(self):
        line = assign(KEY_NAME, '"' + "\\" * 60, " = ")
        self.assert_clean(*self.text(line))

    def test_secret_in_a_path_is_reported_by_number(self):
        self.box.add_listed("x-" + SECRETS["aws"], "fine\n")
        _, lines = self.scan("--tree")
        self.assertIn("path #3: secret", lines)


class KitNameRule(ScanCase):
    skill = "ak" + "-cook"
    product = "Agent" + "Kit"

    def test_kit_names_are_found(self):
        self.box.add_listed("core/flow.py", f"run /{self.skill}\n{self.product}\n")
        self.assert_hits(
            ["core/flow.py:1: kit-name", "core/flow.py:2: kit-name"], "--tree"
        )

    def test_adapter_its_test_and_user_docs_may_name_the_kit(self):
        for name in (
            "core/adapters/agentkit.py",
            "tests/test_adapter_agentkit.py",
            "README.md",
            "docs/setup.md",
        ):
            self.box.add_listed(name, f"{self.skill} {self.product}\n")
        self.assert_clean("--tree")

    def test_words_that_only_contain_the_letters_pass(self):
        self.box.add_listed("notes.md", "peak-load, break-even, agentkit.py\n")
        self.assert_clean("--tree")


class NotListedRule(ScanCase):
    def test_untracked_file_that_is_not_listed_is_found(self):
        self.box.write("stray.txt", "fine\n")
        self.assert_hits(["stray.txt: not-listed"], "--tree")

    def test_listed_file_that_does_not_exist_is_found_by_list_line(self):
        self.box.allow("gone.txt")
        self.assert_hits(["tools/package-files.txt:2: not-listed"], "--tree")

    def test_ignored_file_is_not_published_so_it_passes(self):
        self.box.add_listed(".gitignore", "local.txt\n")
        self.box.write("local.txt", NAME + "\n")
        self.assert_clean("--tree")

    def test_missing_package_list_cannot_be_checked(self):
        os.remove(self.box.path(PACKAGE_LIST))
        self.assert_cannot_check("--tree")

    def test_empty_package_list_cannot_be_checked(self):
        self.box.write(PACKAGE_LIST, "")
        self.assert_cannot_check("--tree")

    def test_list_of_this_repo_is_sorted_and_unique(self):
        with open(os.path.join(REPO, PACKAGE_LIST), encoding="utf-8") as handle:
            listed = handle.read().splitlines()
        self.assertEqual(listed, sorted(set(listed)))


class FileKindRule(ScanCase):
    def test_symlink_is_found_and_its_target_is_checked(self):
        os.symlink(mac_path("jdoe"), self.box.path("link"))
        self.box.allow("link")
        self.assert_hits(["link: file-kind", "link:1: machine-path"], "--tree")
        commit = self.short(self.box.commit("chore: link"))
        self.assert_hits(
            [
                f"commit {commit} link: file-kind",
                f"commit {commit} link:1: machine-path",
            ],
            *self.range(),
        )

    def test_binary_and_non_utf8_files_are_found(self):
        self.box.add_listed("blob.bin", b"a\0b")
        self.box.add_listed("latin.txt", b"caf\xe9\n")
        self.assert_hits(["blob.bin: file-kind", "latin.txt: file-kind"], "--tree")
        commit = self.short(self.box.commit("chore: files"))
        self.assert_hits(
            [
                f"commit {commit} blob.bin: file-kind",
                f"commit {commit} latin.txt: file-kind",
            ],
            *self.range(),
        )

    def test_submodule_is_found(self):
        self.box.git(
            "update-index", "--add", "--cacheinfo",
            f"160000,{self.box.base_commit},sub",
        )
        os.makedirs(self.box.path("sub"))
        self.box.allow("sub")
        self.assert_hits(["sub: file-kind"], "--tree")

    def test_nested_repository_is_found(self):
        os.makedirs(self.box.path("nested"))
        self.box.git("init", "-q", "nested")
        self.box.write("nested/file.txt", "fine\n")
        code, lines = self.scan("--tree")
        self.assertEqual(code, 1)
        self.assertIn("nested/: file-kind", lines)

    def test_executable_utf8_file_passes(self):
        self.box.add_listed("run.sh", "echo caf\u00e9\n")
        os.chmod(self.box.path("run.sh"), 0o755)
        self.box.commit("chore: script")
        self.assert_clean("--tree", *self.range())


class CommitAuthorRule(ScanCase):
    def test_other_addresses_are_found_and_never_printed(self):
        commit = self.short(
            self.box.commit(
                "chore: work",
                GIT_AUTHOR_EMAIL=OUTSIDER,
                GIT_COMMITTER_EMAIL=OUTSIDER,
            )
        )
        self.assert_hits(
            [
                f"commit {commit} author: commit-author",
                f"commit {commit} committer: commit-author",
            ],
            *self.range(),
        )

    def test_web_committer_passes(self):
        self.box.commit("chore: work", GIT_COMMITTER_EMAIL="noreply@github.com")
        self.assert_clean(*self.range())

    def test_web_committer_address_is_not_an_author_address(self):
        commit = self.short(
            self.box.commit("chore: work", GIT_AUTHOR_EMAIL="noreply@github.com")
        )
        self.assert_hits([f"commit {commit} author: commit-author"], *self.range())

    def test_commits_before_the_range_are_not_looked_at(self):
        self.box.base_commit = self.box.commit(
            "chore: old", GIT_AUTHOR_EMAIL=OUTSIDER
        )
        self.box.commit("chore: new")
        self.assert_clean(*self.range())


class AttributionRule(ScanCase):
    lines = [
        "Co-Auth" + "ored-By: Claude <no" + "reply@anthropic.com>",
        "co-auth" + "ored-by: Codex <codex@openai.com>",
        "Co-Auth" + "ored-By: Copilot <1+Copilot@users.noreply.github.com>",
        "\U0001f916 Gener" + "ated with [Claude Code](https://claude.com/claude-code)",
        "Gener" + "ated by ChatGPT",
        "Gener" + "ated with Claude",
        "Co-Auth" + "ored-By: Claude",
        "Claude-Sess" + "ion: https://claude.ai/code/session_abc",
    ]
    human = [
        "Co-Auth" + "ored-By: Claude Dupont <7+cd@users.noreply.github.com>",
        "docs: explain how files generated by Codex are checked",
        "Generated with the release script",
    ]

    def test_attribution_lines_in_a_text_are_found(self):
        hits = [f"text:{n}: attribution" for n in range(1, len(self.lines) + 1)]
        self.assert_hits(hits, *self.text("\n".join(self.lines)))

    def test_attribution_line_in_a_commit_message_is_found(self):
        commit = self.short(self.box.commit("feat: x\n\n" + self.lines[0]))
        self.assert_hits([f"commit {commit} message:3: attribution"], *self.range())

    def test_human_co_author_and_prose_pass(self):
        self.assert_clean(*self.text("\n".join(self.human)))


class History(ScanCase):
    def test_name_removed_by_a_later_commit_is_still_found(self):
        self.box.add_listed("notes.md", NAME + "\n")
        added = self.short(self.box.commit("docs: add"))
        self.box.remove("notes.md")
        self.box.commit("docs: remove")
        self.assert_clean("--tree")
        self.assert_hits(
            [f"commit {added} notes.md:1: banned-name"], *self.range()
        )

    def test_change_made_inside_a_merge_commit_is_found(self):
        self.box.git("checkout", "-q", "-b", "side")
        self.box.add_listed("side.md", "fine\n")
        self.box.commit("docs: side")
        self.box.git("checkout", "-q", "main")
        self.box.git("merge", "-q", "--no-ff", "--no-commit", "side")
        self.box.write("side.md", NAME + "\n")
        merge = self.short(self.box.commit("chore: merge"))
        self.assert_hits([f"commit {merge} side.md:1: banned-name"], *self.range())

    def test_content_already_published_is_not_reported_again_by_a_merge(self):
        self.box.git("checkout", "-q", "-b", "side")
        self.box.git("checkout", "-q", "main")
        self.box.add_listed("old.md", NAME + "\n")
        self.box.base_commit = self.box.commit("docs: published")
        self.box.git("checkout", "-q", "side")
        self.box.write("new.md", "fine\n")
        self.box.commit("docs: mine")
        self.box.git("merge", "-q", "--no-ff", "-m", "chore: merge", "main")
        self.assert_clean(*self.range())

    def test_first_commit_of_a_repository_is_read(self):
        self.box.git("checkout", "-q", "--orphan", "fresh")
        self.box.add_listed("notes.md", NAME + "\n")
        first = self.short(self.box.commit("docs: first"))
        _, lines = self.scan(*self.range())
        self.assertIn(f"commit {first} notes.md:1: banned-name", lines)

    def test_replaced_commit_is_read_as_it_will_be_pushed(self):
        dirty = self.box.commit("docs: " + NAME)
        self.box.git("checkout", "-q", "-b", "other", self.box.base_commit)
        cleaned = self.box.commit("docs: clean")
        self.box.git("checkout", "-q", "main")
        self.box.git("replace", dirty, cleaned)
        self.assert_hits(
            [f"commit {self.short(dirty)} message:1: banned-name"], *self.range()
        )

    def test_empty_range_is_clean(self):
        self.assert_clean(*self.range())


class CannotCheck(ScanCase):
    def test_unset_variable(self):
        self.assert_cannot_check("--tree", banned=False)

    def test_missing_banned_list(self):
        os.remove(self.box.banned)
        self.assert_cannot_check("--tree")

    def test_empty_banned_list(self):
        self.box.write_banned([])
        self.assert_cannot_check("--tree")

    def test_banned_list_with_only_comments(self):
        self.box.write_banned(["# nothing", ""])
        self.assert_cannot_check("--tree")

    def test_bad_regular_expression_is_not_printed(self):
        broken = NAME + "(["
        self.box.write_banned(["re:" + broken])
        self.sensitive.append(broken)
        self.assert_cannot_check("--tree")

    def test_empty_regular_expression(self):
        self.box.write_banned(["re:"])
        self.assert_cannot_check("--tree")

    def test_no_mode(self):
        self.assert_cannot_check()

    def test_unknown_argument_is_not_printed(self):
        self.assert_cannot_check("--" + NAME)

    def test_bad_range(self):
        self.assert_cannot_check("--commits", NAME + "..HEAD")
        self.assert_cannot_check("--commits", "")
        self.assert_cannot_check("--commits=--all")

    def test_missing_text_file(self):
        self.assert_cannot_check("--text", self.box.path(NAME))

    def test_text_that_is_not_utf8(self):
        self.assert_cannot_check(*self.text(b"caf\xe9"))

    def test_folder_without_a_repository(self):
        self.assert_cannot_check("--tree", cwd=self.box.base)

    def test_tracked_file_that_cannot_be_read(self):
        os.remove(self.box.path("README.md"))
        self.assert_cannot_check("--tree")

    def test_cannot_check_wins_over_a_hit(self):
        self.box.write("stray.txt", NAME + "\n")
        code, lines = self.scan("--tree", "--commits", "missing..HEAD")
        self.assertEqual(code, 2)
        self.assertIn("stray.txt:1: banned-name", lines)


class Modes(ScanCase):
    def test_three_modes_combine(self):
        self.box.write("stray.txt", "fine\n")
        self.box.base_commit, base = self.box.base_commit, self.box.base_commit
        self.box.git("commit", "-q", "--allow-empty", "-m", "docs: " + NAME)
        commit = self.short(self.box.git("rev-parse", "HEAD"))
        self.assert_hits(
            [
                "stray.txt: not-listed",
                f"commit {commit} message:1: banned-name",
                "text:1: banned-name",
            ],
            "--tree",
            "--commits",
            base + "..HEAD",
            *self.text(NAME),
        )

    def test_git_environment_of_another_repository_is_ignored(self):
        other = os.path.join(self.box.base, "other")
        shutil.copytree(self.box.root, other)
        self.box.write("stray.txt", "fine\n")
        self.assert_hits(
            ["stray.txt: not-listed"],
            "--tree",
            env={"GIT_DIR": os.path.join(other, ".git"), "GIT_WORK_TREE": other},
        )


if __name__ == "__main__":
    unittest.main()
