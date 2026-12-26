#!/usr/bin/env python3
import argparse
import collections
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
NOREPLY_ADDRESS = re.compile(
    r"(?:\d+\+)?[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\[bot\])?"
    r"@users\.noreply\.github\.com",
    re.IGNORECASE,
)
UTF8_NAMES = {b"utf-8", b"utf8"}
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
KIT_PRODUCT = re.compile("Agent" + "[Kk]it|AGENT" + "KIT")
KIT_SKILL = re.compile(
    r"(?<![A-Za-z0-9_-])(?i:ak-)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*"
)

HOME_PATH = re.compile(
    r"(?:(?<![\w.~-])|(?<=/mnt/[A-Za-z])|(?<=-[IL])|(?<=://file)|(?<=/Data))"
    r"/(?P<folder>Users|home)/(?P<user>\w[\w.-]*)(?P<more>/[\w.~$-])?"
)
OTHER_HOME_PATHS = [
    re.compile(pattern)
    for pattern in (
        r"(?<![A-Za-z])[A-Za-z]:[\\/]{1,2}(?i:users)[\\/]{1,2}(\w[\w.-]*)",
        r"(?<![\w-])-(?:Users|home)-(\w+)",
        r"(?i:wsl(?:\$|\.localhost))[\\/]+[^\\/\s]+[\\/]+home[\\/]+(\w[\w.-]*)",
    )
]
ROUTE_BEFORE = re.compile(
    r"(?:\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+"
    r"|\b(?:href|action)=|\b(?:src|to)=(?=[\"'`])"
    r"|\b(?:get|post|put|patch|delete|route|redirect|navigate|push|fetch|visit"
    r"|goto)\(\s*)[\"'`]?$"
)
PLACEHOLDER_USERS = {
    "default",
    "example",
    "linuxbrew",
    "name",
    "node",
    "public",
    "runner",
    "shared",
    "ubuntu",
    "user",
    "username",
    "vscode",
    "you",
    "your-name",
    "your-username",
    "your_name",
    "your_user",
    "your_username",
    "yourname",
    "youruser",
}

