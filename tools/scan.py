#!/usr/bin/env python3
import argparse
import os
import re
import stat
import subprocess
import sys
import unicodedata
import warnings

BANNED_VARIABLE = "SDLC_GATE_BANNED_NAMES"
PACKAGE_LIST = "tools/package-files.txt"
GIT_SYMLINK = b"120000"
GIT_SUBMODULE = b"160000"
KNOWN_HEADERS = {
    b"tree",
    b"parent",
    b"author",
    b"committer",
    b"encoding",
    b"gpgsig",
    b"gpgsig-sha256",
}

KIT_ALLOWED_FILES = {
    "core/adapters/agentkit.py",
    "tests/test_adapter_agentkit.py",
    "README.md",
}
KIT_ALLOWED_FOLDER = "docs/"
KIT_NAME = re.compile(
    r"(?<![A-Za-z0-9_-])" + "ak-" + r"[a-z0-9][a-z0-9-]*|" + "Agent" + "Kit"
)

MACHINE_PATHS = [
    re.compile(r"(?:(?<![\w.~-])|(?<=/[a-z]))/(?:Users|home)/(\w[\w.-]*)"),
    re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]{1,2}(?i:users)[\\/]{1,2}(\w[\w.-]*)"),
]
PLACEHOLDER_USERS = {
    "example",
    "name",
    "public",
    "shared",
    "user",
    "username",
    "you",
    "your-name",
    "your-username",
    "yourname",
    "youruser",
}

SECRET_SHAPES = [
    re.compile(pattern)
    for pattern in (
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
        r"(?<![A-Za-z0-9_])gh[pousr]_[A-Za-z0-9]{36,}",
        r"(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{22,}",
        r"(?<![A-Za-z0-9_])gl(?:pat|dt|rt|ptt)-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9_])xox[abeoprs]-[A-Za-z0-9-]{10,}",
        r"(?<![A-Za-z0-9_])xapp-\d-[A-Za-z0-9-]{20,}",
        r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{16,}",
        r"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9])sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9])sk-[A-Za-z0-9]{32,}",
        r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}",
        r"(?<![A-Za-z0-9_-])GOCSPX-[A-Za-z0-9_-]{28}",
        r"(?<![A-Za-z0-9_-])ya29\.[0-9A-Za-z_-]{20,}",
        r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])",
        r"(?<![A-Za-z0-9_])npm_[A-Za-z0-9]{36}",
        r"(?<![A-Za-z0-9_])(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}",
        r"(?<![A-Za-z0-9_])whsec_[A-Za-z0-9]{32,}",
        r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}"
        r"\.[A-Za-z0-9_-]*",
    )
]
CONNECTION = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://"
    r"[^\s/:@\"'`]*:([^\s/@\"'`]+)@"
)
ASSIGNMENT = re.compile(
    r"(?P<suffix>(?i:key|secret|token|password))"
    r"[\"'`]?\]?"
    r"(?:\s*:\s*[A-Za-z_][\w.\[\]]*(?:\s*\|\s*None)?\s+(?==))?"
    r"(?P<operator>\s*(?::=|=>|=(?!=)|:(?!:))\s*)"
    r"(?:[rRbBuUfF]{0,2}(?P<quote>[\"'`])(?P<quoted>(?:\\.|(?!(?P=quote))[^\\])*)"
    r"(?P=quote)"
    r"|(?P<bare>[^\s\"'`,;]+))"
)
NAME_CHARACTERS = set("abcdefghijklmnopqrstuvwxyz0123456789_.-")
ENVIRONMENT_NAME = re.compile(r"[A-Z0-9_]+")
PLACEHOLDER_VALUES = {
    "false",
    "key",
    "nil",
    "none",
    "null",
    "pass",
    "password",
    "pwd",
    "secret",
    "string",
    "token",
    "true",
    "undefined",
    "value",
}
PLACEHOLDER_SHAPES = re.compile(
    r"^<.*>$"
    r"|^\$(?:\{.*|\(.*|[A-Za-z_][\w:]*|\d+)$"
    r"|^%\w+%$"
    r"|^\{\{?.*\}\}?$"
    r"|\$\{|\{[A-Za-z_][\w.\[\]]*\}"
    r"|^[xX*.\u2022_-]+$"
    r"|\.\.\.|\u2026"
)
PLACEHOLDER_WORDS = re.compile(
    r"^(?:your|my)[-_ ]|[-_ ]here$"
    r"|placeholder|change[-_]?me|replace[-_]?me|redacted|dummy|example",
    re.IGNORECASE,
)
FILE_PATH = re.compile(r"^(?:~|\.{1,2})/|^/[\w.-]+/")
PLAIN_WORDS = re.compile(
    r"[A-Za-z]+(?:[-_./:][A-Za-z]+)*"
    r"|[a-z][a-z0-9]*(?:[-_./:][a-z][a-z0-9]*)+"
)
CODE_REFERENCE = re.compile(r"[A-Za-z_]+|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|[a-z]+(?:_[a-z0-9]+)+")
BRACKETS = set("()[]{}")
BARE_TOKEN = re.compile(r"[A-Za-z0-9+/_=.-]+")

