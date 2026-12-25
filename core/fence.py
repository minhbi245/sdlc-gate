import glob
import os
import re
import shlex

from core import guard, store
from core.result import Refused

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
GIT_VALUE_OPTIONS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env")


def _patterns(repo):
    extra = []
    for ticket in store.open_tickets(repo, repo.branch()):
        raw = repo.blob(ticket.state["base"], ".sdlc/config.json")
        if raw:
            from core import config

            extra += config.parse(raw)["never_read"]
    return tuple(extra)


def _full(path, cwd):
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))


def _in_state(repo, path, cwd):
    if ".git/sdlc" in path:
        return True
    full = _full(path, cwd)
    state = os.path.realpath(str(repo.state_root))
    return full.lower() == state.lower() or full.lower().startswith(state.lower() + os.sep)


def _inside(folder, root):
    return folder.lower() == root.lower() or folder.lower().startswith(root.lower() + os.sep)


def _secret_path(repo, full, extra):
    root = str(repo.root)
    if _inside(full, root):
        return len(full) > len(root) and guard.never_read(full[len(root) + 1 :], extra)
    outside = full.lstrip("/")
    return guard.never_read(outside) or bool(extra) and guard.matches(outside, extra, fold=True)


def _secret_file(repo, path, cwd, extra):
    if not path:
        return False
    joined = os.path.join(cwd, os.path.expanduser(path))
    named = os.path.join(os.path.realpath(os.path.dirname(joined)), os.path.basename(joined))
    if any(_secret_path(repo, full, extra) for full in (_full(path, cwd), named)):
        return True
    relative = os.path.normpath(path)
    if path.startswith(("/", "~")) or relative in (".", "..") or relative.startswith(".." + os.sep):
        return False
    return _inside(_full(path, cwd), str(repo.root)) and guard.never_read(relative, extra)


def _read_as_a_path(word, cwd, extra):
    folders = tuple("**/%s/**" % name for name in guard.SECRET_FOLDERS)
    if guard.matches(word, guard.NEVER_READ + folders + extra, fold=True):
        return True
    joined = os.path.join(cwd, word)
    parent = os.path.dirname(word.rstrip("/"))
    return os.path.lexists(joined) or bool(parent) and os.path.isdir(os.path.join(cwd, parent))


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


def _git_push(args):
    at = 0
    while at < len(args):
        if args[at] in GIT_VALUE_OPTIONS:
            at += 2
        elif args[at].startswith("-"):
            at += 1
        else:
            return args[at] in ("push", "send-pack")
    return False


def _gh_write(args):
    words = [a for a in args if not a.startswith("-")]
    if "pr" in words and ("create" in words or "merge" in words):
        return "gh pr create and gh pr merge"
    if "api" not in words:
        return None
    method, has_field = None, False
    for index, arg in enumerate(args):
        if arg in ("-X", "--method") and index + 1 < len(args):
            method = args[index + 1].upper()
        elif arg.startswith("--method="):
            method = arg.split("=", 1)[1].upper()
        elif arg.startswith("-X") and len(arg) > 2:
            method = arg[2:].lstrip("=").upper()
        elif re.match(r"^(-f|-F|--field|--raw-field|--input)", arg):
            has_field = True
    if (method and method != "GET") or (has_field and method != "GET") or "graphql" in words:
        return "gh api calls that write"
    return None


def _is_exclusion(segment, at):
    word = segment[at]
    if word.startswith(("--exclude", "!", "--glob=!", "--iglob=!", "-g!")):
        return True
    return at > 0 and segment[at - 1] in ("--exclude", "--exclude-dir")


def _bash(repo, command, cwd, extra, depth=0):
    command = OWN_INPUT.sub(r"\1", command)
    try:
        tokens = _tokens(command)
    except ValueError:
        if re.search(r"\bpush\b|\bgh\b|\.git/sdlc|\.env", command):
            return "this command could not be read, and it may push, call gh or touch protected files."
        return None
    if depth < 3:
        for text in _substitutions(command):
            reason = _bash(repo, text, cwd, extra, depth + 1)
            if reason:
                return reason
    for segment in _segments(tokens):
        name, args = _program(segment)
        if name == "cd" and args:
            cwd = _full(args[0], cwd)
        if name == "git" and _git_push(args):
            return "git push is refused while a ticket is open. A person pushes."
        if name == "gh":
            what = _gh_write(args)
            if what:
                return "%s is refused while a ticket is open." % what
        if depth < 3 and (name in SHELLS or name == "eval"):
            inner = args if name == "eval" else [args[i + 1] for i, a in enumerate(args[:-1]) if re.match(r"^-\w*c$", a)]
            for text in inner:
                reason = _bash(repo, text, cwd, extra, depth + 1)
                if reason:
                    return reason
        redirect = any(">" in token for token in segment)
        for at, word in enumerate(segment):
            if _is_exclusion(segment, at):
                continue
            pieces = {word, word.split("=", 1)[-1], word.split(":", 1)[-1], word.lstrip("<@")}
            for piece in pieces:
                if not piece or piece.startswith("-") or "\n" in piece:
                    continue
                if _in_state(repo, piece, cwd) and name != "sdlc-gate" and (name not in READERS or redirect):
                    return "the state folder is written by sdlc-gate only."
                expanded = any(c in piece for c in "*?[") and "'%s'" % piece not in command and '"%s"' % piece not in command
                found = glob.glob(os.path.join(glob.escape(cwd), piece)) if expanded else []
                for path in [piece] + found:
                    plausible = os.path.lexists(os.path.join(cwd, path)) or "/" in path or path.startswith(".env")
                    if plausible and _secret_file(repo, path, cwd, extra) and _read_as_a_path(path, cwd, extra):
                        return "%s may hold secrets and is never read." % os.path.basename(path.rstrip("/"))
    return None


def _only_the_gate(command):
    command = OWN_INPUT.sub(r"\1", command)
    if "$(" in command or "`" in command:
        return False
    try:
        tokens = _tokens(command)
    except ValueError:
        return False
    if any("<" in token or ">" in token for token in tokens):
        return False
    return all(_program(segment)[0] in ("sdlc-gate", "cd") for segment in _segments(tokens))


def refuse(repo, tool, given, cwd):
    cwd = cwd or str(repo.root)
    try:
        extra = _patterns(repo)
    except Refused as problem:
        if tool == "Bash" and _only_the_gate(str(given.get("command") or "")):
            return None
        return problem.reason
    if tool == "Bash":
        return _bash(repo, str(given.get("command") or ""), cwd, extra)
    path = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "")
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit") and path and _in_state(repo, path, cwd):
        return "the state folder is written by sdlc-gate only."
    names = [path]
    if tool == "Glob":
        names.append(str(given.get("pattern") or ""))
    for name in names:
        if name and _secret_file(repo, name, cwd, extra):
            return "%s may hold secrets and is never read." % os.path.basename(name)
    if tool != "Grep":
        return None
    pattern = str(given.get("glob") or "")
    if pattern and not pattern.startswith("!") and _secret_file(repo, pattern, cwd, extra):
        return "%s may hold secrets and is never read." % os.path.basename(pattern)
    return None
