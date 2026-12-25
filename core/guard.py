import functools
import importlib.util
import posixpath
import re
import shlex
import unicodedata
from pathlib import Path

from core.result import Refused, Unchecked

NEVER_READ = (
    ".env*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*.jks",
    "*.kdbx",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "credentials.json",
)
SECRET_FOLDERS = (".aws", ".ssh", "secrets")
NEVER_READ += SECRET_FOLDERS

FROZEN = (
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "bun.lock",
    "bun.lockb",
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
    "go.sum",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements*.txt",
    "Pipfile",
    "Pipfile.lock",
    "poetry.lock",
    "uv.lock",
    "Gemfile",
    "Gemfile.lock",
    "composer.json",
    "composer.lock",
    "pom.xml",
    "*.gradle",
    "*.gradle.kts",
    "Package.swift",
    "Package.resolved",
    "Podfile",
    "Podfile.lock",
    "pubspec.yaml",
    "pubspec.lock",
    "jest.config.*",
    "vitest.config.*",
    "vitest.workspace.*",
    "vite.config.*",
    "jest.setup.*",
    "vitest.setup.*",
    "bunfig.toml",
    "playwright.config.*",
    "karma.conf.*",
    ".mocharc*",
    "babel.config.*",
    ".babelrc*",
    "tsconfig*.json",
    "webpack.config.*",
    "rollup.config.*",
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    "tox.ini",
    "noxfile.py",
    "conftest.py",
    "sitecustomize.py",
    "usercustomize.py",
    "*.pth",
    "Makefile",
    "makefile",
    "GNUmakefile",
    "CMakeLists.txt",
    "Dockerfile",
    ".gitattributes",
    ".gitmodules",
    ".github",
    ".gitlab-ci.yml",
    ".circleci",
    "node_modules",
)

SCANNER = Path(__file__).resolve().parent.parent / "tools" / "scan.py"


