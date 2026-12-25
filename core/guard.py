import functools
import importlib.util
import posixpath
import re
import shlex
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
    "**/.aws/**",
    "**/.ssh/**",
    "**/secrets/**",
)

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
    "**/.github/**",
    ".gitlab-ci.yml",
    "**/.circleci/**",
    "**/node_modules/**",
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
    return matches(path, NEVER_READ + tuple(extra), fold=True)


def frozen(path, extra=()):
    return matches(path, FROZEN + tuple(extra), fold=True)