AI_TOOL = (
    r"(?:claude(?:\s+(?:code|opus|sonnet|haiku|fable|\d)|\s*<|\]|\s*$)"
    r"|codex|copilot|chatgpt|gpt-\d|gemini|cursor\s*agent|devin-ai"
    r"|aider|opencode|windsurf)"
)
ATTRIBUTION = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*(?:co-authored-by|assisted-by|generated-by)\s*:.*"
        r"(?:anthropic\.com|openai\.com|\b" + AI_TOOL + ")",
        r"^\W*(?:generated|created|written|authored)\s+(?:with|by)\s+\[?"
        r"(?:claude\s*[.!]?\s*$|" + AI_TOOL + ")",
        r"^\s*claude-session\s*:",
    )
]


class CannotCheck(Exception):
    pass


class Report:
    def __init__(self):
        self.hits = {}
        self.errors = []

    def hit(self, where, rule):
        self.hits[f"{where}: {rule}"] = None

    def error(self, message):
        self.errors.append(message)


def normalized(text):
    return unicodedata.normalize("NFC", text)


def load_banned():
    location = os.environ.get(BANNED_VARIABLE)
    if not location:
        raise CannotCheck(f"{BANNED_VARIABLE} is not set")
    try:
        with open(location, encoding="utf-8-sig") as handle:
            lines = handle.read().split("\n")
    except (OSError, UnicodeError):
        raise CannotCheck("the banned list cannot be read") from None
    patterns = []
    for number, line in enumerate(lines, 1):
        entry = normalized(line.strip())
        if not entry or entry.startswith("#"):
            continue
        expression = entry[3:] if entry.startswith("re:") else re.escape(entry)
        try:
            if not expression:
                raise re.error("empty")
            patterns.append(re.compile(expression, re.IGNORECASE))
        except (re.error, OverflowError, RecursionError):
            raise CannotCheck(
                f"bad regular expression at line {number} of the banned list"
            ) from None
    if not patterns:
        raise CannotCheck("the banned list has no names")
    return patterns


def has_machine_path(line):
    return any(
        match.group(1).rstrip(".").lower() not in PLACEHOLDER_USERS
        for pattern in MACHINE_PATHS
        for match in pattern.finditer(line)
    )


def is_placeholder(value):
    return (
        not value
        or value.lower() in PLACEHOLDER_VALUES
        or bool(PLACEHOLDER_SHAPES.search(value))
        or bool(PLACEHOLDER_WORDS.search(value))
    )


def looks_real(value, name, quoted, environment_style):
    if is_placeholder(value) or FILE_PATH.search(value) or value[0].isspace():
        return False
    if name.lower().endswith("password"):
        if len(value) < 6:
            return False
        if quoted or environment_style:
            return True
        return not (CODE_REFERENCE.fullmatch(value) or BRACKETS & set(value))
    if len(value) < 8 or any(character.isspace() for character in value):
        return False
    if environment_style:
        return not value.isdigit() or len(value) >= 12
    mixed = any(c.isalpha() for c in value) and any(c.isdigit() for c in value)
    if PLAIN_WORDS.fullmatch(value):
        return False
    if quoted:
        return mixed or any(c in "!@#$%^&*+=~?" for c in value)
    return mixed and bool(BARE_TOKEN.fullmatch(value))


def name_around(line, start, end):
    while start and line[start - 1].lower() in NAME_CHARACTERS:
        start -= 1
    return line[start:end]


def has_assigned_secret(line):
    for match in ASSIGNMENT.finditer(line):
        name = name_around(line, match.start(), match.end("suffix"))
        quoted = match.group("quote") is not None
        value = match.group("quoted") if quoted else match.group("bare")
        if not quoted:
            value = value.rstrip(".")
        environment_style = (
            bool(ENVIRONMENT_NAME.fullmatch(name))
            and match.group("operator") == "="
        )
        if looks_real(value, name, quoted, environment_style):
            return True
    return False


def has_secret(line):
    return (
        any(shape.search(line) for shape in SECRET_SHAPES)
        or any(
            not is_placeholder(match.group(1))
            for match in CONNECTION.finditer(line)
        )
        or has_assigned_secret(line)
    )


