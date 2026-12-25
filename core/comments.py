import io
import re
import tokenize

DATA_SUFFIXES = (
    ".md", ".markdown", ".rst", ".txt", ".json", ".jsonl", ".ndjson", ".csv", ".tsv", ".xml", ".svg", ".lock",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".snap", ".golden", ".out", ".expected",
)
DATA_NAMES = ("license", "licence", "notice", "authors", "codeowners", "version", "changelog")
KINDS = {
    "py": (".py", ".pyi"),
    "js": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".jsonc", ".json5"),
    "go": (".go",),
    "rust": (".rs",),
    "swift": (".swift",),
    "kotlin": (".kt", ".kts"),
    "java": (".java",),
    "c": (".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx", ".m", ".mm", ".cs"),
    "shell": (".sh", ".bash", ".zsh"),
    "yaml": (".yml", ".yaml"),
    "toml": (".toml",),
    "html": (".html", ".htm"),
    "css": (".css",),
}
_NAMES = r"[\w@/\-]+(?:\s*,\s*[\w@/\-]+)*"
_CODES = r"[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*"
_PY = (
    r"noqa(?::\s*%s)?" % _CODES,
    r"type:\s*ignore(?:\[[\w\-, ]+\])?",
    r"pragma:\s*no (?:cover|branch)",
    r"pylint:\s*(?:disable|enable)(?:-next)?=%s" % _NAMES,
    r"mypy:\s*(?:ignore-errors|(?:disable|enable)-error-code\s*=\s*[\w\-,]+)",
    r"pyright:\s*(?:ignore(?:\[\w+(?:,\s*\w+)*\])?|basic|strict|report\w+=\w+)",
    r"ruff:\s*(?:noqa(?::\s*%s)?|isort:\s*\w+)" % _CODES,
    r"nosec(?: B\d+(?:,\s*B\d+)*)?",
    r"fmt:\s*(?:on|off|skip)",
    r"isort:\s*(?:on|off|skip|skip_file|split)",
    r"-\*-\s*coding:\s*[\w\-.]+\s*-\*-",
    r"coding[:=]\s*[\w\-.]+",
)
_PYTHON_DIRECTIVE = r"(?:%s)" % "|".join(_PY)
DIRECTIVES = {
    "py": (r"%s(?:\s*#\s*%s)*" % (_PYTHON_DIRECTIVE, _PYTHON_DIRECTIVE),),
    "js": (
        r"eslint-(?:disable|enable)(?:-next-line|-line)?(?:\s+%s)?" % _NAMES,
        r"eslint-env\s+%s" % _NAMES,
        r"eslint\s+[\w@/\-]+\s*:\s*(?:off|warn|error|[012])",
        r"global\s+%s" % _NAMES,
        r"@ts-(?:ignore|expect-error|check|nocheck)",
        r"prettier-ignore(?:-start|-end)?",
        r"biome-ignore\s+[\w/]+(?:\([^)]*\))?:\s*\S+",
        r"(?:istanbul|c8|v8) ignore (?:next(?: \d+)?|if|else|file|start|stop)",
        r"[@#]__PURE__",
        r"# sourceMappingURL=\S+",
        r"""webpack\w+:\s*(?:"[^"]*"|'[^']*'|\S+)""",
        r"""/\s*<reference\s+(?:path|types|lib)="[^"]*"\s*/>""",
    ),
    "go": (
        r"go:(?:build|generate|embed|linkname)\s.+",
        r"go:[a-z_]+",
        r"\+build [\w!, ]+",
        r"nolint(?::[\w\-]+(?:,[\w\-]+)*)?",
    ),
    "rust": (r"SAFETY:.*",),
    "swift": (
        r"swiftlint:(?:disable|enable)(?::next|:this|:previous)?(?:\s+\w+)*",
        r"swift-tools-version:\s*[\d.]+",
        r"swiftformat:(?:disable|enable)(?::next|:this)?(?:\s+\w+)*",
    ),
    "kotlin": (r"noinspection\s+\w+(?:,\s*\w+)*", r"ktlint-(?:disable|enable)(?:\s+[\w\-:]+)*", r"@formatter:(?:on|off)"),
    "java": (r"noinspection\s+\w+(?:,\s*\w+)*", r"NOSONAR", r"@formatter:(?:on|off)", r"CHECKSTYLE[:.](?:ON|OFF)(?::\s*\w+)?"),
    "c": (
        r"clang-format (?:on|off)",
        r"NOLINT(?:NEXTLINE|BEGIN|END)?(?:\([\w\-.,*]+\))?",
        r"IWYU pragma: (?:export|keep|begin_exports|end_exports|private)",
    ),
    "shell": (r"shellcheck(?:\s+(?:disable=SC\d+(?:,SC\d+)*|enable=[\w\-]+|source=\S+|source-path=\S+|shell=\w+))+",),
    "yaml": (r"yaml-language-server:\s*\$schema=\S+", r"yamllint (?:disable|enable)(?:-line|-file)?(?:\s+rule:[\w\-]+)*"),
    "toml": (r":schema\s+\S+",),
    "ignore": (),
    "html": (r"\[if\b[^\]]*\]>.*<!\[endif\]", r"<!\[endif\]", r"\[if\b[^\]]*\]><!"),
    "css": (
        r"stylelint-(?:disable|enable)(?:-next-line|-line)?(?:\s+%s)?" % _NAMES,
        r"autoprefixer:\s*(?:on|off|ignore next|grid(?::\s*\w+)?)",
    ),
}
LICENSE_LINE = re.compile(
    r"SPDX-License-Identifier:\s*\S+|copyright\s*(?:\(c\)|©)|(?:copyright|©)\s*\d{4}"
    r"|licensed (?:under|to)\b|\b(?:MIT|Apache|BSD|GPL|LGPL|AGPL|MPL|ISC)\b[^\n]*\blicen[sc]e",
    re.IGNORECASE,
)


