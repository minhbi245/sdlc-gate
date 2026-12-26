import atexit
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
TWO_WORDS = ["Acme", "Gizmos"]

MIXED = "q7Rm2Xv9Lp4Ns8Tz"
LOGIN_VALUE = "Hunter2x9" + "Qp7"
ZERO_TAILS = [
    "MySecret-" + "0000",
    "a1b2c3d4-e5f6-a7b8-c9d0-" + "0" * 12,
    "k9Lm2Np4-" + "0000",
    "sk" + "-proj-a1B2c3D4-" + "0" * 14,
]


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


def vendor(*parts, body="a1B2c3D4", times=5):
    return "".join(parts) + body * times


JWT = ".".join(["ey" + "J" + "hbGciOiJI", "ey" + "J" + "zdWIiOiIx", "c2lnbmF0dXJl"])
LOWER_KEY = "api_" + "key"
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
    "jwt": JWT,
    "github stateless": "gh" + "s_123456_" + JWT,
    "github stateless cut": "gh" + "s_123456_" + "ey" + "J" + "a1B2c3D4" * 4,
    **{f"github {c}": vendor("gh", c, "_") for c in "ousr"},
    **{f"gitlab {c}": vendor("gl", c, "-", times=3) for c in ("dt", "rt", "ptt")},
    **{f"slack {c}": vendor("xo", "x", c, "-", times=2) for c in "abcdeoprs"},
    "slack app": vendor("xap", "p-1-", times=4),
    "slack hook": vendor(
        "https://hooks.sl", "ack.com/services/T0A1B2C3/B0D4E5F6/", times=3
    ),
    **{
        f"openai {c}": vendor("s", "k-", c, "-")
        for c in ("svcacct", "admin", "None")
    },
    "google oauth": "GOC" + "SPX-" + ("a1B2c3D" * 4),
    "google access": vendor("ya", "29.", times=3),
    "aws session": "AS" + "IA" + "ABCD2345EFGH6789",
    **{
        f"stripe {a} {b}": vendor(a, "_", b, "_", times=3)
        for a, b in (("rk", "live"), ("sk", "test"), ("rk", "test"))
    },
    "webhook": vendor("whs", "ec_", times=4),
    "word and hex": assign(KEY_NAME, quoted("shp" + "at_" + "f0a1" * 8), " = "),
    "prefixed yaml": assign(LOWER_KEY, "prod-" + "abc123def456ghi", ": "),
    "escaped json": 'curl -d "{\\"' + LOWER_KEY + '\\": \\"' + MIXED + '\\"}"',
    "call default": "os.getenv(" + quoted(KEY_NAME) + ", " + quoted(MIXED) + ")",
    "uuid": assign(LOWER_KEY, quoted("a1b2c3d4-e5f6-a7b8-c9d0-e1f2a3b4c5d6"), " = "),
    "underscored": assign(SECRET_NAME, quoted("s3cr3t_k3y_v1_f9a8b7c6"), " = "),
    "bracketed key": assign(LOWER_KEY, quoted("Ab(cdEf)gh"), " = "),
    "bracketed password": assign(PASS_NAME, quoted("MyP@ss(123)"), ": "),
    "cased letters": assign(KEY_NAME, quoted("AbCdEfGhIjKlMnOpQrStUvWx"), " = "),
    "prod url": "postgres" + "://app:my-prod-s3cr3t-99@db.prod/app",
    "ellipsis url": "postgres" + "://app:p4ss...9999@db.prod/app",
    "bearer": "Authori" + "zation: Bea" + "rer " + MIXED + "3Wk5Yn",
    "long bare key": assign("k" + "ey", MIXED + "ab12", ": "),
    "login after grant type": "{"
    + assign(quoted("grant_type"), quoted(PASS_NAME), ": ")
    + ", "
    + assign(quoted(PASS_NAME), quoted(LOGIN_VALUE), ": ")
    + "}",
    "login after token user": "{"
    + assign(quoted("username"), quoted("x-access-" + "token"), ": ")
    + ", "
    + assign(quoted(PASS_NAME), quoted(LOGIN_VALUE), ": ")
    + "}",
    "get default": "settings.get(" + quoted(LOWER_KEY) + ", " + quoted(MIXED) + ")",
    "zero tail password": assign("DB_" + "PASSWORD", ZERO_TAILS[0]),
    "zero tail id": assign(LOWER_KEY, quoted(ZERO_TAILS[1]), " = "),
    "zero tail url": "postgres" + "://app:" + ZERO_TAILS[2] + "@db.prod/app",
    "zero tail token": ZERO_TAILS[3],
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
    assign("SSH_" + "KEY", "$HOME/.ssh/id_ed25519"),
    assign("K" + "EY", quoted("$dir/server.pem")),
    "{" + assign(quoted("k" + "ey"), quoted("ctrl+shift+p"), ": ") + "}",
    assign("k" + "ey", "v2-deps-20", ": "),
    assign("POSTGRES_" + "PASSWORD", "postgres"),
    "postgres" + "://postgres:postgres@localhost:5432/app",
    "postgres" + "://admin:admin@127.0.0.1/app",
    assign("GH_" + "TOKEN", "gh" + "p_" + "x" * 36),
    "gh" + "p_" + "0" * 36,
    assign("OPENAI_API_" + "KEY", "sk-" + "x" * 16),
    assign(KEY_NAME, "test-key"),
    assign(KEY_NAME, "fake-abc123def456"),
    assign(KEY_NAME, "example-abc123def456"),
    assign(KEY_NAME, "sk-ant-..."),
    assign("cache_" + "key", quoted("item-12345"), " = "),
    "dict(" + assign("k" + "ey", quoted("utf-8-sig")) + ")",
    assign("PRIMARY_" + "KEY", "username"),
    assign(PASS_NAME, quoted("Must be at least 8 characters"), " = "),
    "Shortcut " + assign("hot" + "key", "Ctrl+Alt+2", ": "),
    "ASIAN" + "DEVELOPMENTBANK",
    assign("sort_" + "key", quoted("core.state.v1"), " = "),
    "Authori" + "zation: Bea" + "rer <token>",
    "Authori" + "zation: Bea" + "rer $TOKEN",
    "helper(" + quoted("DB_") + " + " + quoted("PASS" + "WORD")
    + ", " + quoted("correcthorse") + ")",
    "required = [" + ", ".join(map(quoted, ["username", PASS_NAME, "remember_me"])) + "]",
    "REQUIRED = [" + ", ".join(map(quoted, [PASS_NAME, "username"])) + "]",
    "REDACT = {" + ", ".join(map(quoted, [PASS_NAME, "authorization", "cookie"])) + "}",
    "FIELDS = (" + ", ".join(map(quoted, [PASS_NAME, "passphrase"])) + ")",
    "errors.add(" + quoted(PASS_NAME) + ", " + quoted("Invalid credentials") + ")",
    assign("k" + "ey", "hashlib.sha256(data).hexdigest()", " = "),
    "items.sort(" + assign("k" + "ey", "operator.itemgetter(0))"),
    assign("ANTHROPIC_API_" + "KEY", "sk" + "-ant-api03-" + "xxxx"),
    assign("GITHUB_" + "TOKEN", "gh" + "p_" + "XXXX"),
    assign("AWS_SECRET_ACCESS_" + "KEY", "AK" + "IA" + "0" * 16),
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
        self.locate(base)
        os.makedirs(self.root)
        os.makedirs(self.env["HOME"])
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

    def locate(self, base):
        self.base = os.path.realpath(base)
        self.root = os.path.join(self.base, "repo with space")
        self.banned = os.path.join(self.base, "banned names.txt")
        self.env = clean_env(os.path.join(self.base, "home"))

    def copy_to(self, base):
        shutil.copytree(self.base, base, dirs_exist_ok=True, symlinks=True)
        copy = type(self).__new__(type(self))
        copy.locate(base)
        copy.listed = list(self.listed)
        copy.base_commit = self.base_commit
        return copy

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