SECRET_SHAPES = [
    re.compile(pattern)
    for pattern in (
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
        r"(?<![A-Za-z0-9_])gh[pousr]_[A-Za-z0-9]{36,}",
        r"(?<![A-Za-z0-9_])ghs_[A-Za-z0-9]+_eyJ[A-Za-z0-9_.-]{20,}",
        r"(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{22,}",
        r"(?<![A-Za-z0-9_])gl(?:pat|dt|rt|ptt)-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9_])xox[abcdeoprs]-[A-Za-z0-9-]{10,}",
        r"(?<![A-Za-z0-9_])xapp-\d-[A-Za-z0-9-]{20,}",
        r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{16,}",
        r"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9])sk-(?:proj|svcacct|admin|None)-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9])sk-[A-Za-z0-9]{32,}",
        r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}",
        r"(?<![A-Za-z0-9_-])GOCSPX-[A-Za-z0-9_-]{28}",
        r"(?<![A-Za-z0-9_-])ya29\.[0-9A-Za-z_-]{20,}",
        r"(?<![A-Z0-9])(?:AKIA[0-9A-Z]{16}|ASIA(?=[A-Z]*[0-9])[0-9A-Z]{16})"
        r"(?![A-Z0-9])",
        r"(?<![A-Za-z0-9_])npm_[A-Za-z0-9]{36}",
        r"(?<![A-Za-z0-9_])(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}",
        r"(?<![A-Za-z0-9_])whsec_[A-Za-z0-9]{32,}",
        r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}"
        r"\.[A-Za-z0-9_-]*",
    )
]
FILLER_TOKEN = re.compile(
    r"(?:gh[pousr]_|github_pat_|gl(?:pat|dt|rt|ptt)-|xox[abcdeoprs]-|xapp-"
    r"|sk-(?:ant-(?:[a-z]+\d\d-)?|proj-|svcacct-|admin-|None-)?"
    r"|(?:sk|rk)_(?:live|test)_|whsec_|npm_|AKIA|ASIA|AIza|GOCSPX-|ya29\.)"
    r"[xX*0_.-]+"
)
CONNECTION = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://"
    r"(?P<user>[^\s/:@\"'`]*):(?P<password>[^\s/@\"'`]+)@"
    r"(?P<host>[^\s/:\"'`?#]*)"
)
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
BEARER = re.compile(
    r"(?i:authorization)[\"'`]?\]?\s*[:=,]\s*[\"'`]?(?i:bearer)\s+"
    r"([A-Za-z0-9._~+/=-]{16,})"
)
ASSIGNMENT = re.compile(
    r"(?P<suffix>(?i:key|secret|token|password))"
    r"(?:\\?[\"'`])?\]?"
    r"(?:\s*:\s*[A-Za-z_][\w.\[\]]*(?:\s*\|\s*None)?\s+(?==))?"
    r"(?P<operator>\s*(?::=|=>|=(?!=)|:(?!:))\s*"
    r"|(?<=[\"'`])\s*,\s*(?=[rRbBuUfF]{0,2}[\"'`]))"
    r"(?:\\(?P<mark>[\"'])(?P<escaped>[^\\\"'`]*)\\(?P=mark)"
    r"|[rRbBuUfF]{0,2}(?P<quote>[\"'`])(?P<quoted>(?:\\.|(?!(?P=quote))[^\\])*)"
    r"(?P=quote)"
    r"|(?P<bare>[^\s\"'`,;]+))"
)
GETTER_BEFORE = re.compile(r"(?:\bgetenv|\.get)\(\s*[\"'`]$")
NEARBY = 80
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
    r"|^\$[A-Za-z_]\w*/"
    r"|^%\w+%$"
    r"|^\{\{?.*\}\}?$"
    r"|\$\{|\{[A-Za-z_][\w.\[\]]*\}"
    r"|^[xX*.\u2022_-]+$"
    r"|\.\.\.$"
)
PLACEHOLDER_WORDS = re.compile(
    r"^(?:your|my)(?:[-_ ][A-Za-z]+)+$|^(?:test|fake)[-_]|[-_ ]here$"
    r"|placeholder|change[-_]?me|replace[-_]?me|redacted|dummy|example",
    re.IGNORECASE,
)
FILE_PATH = re.compile(r"^(?:~|\.{1,2})/|^/[\w.-]+/")
KEY_CHORD = re.compile(
    r"(?:(?:ctrl|control|alt|shift|cmd|command|meta|super|option|opt|win)\+)+"
    r"\S{1,12}",
    re.IGNORECASE,
)
WORD_SEGMENT = re.compile(r"[a-z]+|(?=.{1,11}$)[a-z]+[0-9]+|[0-9]{1,8}")
LOWER_IDENTIFIER = re.compile(r"[a-z]+(?:[_.-][a-z]+)*")
CODE_REFERENCE = re.compile(
    r"[A-Za-z_]+|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|[a-z]+(?:_[a-z0-9]+)+"
)
CODE_CALL = re.compile(r"(?:[A-Za-z_][\w.]*)?[(\[{]")
SYMBOLS = set("!@#$%^&*+=~?()[]{}")
BARE_TOKEN = re.compile(r"[A-Za-z0-9+/_=.-]+")