def kind_of(path, text):
    name = path.rsplit("/", 1)[-1].lower()
    for kind, suffixes in KINDS.items():
        if name.endswith(suffixes):
            return kind
    if name.endswith(DATA_SUFFIXES) or name in DATA_NAMES:
        return "data"
    if name in (".gitignore", ".dockerignore", ".npmignore", ".editorconfig"):
        return "ignore"
    first = text.split("\n", 1)[0]
    if first.startswith("#!"):
        if "python" in first:
            return "py"
        if re.search(r"\b(?:ba|z|da)?sh\b", first):
            return "shell"
        if re.search(r"\b(?:node|deno|bun)\b", first):
            return "js"
    return None


def _python(text):
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, ValueError):
        return None
    return [(t.start[0], t.end[0], t.string) for t in tokens if t.type == tokenize.COMMENT]


def _quoted(text, at, quote, escapes=True, lines=False):
    start = at
    at += len(quote)
    while at < len(text):
        if escapes and text[at] == "\\":
            at += 2
            continue
        if text.startswith(quote, at):
            return at + len(quote)
        if len(quote) == 1 and quote != "`" and not lines and text[at] == "\n":
            return start + 1
        at += 1
    return at


def _template(text, at, found):
    at += 1
    while at < len(text):
        if text[at] == "\\":
            at += 2
        elif text[at] == "`":
            return at + 1
        elif text.startswith("${", at):
            at = _code(text, at + 2, "js", found, closing=True)
        else:
            at += 1
    return at


def _regex_end(text, at):
    in_class = False
    at += 1
    while at < len(text) and text[at] != "\n":
        if text[at] == "\\":
            at += 2
            continue
        if text[at] == "[":
            in_class = True
        elif text[at] == "]":
            in_class = False
        elif text[at] == "/" and not in_class:
            return at + 1
        at += 1
    return None


def _regex_may_start(text, at):
    if text[at - 1 : at] == "<" or text[at + 1 : at + 2] == ">":
        return False
    before = text[max(0, at - 40) : at].rstrip()
    if not before:
        return True
    if before.endswith(("++", "--")) or re.search(r"[\w$)\]]!$", before):
        return False
    if before[-1] in "(,=:[!&|?{};+-*%<>~^":
        return True
    return bool(re.search(r"\b(?:return|typeof|case|in|of|delete|void|throw|new|yield|await|else|do)$", before))