def line_rules(line, banned, kit_allowed):
    line = normalized(line)
    if any(pattern.search(line) for pattern in banned):
        yield "banned-name"
    if has_machine_path(line):
        yield "machine-path"
    if has_secret(line):
        yield "secret"
    if not kit_allowed and KIT_NAME.search(line):
        yield "kit-name"


def check_lines(report, where, text, banned, kit_allowed=False, message=False):
    for number, line in enumerate(text.split("\n"), 1):
        for rule in line_rules(line, banned, kit_allowed):
            report.hit(f"{where}:{number}", rule)
        if message and any(pattern.search(line) for pattern in ATTRIBUTION):
            report.hit(f"{where}:{number}", "attribution")


def kit_allowed_in(path):
    return path in KIT_ALLOWED_FILES or path.startswith(KIT_ALLOWED_FOLDER)


def check_path(report, context, path_bytes, number, banned):
    path = path_bytes.decode("utf-8", "surrogateescape")
    rules = list(line_rules(path, banned, kit_allowed_in(path)))
    hidden = bool(rules) or not path.isprintable()
    label = context + (f"path #{number}" if hidden else path)
    for rule in rules:
        report.hit(label, rule)
    return path, label


def check_content(report, label, path, data, banned):
    if b"\0" in data:
        report.hit(label, "file-kind")
        return
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        report.hit(label, "file-kind")
        return
    check_lines(report, label, text, banned, kit_allowed_in(path))