TRAILER_TOOL = (
    r"(?:claude(?:[\s-]+(?:code|opus|sonnet|haiku|fable|\d)|\s*<|\[bot\]|\]"
    r"|\s*$)"
    r"|codex|copilot|chatgpt|gpt-\d|gemini|cursor|devin-ai|aider|opencode"
    r"|windsurf)"
)
FOOTER_TOOL = (
    r"(?:claude|codex|copilot|chatgpt|gpt-\d[a-z0-9]*(?:[.-][a-z0-9]+)*"
    r"|gemini|cursor|devin|aider|opencode|windsurf)"
)
NOT_A_LIST_ITEM = r"(?![\s>]*(?:[-+*\u2022]|\d+[.)])\s)"
ATTRIBUTION = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*(?:co-authored-by|assisted-by|generated-by|made-with"
        r"|signed-off-by)\s*:.*"
        r"(?:anthropic\.com|openai\.com|cursor\.com|\b" + TRAILER_TOOL + ")",
        r"^\W*(?:this\s+(?:pr|pull request|commit|change|code)\s+(?:was|is)\s+)?"
        r"(?:generated|created|written|authored|built|made)\s+(?:with|by)\s+"
        r"[\[*_`]*" + FOOTER_TOOL
        + r"(?:[\s-]+(?:code|cli|agent|opus|sonnet|haiku|fable|v?\d+(?:\.\d+)*))*"
        r"(?:[\]*_`\s]*\([^)]*\))?[\]*_`\s.!]*$",
        r"^" + NOT_A_LIST_ITEM + r"(?:<[^<>]*>|[^\w<]|_)*"
        r"generated[\s*_`]+(?:with|by)[\s\[*_`]+" + FOOTER_TOOL + r"(?![a-z0-9])",
        r"^\s*claude-session\s*:",
    )
]

Banned = collections.namedtuple("Banned", "patterns wrapping")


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
    return unicodedata.normalize("NFKC", text)


def load_banned():
    location = os.environ.get(BANNED_VARIABLE)
    if not location:
        raise CannotCheck(f"{BANNED_VARIABLE} is not set")
    try:
        with open(location, encoding="utf-8-sig") as handle:
            lines = handle.read().split("\n")
    except (OSError, UnicodeError):
        raise CannotCheck("the banned list cannot be read") from None
    banned = Banned([], [])
    for number, line in enumerate(lines, 1):
        entry = normalized(line.strip())
        if not entry or entry.startswith("#"):
            continue
        words = []
        if entry.startswith("re:"):
            expression = entry[3:].strip()
        elif re.search(r"\s#", entry):
            raise CannotCheck(
                f"line {number} of the banned list has a comment after the name"
            )
        else:
            words = entry.split()
            expression = r"\s+".join(map(re.escape, words))
        try:
            if not expression:
                raise re.error("empty")
            pattern = re.compile(expression, re.IGNORECASE)
        except (re.error, OverflowError, RecursionError):
            raise CannotCheck(
                f"bad regular expression at line {number} of the banned list"
            ) from None
        banned.patterns.append(pattern)
        if len(words) > 1:
            banned.wrapping.append(pattern)
    if not banned.patterns:
        raise CannotCheck("the banned list has no names")
    return banned


def is_route(line, match):
    return (
        match.group("folder") != "Users"
        and not match.group("more")
        and bool(
            ROUTE_BEFORE.search(
                line, max(0, match.start() - NEARBY), match.start()
            )
        )
    )


def has_machine_path(line):
    line = line.replace("\\/", "/")
    users = [
        match.group("user")
        for match in HOME_PATH.finditer(line)
        if not is_route(line, match)
    ]
    for pattern in OTHER_HOME_PATHS:
        users += pattern.findall(line)
    return any(user.rstrip(".").lower() not in PLACEHOLDER_USERS for user in users)


def is_placeholder(value):
    return (
        not value
        or value.lower() in PLACEHOLDER_VALUES
        or bool(PLACEHOLDER_SHAPES.search(value))
        or bool(PLACEHOLDER_WORDS.search(value))
        or bool(FILLER_TOKEN.fullmatch(value))
    )


def is_words(value):
    segments = re.split(r"[-_./:]", value)
    if all(segment.isalpha() for segment in segments):
        return True
    return (
        len(segments) > 1
        and value == value.lower()
        and segments[0][:1].isalpha()
        and all(WORD_SEGMENT.fullmatch(segment) for segment in segments)
    )


def is_cased_letters(value):
    return (
        len(value) >= 20
        and value.isalpha()
        and not value.islower()
        and not value.isupper()
    )


