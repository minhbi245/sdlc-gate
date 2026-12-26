import os
import re
import shlex

READERS = ("cat", "ls", "head", "tail", "less", "grep", "rg", "wc", "jq", "stat", "file", "diff")
WRAPPERS = (
    "env", "command", "sudo", "nohup", "time", "exec", "xargs", "timeout", "nice", "if", "then", "elif", "else",
    "while", "until", "do",
)
SHELLS = ("sh", "bash", "zsh", "dash", "ksh")
SEPARATORS = set(";&|()")
OWN_INPUT = re.compile(
    r"^([ \t]*sdlc-gate[ \t][^\n;&|<>()`$]*<<[ \t]*'(\w+)'[ \t]*)\n(?:.*?\n)??\2$", re.MULTILINE | re.DOTALL
)
EDITORS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
STATE_ONLY = "the state folder is written by sdlc-gate only."


def _full(path, cwd):
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))


def _in_state(repo, path, cwd):
    if ".git/sdlc" in path:
        return True
    full = _full(path, cwd)
    state = os.path.realpath(str(repo.state_root))
    return full.lower() == state.lower() or full.lower().startswith(state.lower() + os.sep)


def _tokens(command):
    lexer = shlex.shlex(command.replace("\\\n", " ").replace("\n", " ; ").replace("`", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _segments(tokens):
    segment = []
    for token in tokens:
        if token and set(token) <= SEPARATORS:
            if segment:
                yield segment
            segment = []
        else:
            segment.append(token)
    if segment:
        yield segment


def _substitutions(command):
    found, at, quote = [], 0, ""
    while at < len(command):
        char = command[at]
        if char == "\\" and quote != "'":
            at += 2
            continue
        if char == "'" and quote != '"':
            quote = "" if quote else "'"
        elif char == '"' and quote != "'":
            quote = "" if quote else '"'
        elif quote != "'" and command.startswith("$(", at):
            depth, end = 1, at + 2
            while end < len(command) and depth:
                depth += {"(": 1, ")": -1}.get(command[end], 0)
                end += 1
            found.append(command[at + 2 : end - 1] if not depth else command[at + 2 :])
            at = end
            continue
        at += 1
    return found


def _program(segment):
    at = 0
    while at < len(segment):
        word = segment[at]
        name = os.path.basename(word)
        skipped = re.match(r"^[A-Za-z_]\w*=", word) or re.match(r"^\d+(?:\.\d+)?[smhd]?$", word)
        if skipped or name in WRAPPERS or word.startswith("-") or word in ("$", "{", "!"):
            at += 1
            continue
        return name, segment[at + 1 :]
    return "", []


def _is_exclusion(segment, at):
    word = segment[at]
    if word.startswith(("--exclude", "!", "--glob=!", "--iglob=!", "-g!")):
        return True
    return at > 0 and segment[at - 1] in ("--exclude", "--exclude-dir")


def _bash(repo, command, cwd, depth=0):
    command = OWN_INPUT.sub(r"\1", command)
    try:
        tokens = _tokens(command)
    except ValueError:
        if ".git/sdlc" in command:
            return "this command could not be read, and it may write into the state folder."
        return None
    if depth < 3:
        for text in _substitutions(command):
            reason = _bash(repo, text, cwd, depth + 1)
            if reason:
                return reason
    for segment in _segments(tokens):
        name, args = _program(segment)
        if name == "cd" and args:
            cwd = _full(args[0], cwd)
        if depth < 3 and (name in SHELLS or name == "eval"):
            inner = args if name == "eval" else [args[i + 1] for i, a in enumerate(args[:-1]) if re.match(r"^-\w*c$", a)]
            for text in inner:
                reason = _bash(repo, text, cwd, depth + 1)
                if reason:
                    return reason
        redirect = any(">" in token for token in segment)
        if name == "sdlc-gate" or (name in READERS and not redirect):
            continue
        for at, word in enumerate(segment):
            if _is_exclusion(segment, at):
                continue
            pieces = {word, word.split("=", 1)[-1], word.split(":", 1)[-1], word.lstrip("<@")}
            for piece in pieces:
                if not piece or piece.startswith("-") or "\n" in piece:
                    continue
                if _in_state(repo, piece, cwd):
                    return STATE_ONLY
    return None


def refuse(repo, tool, given, cwd):
    cwd = cwd or str(repo.root)
    if tool == "Bash":
        return _bash(repo, str(given.get("command") or ""), cwd)
    path = str(given.get("file_path") or given.get("notebook_path") or "")
    if tool in EDITORS and path and _in_state(repo, path, cwd):
        return STATE_ONLY
    return None
