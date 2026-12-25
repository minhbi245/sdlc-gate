import glob
import os
import re
import shlex

from core import gitio, guard, store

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
GREPS = ("grep", "egrep", "fgrep")
GREP_VALUES = "efmABCdD"
RG_VALUES = "efgtTABCmdMEjr"
GREP_LONG_VALUES = (
    "--regexp", "--file", "--include", "--exclude", "--exclude-dir", "--label", "--max-count", "--context",
    "--after-context", "--before-context", "--directories",
)
RG_LONG_VALUES = (
    "--regexp", "--file", "--glob", "--iglob", "--type", "--type-not", "--type-add", "--max-depth", "--context",
    "--after-context", "--before-context", "--max-count", "--replace", "--encoding", "--threads", "--sort",
    "--sortr", "--color", "--colors", "--max-filesize", "--max-columns", "--pre", "--pre-glob", "--ignore-file",
    "--engine",
)
WALK_LIMIT = 20000


def _patterns(repo):
    extra = []
    for ticket in store.open_tickets(repo, repo.branch()):
        raw = repo.blob(ticket.state["base"], ".sdlc/config.json")
        if raw:
            from core import config

            try:
                extra += config.parse(raw)["never_read"]
            except Exception:
                continue
    return tuple(extra)


def _full(path, cwd):
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))


def _in_state(repo, path, cwd):
    if ".git/sdlc" in path:
        return True
    full = _full(path, cwd)
    state = os.path.realpath(str(repo.state_root))
    return full.lower() == state.lower() or full.lower().startswith(state.lower() + os.sep)


def _secret_file(repo, path, cwd, extra):
    if not path:
        return False
    candidates = [path.lstrip("/")]
    full = _full(path, cwd)
    root = str(repo.root)
    if full.startswith(root + os.sep):
        candidates.append(full[len(root) + 1 :])
    candidates.append(full.lstrip("/"))
    return any(guard.never_read(candidate, extra) for candidate in candidates)