def looks_real(value, name, quoted, operator):
    if not value or value[0].isspace() or FILE_PATH.search(value):
        return False
    if is_placeholder(value) or value.lower() in re.split(r"[_.-]", name.lower()):
        return False
    environment_name = bool(ENVIRONMENT_NAME.fullmatch(name))
    environment_style = environment_name and operator == "="
    if name.lower().endswith("password"):
        if len(value) < 6:
            return False
        if quoted:
            return len(value.split()) < 5
        if environment_style:
            return True
        return not (
            CODE_CALL.match(value) or CODE_REFERENCE.fullmatch(value.rstrip(")]}:"))
        )
    if len(value) < 8 or any(character.isspace() for character in value):
        return False
    if KEY_CHORD.fullmatch(value):
        return False
    mixed = any(c.isalpha() for c in value) and any(c.isdigit() for c in value)
    if name.lstrip("-.").lower() == "key":
        plain = quoted or bool(BARE_TOKEN.fullmatch(value))
        return plain and len(value) >= 20 and mixed and not is_words(value)
    if environment_name and operator.strip() == "=" and is_cased_letters(value):
        return True
    if environment_style:
        if value.isdigit():
            return len(value) >= 12
        return not LOWER_IDENTIFIER.fullmatch(value)
    if is_words(value):
        return False
    if quoted:
        return mixed or bool(SYMBOLS & set(value))
    return mixed and bool(BARE_TOKEN.fullmatch(value))


def name_around(line, start, end):
    while start and line[start - 1].lower() in NAME_CHARACTERS:
        start -= 1
    return line[start:end]


def is_getter_default(line, name_start):
    return bool(
        GETTER_BEFORE.search(line, max(0, name_start - NEARBY), name_start)
    )


def assigns_real_value(match, name):
    operator = match.group("operator")
    value = match.group("escaped")
    if value is None:
        value = match.group("quoted")
    if value is not None:
        return looks_real(value, name, True, operator)
    value = match.group("bare")
    if is_placeholder(value):
        return False
    return looks_real(value.rstrip("."), name, False, operator)


def has_assigned_secret(line):
    position = 0
    while True:
        match = ASSIGNMENT.search(line, position)
        if not match:
            return False
        name = name_around(line, match.start(), match.end("suffix"))
        comma = "," in match.group("operator")
        counts = not comma or is_getter_default(
            line, match.end("suffix") - len(name)
        )
        if counts and assigns_real_value(match, name):
            return True
        position = match.end("suffix") if comma else match.end()


def has_token_shape(line):
    return any(
        not FILLER_TOKEN.fullmatch(match.group())
        for shape in SECRET_SHAPES
        for match in shape.finditer(line)
    )


def has_connection_password(line):
    return any(
        not is_placeholder(match.group("password"))
        and not (
            match.group("password") == match.group("user")
            and match.group("host") in LOCAL_HOSTS
        )
        for match in CONNECTION.finditer(line)
    )


def has_bearer_token(line):
    return any(
        not is_placeholder(token)
        and any(c.isalpha() for c in token)
        and any(c.isdigit() for c in token)
        for token in BEARER.findall(line)
    )


def has_secret(line):
    return (
        has_token_shape(line)
        or has_connection_password(line)
        or has_bearer_token(line)
        or has_assigned_secret(line)
    )


def names_the_kit(line):
    return bool(KIT_PRODUCT.search(line)) or any(
        not match.group().rsplit("-", 1)[1].isdigit()
        for match in KIT_SKILL.finditer(line)
    )


def line_rules(line, banned, kit_allowed):
    line = normalized(line)
    if any(pattern.search(line) for pattern in banned.patterns):
        yield "banned-name"
    if has_machine_path(line):
        yield "machine-path"
    if has_secret(line):
        yield "secret"
    if not kit_allowed and names_the_kit(line):
        yield "kit-name"