def _code(text, at, kind, found, closing=False):
    depth = 0
    while at < len(text):
        char = text[at]
        if char == "/" and text.startswith("//", at) and kind != "css":
            end = text.find("\n", at)
            end = len(text) if end < 0 else end
            found.append((at, end))
            at = end
        elif char == "/" and text.startswith("/*", at):
            nested, end = 1, at + 2
            while end < len(text) and nested:
                if text.startswith("*/", end):
                    nested -= 1
                    end += 2
                elif kind in ("rust", "swift", "kotlin") and text.startswith("/*", end):
                    nested += 1
                    end += 2
                else:
                    end += 1
            found.append((at, end))
            at = end
        elif char == "/" and kind == "js" and _regex_may_start(text, at):
            at = _regex_end(text, at) or at + 1
        elif kind == "rust" and char == "r" and re.match(r'r#*"', text[at : at + 12]) and not (at and (text[at - 1].isalnum() and text[at - 1] != "b")):
            hashes = re.match(r'r(#*)"', text[at : at + 260]).group(1)
            end = text.find('"' + hashes, at + len(hashes) + 2)
            at = len(text) if end < 0 else end + len(hashes) + 1
        elif kind == "c" and text.startswith('R"', at):
            open_at = text.find("(", at)
            mark = ")" + text[at + 2 : open_at] + '"'
            end = text.find(mark, open_at)
            at = len(text) if open_at < 0 or end < 0 else end + len(mark)
        elif char == '"' and text.startswith('"""', at) and kind in ("swift", "kotlin", "java", "c"):
            at = _quoted(text, at, '"""', escapes=kind != "kotlin")
        elif char == '"':
            at = _quoted(text, at, '"', lines=kind == "rust")
        elif char == "'" and kind == "rust":
            literal = re.match(r"'(?:\\[^\n']+|[^\\\n'])'", text[at : at + 14])
            at += len(literal.group(0)) if literal else 1
        elif char == "'" and kind == "c" and at and text[at - 1].isalnum() and text[at + 1 : at + 2].isalnum():
            at += 1
        elif char == "'" and kind != "swift":
            at = _quoted(text, at, "'")
        elif char == "`" and kind == "js":
            at = _template(text, at, found)
        elif char == "`" and kind == "go":
            at = _quoted(text, at, "`", escapes=False)
        elif closing and char == "{":
            depth += 1
            at += 1
        elif closing and char == "}":
            if not depth:
                return at + 1
            depth -= 1
            at += 1
        else:
            at += 1
    return at


def _spans(text, offsets):
    result = []
    for start, end in offsets:
        first = text.count("\n", 0, start) + 1
        result.append((first, first + text.count("\n", start, end), text[start:end]))
    return result


def _c_like(text, kind):
    found = []
    _code(text, 0, kind, found)
    return _spans(text, found)


def _arithmetic_end(text, at):
    depth = 0
    while at < len(text):
        if text[at] == "(":
            depth += 1
        elif text[at] == ")":
            depth -= 1
            if not depth:
                return at + 1 if text[at - 1] == ")" else None
        at += 1
    return None


def _shell_text(text, at, found, mark):
    while at < len(text):
        if text[at] == "\\":
            at += 2
        elif text[at] == mark:
            return at + 1
        elif mark == '"' and text.startswith("$((", at) and _arithmetic_end(text, at + 1):
            at = _arithmetic_end(text, at + 1)
        elif mark == '"' and text.startswith("$(", at):
            at = _shell_code(text, at + 2, found, ")")
        elif mark == '"' and text[at] == "`":
            at = _shell_code(text, at + 1, found, "`")
        else:
            at += 1
        if at is None:
            return None
    return None


def _shell_code(text, at, found, closing):
    waiting, depth, cases = [], 0, 0
    while at is not None and at < len(text):
        char = text[at]
        if closing == "`" and char == "`":
            return at + 1
        if closing == ")" and char == ")" and not depth and not cases:
            return None if waiting else at + 1
        arithmetic = None
        if text.startswith(("((", "$(("), at):
            arithmetic = _arithmetic_end(text, at + text.startswith("$((", at))
        if arithmetic:
            at = arithmetic
        elif char == "\\":
            at += 2
        elif text.startswith("$'", at):
            at = _shell_text(text, at + 2, found, "'")
        elif char == "'":
            end = text.find("'", at + 1)
            at = None if end < 0 else end + 1
        elif char == '"':
            at = _shell_text(text, at + 1, found, '"')
        elif text.startswith("$(", at):
            at = _shell_code(text, at + 2, found, ")")
        elif char == "`":
            at = _shell_code(text, at + 1, found, "`")
        elif char in "()":
            depth += 1 if char == "(" else -1 if depth else 0
            at += 1
        elif closing and _word(text, at) in ("case", "esac"):
            cases = max(0, cases + (1 if _word(text, at) == "case" else -1))
            at += 4
        elif char == "#" and (at == 0 or text[at - 1] in " \t\n;|&()" or closing == text[at - 1] == "`"):
            end = text.find("\n", at)
            end = len(text) if end < 0 else end
            if closing == "`" and 0 <= text.find("`", at) < end:
                end = text.find("`", at)
            found.append((at, end))
            at = end
        elif text.startswith("<<<", at):
            at += 3
        elif text.startswith("<<", at):
            doc = re.match(r"<<-?\s*\\?['\"]?([A-Za-z_]\w*)['\"]?", text[at:])
            if doc:
                waiting.append(doc.group(1))
                at += len(doc.group(0))
            else:
                at += 2
        elif char == "\n" and waiting:
            at += 1
            while waiting:
                word = waiting.pop(0)
                end = re.compile(r"^\t*%s$" % re.escape(word), re.MULTILINE).search(text, at)
                if not end:
                    return None
                at = end.end()
        else:
            at += 1
    return None if closing or waiting else at