class Repository:
    def __init__(self):
        self.environment = dict(os.environ)
        for name in self.run(None, "rev-parse", "--local-env-vars").decode().split():
            self.environment.pop(name, None)
        top = self.run(None, "rev-parse", "--show-toplevel")
        self.root = top[:-1]

    def run(self, folder, *arguments):
        try:
            done = subprocess.run(
                ["git", "--no-replace-objects", *arguments],
                cwd=folder,
                env=self.environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError:
            raise CannotCheck("git cannot be run") from None
        if done.returncode:
            raise CannotCheck(f"git {arguments[0]} failed")
        return done.stdout

    def git(self, *arguments):
        return self.run(self.root, *arguments)


def read_package_list(repository):
    location = os.path.join(repository.root, os.fsencode(PACKAGE_LIST))
    try:
        with open(location, "rb") as handle:
            lines = handle.read().split(b"\n")
    except OSError:
        raise CannotCheck(f"{PACKAGE_LIST} cannot be read") from None
    listed = {line: number for number, line in enumerate(lines, 1) if line}
    if not listed:
        raise CannotCheck(f"{PACKAGE_LIST} is empty")
    return listed


def tree_files(repository):
    files = {}
    for record in repository.git("ls-files", "-z", "--stage").split(b"\0"):
        if record:
            details, path = record.split(b"\t", 1)
            files[path] = details.split()[0]
    untracked = repository.git("ls-files", "-z", "--others", "--exclude-standard")
    for path in untracked.split(b"\0"):
        if path:
            files[path] = None
    return files


def check_tree(report, repository, banned):
    files = tree_files(repository)
    listed = read_package_list(repository)
    present = set()
    for number, path_bytes in enumerate(sorted(files), 1):
        path, label = check_path(report, "", path_bytes, number, banned)
        mode = files[path_bytes]
        full = os.path.join(repository.root, path_bytes)
        present.add(path_bytes)
        if path_bytes not in listed:
            report.hit(label, "not-listed")
        if mode == GIT_SUBMODULE or path_bytes.endswith(b"/"):
            report.hit(label, "file-kind")
            continue
        try:
            kind = os.lstat(full).st_mode
            if stat.S_ISLNK(kind):
                data = os.readlink(full)
            elif stat.S_ISREG(kind):
                with open(full, "rb") as handle:
                    data = handle.read()
            else:
                raise OSError
        except OSError:
            report.error(f"{label} cannot be read")
            continue
        if stat.S_ISLNK(kind) or mode == GIT_SYMLINK:
            report.hit(label, "file-kind")
        check_content(report, label, path, data, banned)
    for path_bytes, number in listed.items():
        if path_bytes not in present:
            report.hit(f"{PACKAGE_LIST}:{number}", "not-listed")


def parse_commit(raw):
    header, _, message = raw.partition(b"\n\n")
    fields = []
    for line in header.split(b"\n"):
        if line.startswith(b" ") and fields:
            fields[-1][1] += b"\n" + line[1:]
        else:
            name, _, value = line.partition(b" ")
            fields.append([name, value])
    return fields, message


def check_identity(report, where, role, identity, banned):
    match = re.fullmatch(r"(.*)<([^<>]*)>\s+\d+\s+[+-]\d+", identity)
    if not match:
        raise CannotCheck(f"{where} has a {role} line that cannot be read")
    name, address = match.group(1).strip(), match.group(2)
    for value in (name, address):
        for rule in line_rules(value, banned, False):
            report.hit(f"{where} {role}", rule)
    allowed = address.lower().endswith("@users.noreply.github.com")
    if role == "committer" and address.lower() == "noreply@github.com":
        allowed = True
    if not allowed:
        report.hit(f"{where} {role}", "commit-author")


def changed_entries(repository, commit, parents):
    if not parents:
        entries = set()
        listing = repository.git("ls-tree", "-r", "-z", commit)
        for record in listing.split(b"\0"):
            if record:
                details, path = record.split(b"\t", 1)
                mode, _, blob = details.split()
                entries.add((path, mode, blob))
        return entries
    changes = []
    for parent in parents:
        tokens = repository.git(
            "diff-tree",
            "-r",
            "-z",
            "--no-renames",
            "--ignore-submodules=none",
            parent,
            commit,
        ).split(b"\0")
        entries = set()
        for details, path in zip(tokens[::2], tokens[1::2]):
            _, mode, _, blob, status = details.split()
            if status != b"D":
                entries.add((path, mode, blob))
        changes.append(entries)
    return set.intersection(*changes)


def check_commit(report, repository, commit, banned):
    where = f"commit {commit[:12]}"
    fields, message = parse_commit(repository.git("cat-file", "commit", commit))
    headers = dict(fields)
    try:
        encoding = headers.get(b"encoding", b"utf-8").decode("ascii")
        for name, value in fields:
            if name in (b"author", b"committer"):
                check_identity(
                    report, where, name.decode(), value.decode(encoding), banned
                )
            elif name not in KNOWN_HEADERS:
                check_lines(
                    report, f"{where} header", value.decode(encoding), banned
                )
        text = message.decode(encoding)
    except (UnicodeError, LookupError):
        raise CannotCheck(f"{where} has text that cannot be decoded") from None
    check_lines(report, f"{where} message", text, banned, message=True)

    parents = [value.decode() for name, value in fields if name == b"parent"]
    entries = changed_entries(repository, commit, parents)
    numbers = {
        path: number
        for number, path in enumerate(sorted({e[0] for e in entries}), 1)
    }
    for path_bytes, mode, blob in sorted(entries):
        path, label = check_path(
            report, f"{where} ", path_bytes, numbers[path_bytes], banned
        )
        if mode == GIT_SUBMODULE:
            report.hit(label, "file-kind")
            continue
        if mode == GIT_SYMLINK:
            report.hit(label, "file-kind")
        data = repository.git("cat-file", "blob", blob.decode())
        check_content(report, label, path, data, banned)


def check_commits(report, repository, revisions, banned):
    if not revisions or revisions.startswith("-"):
        raise CannotCheck("bad commit range")
    found = repository.git(
        "rev-list", "--reverse", "--end-of-options", revisions, "--"
    )
    for commit in found.decode().split():
        check_commit(report, repository, commit, banned)


def check_text(report, location, banned):
    try:
        with open(location, "rb") as handle:
            data = handle.read()
        if b"\0" in data:
            raise CannotCheck("the text file is not text")
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        raise CannotCheck("the text file cannot be read as UTF-8") from None
    check_lines(report, "text", text, banned, message=True)


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "scan: could not check: bad arguments\n")


def attempt(report, check, *arguments):
    try:
        check(report, *arguments)
    except CannotCheck as problem:
        report.error(str(problem))
    except Exception as problem:
        report.error(f"unexpected {type(problem).__name__}")


def scan(report, arguments):
    banned = load_banned()
    if arguments.tree or arguments.commits is not None:
        repository = Repository()
        if arguments.tree:
            attempt(report, check_tree, repository, banned)
        if arguments.commits is not None:
            attempt(report, check_commits, repository, arguments.commits, banned)
    if arguments.text is not None:
        attempt(report, check_text, arguments.text, banned)


def main():
    warnings.simplefilter("ignore")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    parser = Arguments(prog="scan.py", allow_abbrev=False)
    parser.add_argument("--tree", action="store_true")
    parser.add_argument("--commits", metavar="RANGE")
    parser.add_argument("--text", metavar="FILE")
    arguments = parser.parse_args()
    if not (
        arguments.tree
        or arguments.commits is not None
        or arguments.text is not None
    ):
        parser.error("no mode")
    report = Report()
    attempt(report, scan, arguments)
    for hit in report.hits:
        print(hit)
    for problem in report.errors:
        print(f"scan: could not check: {problem}", file=sys.stderr)
    if report.errors:
        return 2
    return 1 if report.hits else 0


if __name__ == "__main__":
    sys.exit(main())