def check_lines(report, where, text, banned, kit_allowed=False, message=False):
    text = re.sub(r"\r\n?", "\n", normalized(text.replace("\ufeff", "")))
    for pattern in banned.wrapping:
        for match in pattern.finditer(text):
            number = text.count("\n", 0, match.start()) + 1
            report.hit(f"{where}:{number}", "banned-name")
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
    entries = [line for line in lines if line]
    if not entries:
        raise CannotCheck(f"{PACKAGE_LIST} is empty")
    if entries != sorted(set(entries)):
        raise CannotCheck(f"{PACKAGE_LIST} is not sorted and unique")
    return {line: number for number, line in enumerate(lines, 1) if line}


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
    allowed = bool(NOREPLY_ADDRESS.fullmatch(address))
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


def check_header(report, where, name, value, banned):
    if name == "mergetag":
        for line in value.split("\n\n")[0].split("\n"):
            if line.startswith("tagger "):
                check_identity(report, where, "tagger", line[7:], banned)
    check_lines(report, f"{where} header", f"{name} {value}", banned)


def check_commit(report, repository, commit, banned):
    where = f"commit {commit[:12]}"
    fields, message = parse_commit(repository.git("cat-file", "commit", commit))
    encoding = dict(fields).get(b"encoding", b"utf-8")
    if encoding.lower() not in UTF8_NAMES:
        raise CannotCheck(f"{where} declares an encoding that is not UTF-8")
    try:
        for name, value in fields:
            if name in (b"author", b"committer"):
                check_identity(
                    report, where, name.decode(), value.decode(), banned
                )
            elif name not in KNOWN_HEADERS:
                check_header(report, where, name.decode(), value.decode(), banned)
        text = message.decode()
    except UnicodeError:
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


def check_history_is_whole(repository):
    if repository.git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise CannotCheck("the repository is shallow")
    common = repository.git("rev-parse", "--git-common-dir")[:-1]
    grafts = os.path.join(repository.root, common, b"info", b"grafts")
    if os.path.exists(grafts) and os.path.getsize(grafts):
        raise CannotCheck("the repository has grafts")


def resolve_commit(repository, name):
    try:
        return repository.git("rev-parse", "--verify", "--quiet", name + "^{commit}")
    except CannotCheck:
        raise CannotCheck("bad commit range") from None


def check_commits(report, repository, revisions, banned):
    if not revisions or revisions.startswith(("-", "^")):
        raise CannotCheck("bad commit range")
    check_history_is_whole(repository)
    ends = {
        resolve_commit(repository, end or "HEAD")
        for end in re.split(r"\.\.\.?", revisions)
    }
    found = repository.git(
        "rev-list", "--reverse", "--end-of-options", revisions, "--"
    ).split()
    if not found and len(ends) > 1:
        raise CannotCheck("the commit range is reversed")
    for commit in found:
        check_commit(report, repository, commit.decode(), banned)


def check_branch(report, repository, banned):
    name = repository.git("rev-parse", "--abbrev-ref", "HEAD").decode(
        "utf-8", "surrogateescape"
    )
    for rule in line_rules(name.strip(), banned, False):
        report.hit("branch", rule)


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
    if arguments.tree or arguments.branch or arguments.commits:
        repository = Repository()
        if arguments.tree:
            attempt(report, check_tree, repository, banned)
        for revisions in arguments.commits or []:
            attempt(report, check_commits, repository, revisions, banned)
        if arguments.branch:
            attempt(report, check_branch, repository, banned)
    for location in arguments.text or []:
        attempt(report, check_text, location, banned)


def main():
    warnings.simplefilter("ignore")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    parser = Arguments(prog="scan.py", allow_abbrev=False)
    parser.add_argument("--tree", action="store_true")
    parser.add_argument("--branch", action="store_true")
    parser.add_argument("--commits", metavar="RANGE", action="append")
    parser.add_argument("--text", metavar="FILE", action="append")
    arguments = parser.parse_args()
    if not (
        arguments.tree or arguments.branch or arguments.commits or arguments.text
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