def _word(text, at):
    before = text[max(0, at - 200) : at].rstrip(" \t")
    if before and before[-1] not in "\n;|&(){`!" and not re.search(r"(?<![\w\-])(?:then|do|else|elif|if|while|until|time)\Z", before):
        return None
    found = re.match(r"(?:case|esac)(?![\w\-./=])", text[at : at + 5])
    return found.group(0) if found else None


def _shell(text):
    found = []
    return None if _shell_code(text, 0, found, None) is None else _spans(text, found)


def _ignore_lines(text):
    return [(number, number, line) for number, line in enumerate(text.split("\n"), 1) if line.startswith("#")]


def _hash_lines(text, kind):
    found, block_indent, multi = [], None, None
    for number, line in enumerate(text.split("\n"), 1):
        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if not line.strip() or indent > block_indent:
                continue
            block_indent = None
        at, quote = 0, multi
        while at < len(line):
            if quote:
                if quote == '"' and line[at] == "\\" or quote == '"""' and line[at] == "\\":
                    at += 2
                    continue
                if line.startswith(quote, at):
                    at += len(quote)
                    quote = None
                    continue
                at += 1
            elif kind == "toml" and (line.startswith('"""', at) or line.startswith("'''", at)):
                quote = line[at : at + 3]
                at += 3
            elif line[at] in "\"'" and (kind == "toml" or at == 0 or line[at - 1] in " \t[{,:-"):
                quote = line[at]
                at += 1
            elif line[at] == "#" and (kind == "toml" or at == 0 or line[at - 1] in " \t"):
                found.append((number, number, line[at:]))
                line = line[:at]
                break
            else:
                at += 1
        multi = quote if quote and len(quote) == 3 else None
        if kind == "yaml" and re.search(r"(?:^|[:\-])\s*[|>][+\-0-9]*\s*$", line):
            block_indent = indent
    return found


def _html(text):
    found, at = [], 0
    pattern = re.compile(r"<!--|<(script|style)\b[^>]*>", re.IGNORECASE)
    while True:
        hit = pattern.search(text, at)
        if not hit:
            return found
        if hit.group(0) == "<!--":
            end = text.find("-->", hit.end())
            end = len(text) if end < 0 else end + 3
            found += _spans(text, [(hit.start(), end)])
        else:
            close = re.compile(r"</%s\s*>" % hit.group(1), re.IGNORECASE).search(text, hit.end())
            end = len(text) if not close else close.start()
            shift = text.count("\n", 0, hit.end())
            inner = _c_like(text[hit.end() : end], "js" if hit.group(1).lower() == "script" else "css")
            found += [(a + shift, b + shift, c) for a, b, c in inner]
        at = end


def comments_in(kind, text):
    if kind == "py":
        return _python(text)
    if kind == "shell":
        return _shell(text)
    if kind == "ignore":
        return _ignore_lines(text)
    if kind in ("yaml", "toml"):
        return _hash_lines(text, kind)
    if kind == "html":
        return _html(text)
    return _c_like(text, kind)


def _inner(body):
    body = body.strip()
    for opening, closing in (("<!--", "-->"), ("/*", "*/"), ("//", ""), ("#", "")):
        if body.startswith(opening):
            body = body[len(opening) :]
            if closing and body.endswith(closing):
                body = body[: -len(closing)]
            break
    return body.strip()


def _directive(kind, comment, lines, covered):
    start, end, body = comment
    if not any(re.fullmatch(pattern, _inner(body), re.DOTALL) for pattern in DIRECTIVES[kind]):
        return False
    if kind != "rust":
        return True
    after = end + 1
    while after <= len(lines) and (after in covered or not lines[after - 1].strip()):
        after += 1
    return any(re.search(r"\bunsafe\b", line) for line in lines[start - 1 : start] + lines[after - 1 : after])


def _license_block(lines, found):
    covered = set()
    for start, end, _ in found:
        covered.update(range(start, end + 1))
    first = 2 if lines and lines[0].startswith("#!") else 1
    block = set()
    while first + len(block) in covered:
        block.add(first + len(block))
    text = "\n".join(lines[number - 1] for number in sorted(block))
    return block if LICENSE_LINE.search(text) else set()


def check(path, text, added, is_new):
    kind = kind_of(path, text)
    if kind == "data":
        return [], False
    if kind is None:
        return [], True
    found = comments_in(kind, text)
    if found is None:
        return [], True
    lines = text.split("\n")
    covered = {number for start, end, _ in found for number in range(start, end + 1)}
    header = _license_block(lines, found) if is_new else set()
    problems = []
    for comment in found:
        start, end, body = comment
        if not added.intersection(range(start, end + 1)) or (start == 1 and body.startswith("#!")):
            continue
        if start in header or _directive(kind, comment, lines, covered):
            continue
        problems.append("%s:%d" % (path, start))
    return problems, False