@functools.lru_cache(maxsize=None)
def _scanner():
    spec = importlib.util.spec_from_file_location("sdlc_gate_scan", str(SCANNER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def secret_rule(data):
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    try:
        scan = _scanner()
        found = any(scan.has_secret(line) for line in re.split(r"\r\n?|\n", scan.normalized(text)))
    except Exception:
        raise Unchecked("The secret rules in tools/scan.py could not be used, so nothing was checked.")
    return "secret" if found else None


def _strings(value):
    if isinstance(value, (str, bytes)):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def require_no_secret(data, where):
    for text in _strings(data):
        rule = secret_rule(text)
        if rule:
            raise Refused(
                "A string that looks like a secret was found in %s (rule %s). The content was dropped." % (where, rule)
            )


def _regex(pattern):
    out, at = [], 0
    while at < len(pattern):
        if pattern.startswith("**/", at):
            out.append("(?:.*/)?")
            at += 3
        elif pattern.startswith("**", at):
            out.append(".*")
            at += 2
        elif pattern[at] == "*":
            out.append("[^/]*")
            at += 1
        elif pattern[at] == "?":
            out.append("[^/]")
            at += 1
        else:
            out.append(re.escape(pattern[at]))
            at += 1
    return "".join(out) + r"\Z"


def matches(path, patterns, fold=False):
    flags = re.DOTALL | (re.IGNORECASE if fold else 0)
    name = path.rsplit("/", 1)[-1]
    for pattern in patterns:
        pattern = pattern[2:] if pattern.startswith("./") else pattern
        if pattern.endswith("/"):
            pattern += "**"
        target = path if "/" in pattern else name
        if re.match(_regex(pattern.lstrip("/")), target, flags):
            return True
    return False


REFUSED_MARKS = (
    ("\\", "write / between folders"),
    ("~", "write the path inside the repo, without ~"),
    ("{", "write one line for each name"),
    ("}", "write one line for each name"),
    ("[", "write * in place of the brackets"),
    ("]", "write * in place of the brackets"),
    ("?", "write * in place of ?"),
    ("!", "a line cannot take files out, so list only what is covered"),
)


class BadLine(ValueError):
    pass


def _fold(text):
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold())


def _refusal(line):
    if not line:
        return "an empty line covers nothing, so remove it"
    if line != line.strip():
        return "remove the space at the start or end"
    if any(unicodedata.category(char).startswith("C") for char in line):
        return "remove the control or invisible character"
    if line.startswith("/"):
        return "write ./%s for the root of the repo, or %s for any depth" % ((line.strip("/") or "name",) * 2)
    if line.startswith("#"):
        return "a comment cannot be a line, so remove it"
    for mark, advice in REFUSED_MARKS:
        if mark in line:
            return advice
    return None


def _check_names(names, rooted):
    if not names:
        raise BadLine("name a file or a folder; a line cannot cover the whole repo")
    if any("**" in name and name != "**" for name in names):
        raise BadLine("write one * inside a name")
    if not any(name in ("*", "**") for name in names):
        return
    if names[0] == "**" and not rooted:
        if len(names) == 2 and names[1] not in ("*", "**"):
            raise BadLine("write %s, which already means any depth" % names[1])
        raise BadLine("write the path from the root of the repo, one line for each place")
    raise BadLine("write %s for any depth, or one line for each path from the root" % names[-1])


@functools.lru_cache(maxsize=None)
def meaning(line):
    refusal = _refusal(line)
    if refusal:
        raise BadLine(refusal)
    rooted = line.startswith("./")
    body = line[2:] if rooted else line
    folder_only = body.endswith("/")
    parts = (body[:-1] if folder_only else body).split("/")
    if any(part in (".", "..") for part in parts):
        raise BadLine("write the path from the root of the repo, without . or ..")
    if "" in parts:
        raise BadLine("name a file or a folder, with one / between folders")
    names = list(parts)
    while names and names[-1] in ("*", "**"):
        names.pop()
    _check_names(names, rooted)
    stars = len(parts) - len(names)
    if stars and folder_only:
        raise BadLine("end the line at /** or /*")
    if stars > 1:
        raise BadLine("write %s/** for everything in that folder" % "/".join(names))
    out = "" if rooted or len(parts) > 1 else "(?:.*/)?"
    out += "/".join(re.escape(_fold(name)).replace(r"\*", "[^/]*") for name in names)
    return out + ("/.*" if stars or folder_only else "(?:/.*)?")


@functools.lru_cache(maxsize=None)
def _rules(lines):
    return re.compile("(?:%s)\\Z" % "|".join(meaning(line) for line in lines) if lines else r"(?!)", re.DOTALL)


def covers(path, lines):
    return bool(_rules(tuple(lines)).match(_fold(path)))


INTERPRETED = (".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".mk")


def _words(command):
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _npm_script(words, at, scripts):
    if words[at] not in ("npm", "yarn", "pnpm", "bun"):
        return None
    rest = [w for w in words[at + 1 : at + 3] if not w.startswith("-")]
    if rest[:1] == ["run"] or rest[:1] == ["run-script"]:
        rest = rest[1:]
    return scripts.get(rest[0]) if rest else None


def named_files(command, files, scripts=None, depth=0):
    found, folder = set(), ""
    scripts = scripts or {}
    words = _words(command or "")
    for at, word in enumerate(words):
        if at and words[at - 1] == "cd":
            folder = posixpath.normpath(posixpath.join(folder, word))
            folder = "" if folder == "." else folder
            continue
        if depth < 4 and re.search(r"\s", word):
            found |= named_files(word, files, scripts, depth + 1)
        script = _npm_script(words, at, scripts)
        if script and depth < 4:
            found |= named_files(script, files, scripts, depth + 1)
        candidates = [word, word.split("=", 1)[-1]]
        if at and words[at - 1] == "-m":
            module = word.replace(".", "/")
            candidates += [module + ".py", module + "/__main__.py"]
        for candidate in candidates:
            for start in (folder, ""):
                path = posixpath.normpath(posixpath.join(start, candidate)) if candidate else ""
                if path in files:
                    found.add(path)
    return found


def never_read(path, extra=()):
    return covers(path, NEVER_READ + tuple(extra))


def frozen(path, extra=()):
    return covers(path, FROZEN + tuple(extra))