def _files_under(repo, folder, ignored_direct):
    direct = {name for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name))}
    listed = gitio.run(folder, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    if folder == str(repo.root) or folder.startswith(str(repo.root) + os.sep):
        names = {n.decode("utf-8", "surrogateescape") for n in listed.stdout.split(b"\0") if n}
        ignored = gitio.run(folder, ["check-ignore", "-z", "--stdin"], "".join(n + "\0" for n in direct).encode())
        hidden_by_git = {n.decode("utf-8", "surrogateescape") for n in ignored.stdout.split(b"\0") if n}
        return names | (direct if ignored_direct else direct - hidden_by_git), False
    names, seen = set(direct), 0
    for at, _, files in os.walk(folder):
        seen += len(files)
        if seen > WALK_LIMIT:
            return names, True
        names.update(os.path.relpath(os.path.join(at, name), folder) for name in files)
    return names, False


def _left_in(name, excludes, dir_excludes, includes):
    parts = name.split("/")
    if excludes and guard.matches(name, excludes):
        return False
    if any(guard.matches(part, dir_excludes) for part in parts[:-1]):
        return False
    return not includes or guard.matches(name, includes)


def _secrets_in_reach(repo, folder, extra, search):
    names, too_large = _files_under(repo, folder, search["ignored"])
    found = set()
    for name in names:
        hidden = any(part.startswith(".") for part in name.split("/"))
        if hidden and not search["hidden"]:
            continue
        if not os.path.lexists(os.path.join(folder, name)) or not _secret_file(repo, name, folder, extra):
            continue
        if _left_in(name, search["excludes"], search["dir_excludes"], search["includes"]):
            found.add(os.path.basename(name))
    return sorted(found), too_large


def _options(args, values, long_values):
    flags, options, words = [], [], []
    at = 0
    while at < len(args):
        arg = args[at]
        at += 1
        if arg == "--":
            words += args[at:]
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            if not equals and name in long_values and at < len(args):
                value = args[at]
                at += 1
            flags.append(name)
            options.append((name, value))
        elif arg.startswith("-") and len(arg) > 1:
            for index, letter in enumerate(arg[1:], 1):
                flags.append("-" + letter)
                if letter in values:
                    value = arg[index + 1 :]
                    if not value and at < len(args):
                        value = args[at]
                        at += 1
                    options.append(("-" + letter, value))
                    break
        else:
            words.append(arg)
    return flags, options, words


def _search(name, args, piped):
    search = {"excludes": [], "dir_excludes": [], "includes": []}
    if name in GREPS:
        flags, options, words = _options(args, GREP_VALUES, GREP_LONG_VALUES)
        recursive = {"-r", "-R", "--recursive", "--dereference-recursive"}.intersection(flags)
        if not recursive and ("-d", "recurse") not in options and ("--directories", "recurse") not in options:
            return None
        search.update(hidden=True, ignored=True)
        for option, value in options:
            if option == "--exclude":
                search["excludes"].append(value)
            elif option == "--exclude-dir":
                search["dir_excludes"].append(value.rstrip("/"))
            elif option == "--include":
                search["includes"].append(value)
    elif name == "rg":
        flags, options, words = _options(args, RG_VALUES, RG_LONG_VALUES)
        if "--files" in flags:
            return None
        unrestricted = flags.count("-u") + flags.count("--unrestricted")
        search.update(
            hidden=unrestricted > 1 or "--hidden" in flags or "-." in flags,
            ignored=unrestricted > 0 or "--no-ignore" in flags,
        )
        for option, value in options:
            if option in ("-g", "--glob", "--iglob"):
                if value.startswith("!"):
                    search["excludes"].append(value[1:])
                    if value.endswith("/**"):
                        search["dir_excludes"].append(value[1:-3])
                else:
                    search["includes"].append(value)
    else:
        return None
    if not {"-e", "-f", "--regexp", "--file"}.intersection(flags):
        words = words[1:]
    if not words and name == "rg" and piped:
        return None
    search["targets"] = words or ["."]
    return search


def _recursive_search(repo, name, args, cwd, extra, piped):
    search = _search(name, args, piped)
    if not search:
        return None
    for target in search["targets"]:
        found = glob.glob(os.path.join(glob.escape(cwd), target)) if any(c in target for c in "*?[") else []
        for folder in [_full(path, cwd) for path in (found or [target])]:
            if not os.path.isdir(folder):
                continue
            secrets, too_large = _secrets_in_reach(repo, folder, extra, search)
            if secrets:
                pattern = "-g '!%s'" if name == "rg" else "--exclude='%s'"
                return "this recursive search would read %s, which is never read. Add %s and run it again." % (
                    ", ".join(secrets[:5]),
                    " ".join(pattern % secret.replace("'", "'\\''") for secret in secrets[:5]),
                )
            if too_large:
                return "this folder is too large to check for secret files: %s. Search a smaller folder." % folder
    return None


def _tokens(command):
    lexer = shlex.shlex(command.replace("\\\n", " ").replace("\n", " ; ").replace("`", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _segments(tokens):
    segment, before = [], ""
    for token in tokens:
        if token and set(token) <= SEPARATORS:
            if segment:
                yield segment, before
            segment, before = [], token
        else:
            segment.append(token)
    if segment:
        yield segment, before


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
    return word.startswith(("--exclude", "!")) or (at > 0 and segment[at - 1] in ("--exclude", "--exclude-dir"))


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
    for segment, before in _segments(tokens):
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
        reason = _recursive_search(repo, name, args, cwd, extra, before == "|")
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
                found = glob.glob(os.path.join(glob.escape(cwd), piece)) if any(c in piece for c in "*?[") else []
                for path in [piece] + found:
                    plausible = os.path.lexists(os.path.join(cwd, path)) or "/" in path or path.startswith(".env")
                    if plausible and _secret_file(repo, path, cwd, extra):
                        return "%s may hold secrets and is never read." % os.path.basename(path)
    return None


def _grep_tool(repo, given, cwd, extra):
    folder = _full(str(given.get("path") or "."), cwd)
    if not os.path.isdir(folder):
        return None
    pattern = str(given.get("glob") or "")
    excluded = pattern.startswith("!")
    body = pattern[1:]
    listed = body[1:-1].split(",") if body.startswith("{") and body.endswith("}") else [body]
    search = {
        "hidden": True,
        "ignored": False,
        "dir_excludes": [],
        "excludes": listed if excluded else [],
        "includes": [pattern] if pattern and not excluded else [],
    }
    secrets, too_large = _secrets_in_reach(repo, folder, extra, search)
    if secrets:
        return 'this search would read %s, which is never read. Set glob to "!%s" or search a narrower path.' % (
            ", ".join(secrets[:5]),
            secrets[0] if len(secrets) == 1 else "{%s}" % ",".join(secrets[:5]),
        )
    if too_large:
        return "this folder is too large to check for secret files. Search a smaller folder."
    return None


def refuse(repo, tool, given, cwd):
    cwd = cwd or str(repo.root)
    extra = _patterns(repo)
    if tool == "Bash":
        return _bash(repo, str(given.get("command") or ""), cwd, extra)
    path = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "")
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit") and path and _in_state(repo, path, cwd):
        return "the state folder is written by sdlc-gate only."
    names = [path]
    if tool == "Grep" and not str(given.get("glob") or "").startswith("!"):
        names.append(str(given.get("glob") or ""))
    if tool == "Glob":
        names.append(str(given.get("pattern") or ""))
    for name in names:
        if name and _secret_file(repo, name, cwd, extra):
            return "%s may hold secrets and is never read." % os.path.basename(name)
    if tool == "Grep":
        return _grep_tool(repo, given, cwd, extra)
    return None