TEMPLATES = {}


def fresh_sandbox(base, build=Sandbox):
    if build not in TEMPLATES:
        folder = tempfile.TemporaryDirectory(prefix="template ")
        atexit.register(folder.cleanup)
        TEMPLATES[build] = build(folder.name)
    return TEMPLATES[build].copy_to(base)


class ScanCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="scan test ")
        self.addCleanup(folder.cleanup)
        self.box = fresh_sandbox(folder.name)
        self.sensitive = [NAME, ACCENTED, PATTERN, PATTERN_SAMPLE, MIXED, OUTSIDER]
        self.sensitive += SECRETS.values()
        self.sensitive += ZERO_TAILS + [LOGIN_VALUE]
        self.sensitive.append(" ".join(TWO_WORDS))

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

    def raw_commit(self, message=b"feat: x\n", extra=b"", author=None):
        tree = self.box.git("rev-parse", "HEAD^{tree}")
        parent = self.box.git("rev-parse", "HEAD")
        address = (author or AUTHOR).encode()
        lines = [
            b"tree " + tree.encode(),
            b"parent " + parent.encode(),
            b"author dev <" + address + b"> 1700000000 +0000",
            b"committer dev <" + AUTHOR.encode() + b"> 1700000000 +0000",
        ]
        raw = b"\n".join(lines) + b"\n" + extra + b"\n" + message
        commit = subprocess.run(
            ["git", "hash-object", "-t", "commit", "-w", "--literally", "--stdin"],
            cwd=self.box.root,
            env=self.box.env,
            input=raw,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.decode().strip()
        self.box.git("update-ref", "refs/heads/main", commit)
        return self.short(commit)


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


    def test_two_word_name_wrapped_over_two_lines_is_found(self):
        self.box.write_banned([" ".join(TWO_WORDS)])
        self.box.add_listed("notes.md", "made by " + "\n  ".join(TWO_WORDS) + "\n")
        self.assert_hits(["notes.md:1: banned-name"], "--tree")

    def test_space_after_the_expression_mark_is_not_part_of_it(self):
        self.box.write_banned(["re: " + PATTERN])
        self.assert_hits(["text:1: banned-name"], *self.text(PATTERN_SAMPLE))

    def test_comment_after_a_name_cannot_be_checked(self):
        self.box.write_banned([NAME + " # a customer"])
        self.assert_cannot_check(*self.text("fine"))

    def test_full_width_letters_still_match(self):
        wide = "".join(chr(ord(c) + 0xFEE0) for c in NAME)
        self.sensitive.append(wide)
        self.assert_hits(["text:1: banned-name"], *self.text(wide))

    def test_decomposed_list_entry_matches_composed_text(self):
        self.box.write_banned(["Qua\u0309ng Zyxo"])
        self.assert_hits(["text:1: banned-name"], *self.text(ACCENTED))

    def test_carriage_returns_end_lines(self):
        self.assert_hits(["text:2: banned-name"], *self.text("fine\r" + NAME))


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


    def test_home_paths_behind_flags_schemes_and_escapes_are_found(self):
        samples = [
            "-I" + mac_path("jdoe"),
            "-L" + linux_path("jdoe"),
            "~/.claude/projects/-Use" + "rs-jdoe-work",
            "vscode://file" + mac_path("jdoe"),
            "/System/Volumes/Data" + mac_path("jdoe"),
            "src=/ho" + "me/jdoe,target=/x",
            "to=/ho" + "me/jdoe",
            "[x](/ho" + "me/jdoe)",
            "\\/Use" + "rs\\/alice\\/work",
            "/mnt/C" + mac_path("alice"),
            "\\\\wsl$\\Ubuntu\\ho" + "me\\alice\\work",
            "cd /ho" + "me/jdoe",
            assign("HOME", "/ho" + "me/jdoe"),
        ]
        hits = [f"text:{n}: machine-path" for n in range(1, len(samples) + 1)]
        self.assert_hits(hits, *self.text("\n".join(samples)))

    def test_long_line_of_routes_finishes(self):
        self.assert_clean(*self.text(("GET /ho" + "me/a ") * 30000))

    def test_routes_links_and_service_accounts_pass(self):
        samples = [
            "GET /ho" + "me/feed",
            'router.get("/ho' + 'me/dashboard", handler)',
            "GET /use" + "rs/123/posts",
            'router.get("/use' + 'rs/me/settings", handler)',
            "[Profile](/use" + "rs/me/profile)",
            "/use" + "rs/alice/project",
            "https://example.test/a/use" + "rs/profile",
            "https://example.test/a/ho" + "me/profile",
            'src="/ho' + 'me/feed"',
            mac_path("your_name"),
            windows_path("Default"),
            linux_path("runner"),
            linux_path("linuxbrew"),
            linux_path("node"),
            linux_path("ubuntu"),
            linux_path("vscode"),
            "take-ho" + "me-pay",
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

    def test_token_ending_in_zeros_in_a_file_name_is_not_printed(self):
        self.box.write(ZERO_TAILS[3] + ".txt", "fine\n")
        _, lines = self.scan("--tree")
        self.assertIn("path #2: secret", lines)

    def test_assigned_secret_in_a_file_name_is_not_printed(self):
        value = "a1b2c3d4-e5f6-a7b8-c9d0-" + "e1f2a3b4c5d6"
        self.sensitive.append(value)
        self.box.add_listed(assign(LOWER_KEY, value) + ".txt", "fine\n")
        _, lines = self.scan("--tree")
        self.assertIn("path #2: secret", lines)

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

    def test_other_spellings_are_found(self):
        samples = [
            "Agent" + "kit",
            "AGENT" + "KIT_HOME",
            "AK" + "-COOK",
            "ak" + "-Cook",
        ]
        hits = [f"text:{n}: kit-name" for n in range(1, len(samples) + 1)]
        self.assert_hits(hits, *self.text("\n".join(samples)))

    def test_numbered_names_pass(self):
        self.assert_clean(*self.text("ak-47\nregion = 'ak-west-1'\nAK-47"))

    def test_folder_that_only_starts_like_the_docs_folder_is_checked(self):
        self.box.add_listed("docs-notes.md", self.product + "\n")
        self.assert_hits(["docs-notes.md:1: kit-name"], "--tree")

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

    def test_unsorted_package_list_cannot_be_checked(self):
        self.box.write(PACKAGE_LIST, PACKAGE_LIST + "\nREADME.md\n")
        self.assert_cannot_check("--tree")

    def test_package_list_with_a_repeat_cannot_be_checked(self):
        self.box.write(PACKAGE_LIST, "README.md\nREADME.md\n" + PACKAGE_LIST + "\n")
        self.assert_cannot_check("--tree")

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

    def test_submodule_in_history_is_found(self):
        self.box.git(
            "update-index", "--add", "--cacheinfo",
            f"160000,{self.box.base_commit},sub",
        )
        self.box.git("commit", "-q", "-m", "chore: sub")
        commit = self.short(self.box.git("rev-parse", "HEAD"))
        self.assert_hits([f"commit {commit} sub: file-kind"], *self.range())

    def test_link_checked_out_as_a_plain_file_is_found(self):
        self.box.git("config", "core.symlinks", "false")
        self.box.add_listed("link", "target")
        blob = self.box.git("hash-object", "-w", "link")
        self.box.git("update-index", "--add", "--cacheinfo", f"120000,{blob},link")
        self.assert_hits(["link: file-kind"], "--tree")

    def test_path_with_a_control_character_is_not_printed(self):
        self.box.add_listed("a\tb.md", NAME + "\n")
        _, lines = self.scan("--tree")
        self.assertEqual(lines, ["path #2:1: banned-name"])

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


    def test_addresses_that_only_look_like_noreply_are_found(self):
        suffix = "@users.noreply.github.com"
        for address in (
            suffix,
            "alice" + "@" + "corp.invalid" + suffix,
            "alice smith" + suffix,
            "dev" + suffix + ".mail.invalid",
        ):
            self.box.base_commit = self.box.git("rev-parse", "HEAD")
            commit = self.raw_commit(author=address)
            self.assert_hits([f"commit {commit} author: commit-author"], *self.range())

    def test_bot_noreply_address_passes(self):
        self.raw_commit(author="41+ci[bot]@users.noreply.github.com")
        self.assert_clean(*self.range())

    def test_tagger_of_a_merged_tag_is_checked(self):
        tag = (
            b"mergetag object " + self.box.base_commit.encode() + b"\n"
            b" type commit\n tag v1\n"
            b" tagger dev <" + OUTSIDER.encode() + b"> 1700000000 +0000\n"
            b" \n release\n"
        )
        commit = self.raw_commit(extra=tag)
        self.assert_hits([f"commit {commit} tagger: commit-author"], *self.range())


class CommitText(ScanCase):
    def test_extra_header_value_is_checked(self):
        commit = self.raw_commit(extra=b"x-note " + NAME.encode() + b"\n")
        self.assert_hits([f"commit {commit} header:1: banned-name"], *self.range())

    def test_extra_header_name_is_checked(self):
        commit = self.raw_commit(extra=b"x-" + NAME.encode() + b" clean\n")
        self.assert_hits([f"commit {commit} header:1: banned-name"], *self.range())

    def test_other_encoding_cannot_be_checked(self):
        self.raw_commit(extra=b"encoding hz\n")
        self.assert_cannot_check(*self.range())

    def test_message_that_cannot_be_decoded_cannot_be_checked(self):
        self.raw_commit(message=b"caf\xe9\n")
        self.assert_cannot_check(*self.range())

    def test_byte_order_mark_does_not_hide_an_attribution_line(self):
        line = "\ufeffCo-Auth" + "ored-By: Claude <no" + "reply@anthropic.com>"
        commit = self.raw_commit(message=line.encode() + b"\n")
        self.assert_hits([f"commit {commit} message:1: attribution"], *self.range())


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
        "Co-auth" + "ored-by: claude[bot] <9+claude[bot]@users.noreply.github.com>",
        "Made-" + "with: Cursor",
        "Signed-off" + "-by: Claude <no" + "reply@anthropic.com>",
        "Co-Auth" + "ored-By: Claude-Code <1+cc@users.noreply.github.com>",
        "Co-Auth" + "ored-By: Cursor <no" + "reply@cursor.com>",
        "Gener" + "ated with **Claude Code**",
        "This PR was gener" + "ated by Codex.",
        "Bui" + "lt with Claude Code",
        "Gener" + "ated with Claude Code: https://claude.com/claude-code",
        "Gener" + "ated with [Claude Code](https://claude.com/claude-code) (Opus 4)",
        "Gener" + "ated with Claude Code via GitHub Actions",
        "Gener" + "ated by Codex on 2026-12-25",
        "Gener" + "ated with Claude Code, reviewed by a person",
        "  <sub>\U0001f916 Gener" + "ated with [Claude Code]</sub>",
        "> **Gener" + "ated with** Claude Code today",
        "Gener" + "ated by Codex are only the files in dist/.",
    ]
    human = [
        "Co-Auth" + "ored-By: Claude Dupont <7+cd@users.noreply.github.com>",
        "docs: explain how files generated by Codex are checked",
        "Generated with the release script",
        "- Gener" + "ated by Codex fixtures are rejected",
        "- Crea" + "ted with Copilot instructions in mind",
        "* Gener" + "ated by Codex fixtures are rejected",
        "1. Gener" + "ated with Claude fixtures are rejected",
        "> - Gener" + "ated by Codex output is skipped",
        "The files Gener" + "ated with Claude stay local.",
    ]

    def test_long_runs_of_markup_finish(self):
        tail = "*" * 200000 + "x"
        self.assert_clean(*self.text("Bui" + "lt with Claude" + tail))
        self.assert_clean(*self.text("Bui" + "lt with Claude 4" + "." * 200000 + "x"))
        self.assert_clean(*self.text("Bui" + "lt with gpt-4" + "_" * 200000 + "x"))
        self.assert_hits(
            ["text:1: attribution"], *self.text("Gener" + "ated with Claude" + tail)
        )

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

    def leak_then_remove(self):
        self.box.add_listed("notes.md", NAME + "\n")
        self.box.commit("docs: add")
        self.box.remove("notes.md")
        return self.box.commit("docs: remove")

    def test_commits_of_a_merged_side_branch_are_read(self):
        self.box.git("checkout", "-q", "-b", "side")
        self.box.add_listed("notes.md", NAME + "\n")
        added = self.short(self.box.commit("docs: add"))
        self.box.remove("notes.md")
        self.box.commit("docs: remove")
        self.box.git("checkout", "-q", "main")
        self.box.git("merge", "-q", "--no-ff", "-m", "chore: merge", "side")
        self.assert_hits([f"commit {added} notes.md:1: banned-name"], *self.range())

    def test_shallow_history_cannot_be_checked(self):
        head = self.leak_then_remove()
        self.box.write(".git/shallow", head + "\n")
        self.assert_cannot_check(*self.range())

    def test_grafted_history_cannot_be_checked(self):
        head = self.leak_then_remove()
        self.box.write(".git/info/grafts", f"{head} {self.box.base_commit}\n")
        self.assert_cannot_check(*self.range())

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

    def test_range_that_only_excludes(self):
        self.assert_cannot_check("--commits", "^HEAD")

    def test_range_that_ends_at_a_file(self):
        blob = self.box.git("rev-parse", "HEAD:README.md")
        self.box.git("update-ref", "refs/tags/blob", blob)
        self.assert_cannot_check("--commits", "blob")
        self.assert_cannot_check("--commits", "HEAD..blob")

    def test_reversed_range(self):
        self.box.commit("docs: " + NAME)
        self.assert_cannot_check("--commits", "HEAD.." + self.box.base_commit)

    def test_text_with_a_null_byte(self):
        self.assert_cannot_check(*self.text(b"a\0b"))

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
    def test_every_repeated_text_is_checked(self):
        first = self.box.write_outside(NAME, "first.txt")
        second = self.box.write_outside("fine", "second.txt")
        self.assert_hits(["text:1: banned-name"], "--text", first, "--text", second)

    def test_every_repeated_range_is_checked(self):
        commit = self.short(self.box.commit("docs: " + NAME))
        self.assert_hits(
            [f"commit {commit} message:1: banned-name"],
            *self.range(),
            "--commits",
            "HEAD..HEAD",
        )

    def test_branch_name_is_checked_and_not_printed(self):
        self.box.git("checkout", "-q", "-b", "topic/" + NAME.lower())
        self.assert_hits(["branch: banned-name"], "--branch")

    def test_plain_branch_name_passes(self):
        self.assert_clean("--branch")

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
