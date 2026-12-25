import glob
import os
import re
import shlex

from core import gitio, guard, store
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
GREPS = ("grep", "egrep", "fgrep", "ggrep")
GREP_VALUES = "efmABCdD"
RG_VALUES = "efgtTABCmMdEjr"
GREP_SHORT = frozenset("-" + c for c in "EFGPefiywxzsvVmbnHhoqlLcrRIaABCdDUTZJMOpSXu0123456789")
RG_SHORT = frozenset("-" + c for c in "efzsEFivxmUPSajwLg.dtTuABbChnNM0opqrHIclV")
GREP_LONG_VALUES = frozenset(
    "--" + n for n in (
        "regexp file include exclude exclude-dir include-dir exclude-from label max-count context after-context "
        "before-context directories devices binary-files group-separator"
    ).split()
)
GREP_LONG = GREP_LONG_VALUES | frozenset(
    "--" + n for n in (
        "extended-regexp fixed-strings basic-regexp perl-regexp ignore-case no-ignore-case word-regexp line-regexp "
        "null-data no-messages invert-match version help byte-offset line-number line-buffered with-filename "
        "no-filename only-matching quiet silent text recursive dereference-recursive files-without-match "
        "files-with-matches count initial-tab null no-group-separator color colour binary mmap decompress "
        "bz2decompress lzma xz"
    ).split()
)
RG_LONG_VALUES = frozenset(
    "--" + n for n in (
        "regexp file pre pre-glob dfa-size-limit encoding engine max-count regex-size-limit threads glob iglob "
        "ignore-file max-depth maxdepth max-filesize type type-not type-add type-clear after-context before-context "
        "color colors context context-separator field-context-separator field-match-separator hostname-bin "
        "hyperlink-format max-columns path-separator replace sort sortr generate"
    ).split()
)
RG_LONG = RG_LONG_VALUES | frozenset(
    "--" + n for n in (
        "search-zip case-sensitive crlf fixed-strings ignore-case invert-match line-regexp mmap multiline "
        "multiline-dotall no-unicode null-data pcre2 smart-case stop-on-nonmatch text word-regexp "
        "auto-hybrid-regex no-pcre2-unicode binary follow glob-case-insensitive hidden ignore-file-case-insensitive "
        "no-follow-any no-ignore no-ignore-dot no-ignore-exclude no-ignore-files no-ignore-global "
        "no-ignore-parent no-ignore-vcs no-require-git one-file-system unrestricted block-buffered byte-offset "
        "column heading help include-zero line-buffered line-number no-line-number max-columns-preview null "
        "only-matching passthru pretty quiet trim vimgrep with-filename no-filename sort-files count count-matches "
        "files-with-matches files-without-match json debug no-ignore-messages no-messages stats trace files "
        "no-config pcre2-version type-list version no-heading no-column no-mmap no-pre no-search-zip no-crlf "
        "no-encoding no-fixed-strings no-multiline no-multiline-dotall no-trim no-stats no-text no-binary no-follow "
        "no-max-columns-preview no-pcre2 no-block-buffered no-line-buffered no-byte-offset no-include-zero "
        "no-hidden no-json no-context-separator no-auto-hybrid-regex no-one-file-system "
        "no-glob-case-insensitive no-ignore-file-case-insensitive ignore ignore-dot ignore-exclude ignore-files "
        "ignore-global ignore-messages ignore-parent ignore-vcs messages require-git unicode pcre2-unicode"
    ).split()
)
RG_LISTS_ONLY = frozenset(("--files", "--help", "-h", "--version", "-V", "--type-list", "--pcre2-version", "--generate"))
RG_NOT_IGNORING = frozenset(("--no-ignore", "--no-ignore-dot", "--no-ignore-exclude", "--no-ignore-parent", "--no-ignore-vcs"))
RG_OTHER_FILTERS = frozenset(
    ("-t", "-T", "--type", "--type-not", "--type-add", "--type-clear", "--ignore-file", "--pre", "--pre-glob")
)
OPTION_VARIABLES = ("RIPGREP_CONFIG_PATH=", "GREP_OPTIONS=")
PLAIN = re.compile(r"[A-Za-z0-9._\-/*]+\Z")
BRACED = re.compile(r"\{([A-Za-z0-9._\-/*]+(?:,[A-Za-z0-9._\-/*]+)*)\}\Z")
WALK_LIMIT = 20000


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
    if guard.matches(word, guard.NEVER_READ + extra, fold=True):
        return True
    joined = os.path.join(cwd, word)
    parent = os.path.dirname(word.rstrip("/"))
    return os.path.lexists(joined) or bool(parent) and os.path.isdir(os.path.join(cwd, parent))


def _ignored_folder(repo, folder):
    root = str(repo.root)
    if folder == root:
        return False
    return gitio.run(root, ["check-ignore", "-q", "--", os.path.relpath(folder, root)]).returncode == 0


def _walk(folder, follow, root):
    names, outside, visited = set(), 0, set()
    for at, folders, files in os.walk(folder, followlinks=follow):
        real = os.path.realpath(at) if follow else at
        if follow:
            if real in visited:
                folders[:] = []
                continue
            visited.add(real)
        links = [name for name in folders if os.path.islink(os.path.join(at, name))]
        folders[:] = [name for name in folders if name != ".git"]
        if not _inside(real, root):
            outside += len(files) + len(links)
            if outside > WALK_LIMIT:
                return names, True
        below = os.path.relpath(at, folder)
        prefix = "" if below == "." else below + "/"
        names.update(prefix + name for name in files + links)
    return names, False


def _files_under(repo, folder, search):
    root = str(repo.root)
    if not _inside(folder, root) or search["ignored"] or _ignored_folder(repo, folder):
        return _walk(folder, search["follow"], root)
    args = ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    if not search["global"]:
        args = ["-c", "core.excludesFile=/dev/null", *args]
    listed = gitio.run(folder, args).stdout
    names, too_large = set(), False
    for name in (n.decode("utf-8", "surrogateescape").rstrip("/") for n in listed.split(b"\0") if n):
        path = os.path.join(folder, name)
        if os.path.isdir(path) and (search["follow"] or not os.path.islink(path)):
            below, large = _walk(path, search["follow"], root)
            names.update("%s/%s" % (name, inner) for inner in below)
            too_large = too_large or large
        names.add(name)
    return names, too_large


def _brought_back(folder, parts):
    prefixes = ["/".join(parts[: at + 1]) for at, part in enumerate(parts) if part.startswith(".")]
    asked = "".join(prefix + "\0" for prefix in prefixes).encode("utf-8", "surrogateescape")
    done = gitio.run(folder, ["check-ignore", "--no-index", "-v", "-n", "-z", "--stdin"], asked)
    patterns = done.stdout.split(b"\0")[2::4]
    return len(patterns) == len(prefixes) and all(pattern.startswith(b"!") for pattern in patterns)


def _brings_back(path):
    try:
        with open(path, "rb") as handle:
            return any(line.startswith(b"!") for line in handle.read(65536).splitlines())
    except OSError:
        return False


def _has_negating_ignore_file(folder, names):
    at, places = folder, []
    while True:
        places += [os.path.join(at, ".ignore"), os.path.join(at, ".rgignore")]
        if os.path.dirname(at) == at:
            break
        at = os.path.dirname(at)
    places += [os.path.join(folder, n) for n in names if os.path.basename(n) in (".ignore", ".rgignore")]
    return any(_brings_back(place) for place in places)


def _excluded(parts, search):
    named = parts if search["program"] == "rg" else parts[-1:]
    if any(guard.matches(part, search["excludes"]) for part in named):
        return True
    return any(guard.matches(part, search["dir_excludes"]) for part in parts[:-1])


def _included(full, includes):
    parts = full.lstrip("/").split("/")
    return any(guard.matches("/".join(parts[at:]), includes, fold=True) for at in range(len(parts)))


def _secrets_in_reach(repo, folder, extra, search):
    names, too_large = _files_under(repo, folder, search)
    if search["program"] == "rg" and not (search["hidden"] and search["ignored"]) and _has_negating_ignore_file(folder, names):
        search = dict(search, hidden=True, ignored=True)
        names, too_large = _files_under(repo, folder, search)
    found = []
    for name in sorted(names):
        parts = name.split("/")
        full = os.path.join(folder, name)
        if _excluded(parts, search) or search["includes"] and not _included(full, search["includes"]):
            continue
        if not os.path.lexists(full) or os.path.isdir(full) and not os.path.islink(full):
            continue
        if search["follow"] or os.path.islink(full):
            full = os.path.realpath(full)
        if not _secret_path(repo, full, extra):
            continue
        if search["hidden"] or not any(part.startswith(".") for part in parts) or _brought_back(folder, parts):
            found.append(name)
    return found, too_large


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


def _configured(variable, cwd):
    path = os.environ.get(variable)
    if not path:
        return []
    try:
        with open(os.path.join(cwd, path), encoding="utf-8", errors="replace") as handle:
            lines = handle.read(65536).splitlines()
    except OSError:
        return []
    args = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    kept = []
    for arg in args:
        if kept and kept[-1] in ("-g", "--glob", "--iglob") and arg.startswith("!"):
            kept.pop()
        elif not arg.startswith(("--glob=!", "--iglob=!", "-g!")):
            kept.append(arg)
    return kept


def _reach(program, **given):
    search = {"program": program, "hidden": False, "ignored": False, "follow": False, "global": True}
    search.update(includes=[], excludes=[], dir_excludes=[])
    search.update(given)
    return search


def _everything(search):
    search.update(hidden=True, ignored=True, includes=[], excludes=[], dir_excludes=[])


def _plain_names(values):
    out = []
    for value in values:
        value = value[3:] if value.startswith("**/") else value
        if "/" not in value:
            out.append(value)
    return out


def _grep_search(args, forced):
    flags, options, words = _options(args, GREP_VALUES, GREP_LONG_VALUES)
    unknown = forced or any(f not in (GREP_LONG if f.startswith("--") else GREP_SHORT) for f in flags)
    recursive = {"-r", "-R", "--recursive", "--dereference-recursive"}.intersection(flags)
    if not (unknown or recursive or ("-d", "recurse") in options or ("--directories", "recurse") in options):
        return None, flags, words
    follow = bool({"-R", "-S", "--dereference-recursive"}.intersection(flags))
    search = _reach("grep", hidden=True, ignored=True, follow=follow)
    given = {kind: [v for o, v in options if o == "--" + kind] for kind in ("include", "exclude", "exclude-dir")}
    filters = [value for values in given.values() for value in values]
    mixed = given["include"] and given["exclude"]
    if unknown or "--exclude-from" in flags or mixed or not all(PLAIN.match(v) for v in filters):
        _everything(search)
        if unknown:
            words = words + ["."]
    else:
        search["includes"] = given["include"]
        search["excludes"] = [v for v in given["exclude"] if "/" not in v]
        search["dir_excludes"] = [v for v in given["exclude-dir"] if "/" not in v]
    return search, flags, words


def _rg_search(args, forced):
    flags, options, words = _options(args, RG_VALUES, RG_LONG_VALUES)
    unknown = forced or any(f not in (RG_LONG if f.startswith("--") else RG_SHORT) for f in flags)
    if RG_LISTS_ONLY.intersection(flags) and not unknown:
        return None, flags, words
    unrestricted = flags.count("-u") + flags.count("--unrestricted")
    search = _reach(
        "rg",
        hidden=unrestricted > 1 or "--hidden" in flags or "-." in flags,
        ignored=unrestricted > 0 or bool(RG_NOT_IGNORING.intersection(flags)),
        follow="-L" in flags or "--follow" in flags,
    )
    search["global"] = "--no-ignore-global" not in flags
    globs = [value for option, value in options if option in ("-g", "--glob", "--iglob")]
    positive = [g for g in globs if not g.startswith("!")]
    negative = [g[1:] for g in globs if g.startswith("!")]
    excluded = []
    for value in negative:
        braced = BRACED.match(value)
        excluded += braced.group(1).split(",") if braced else [value]
    plain = all(PLAIN.match(v) for v in positive + excluded)
    if unknown or RG_OTHER_FILTERS.intersection(flags) or not plain or (positive and negative):
        _everything(search)
        if unknown:
            words = words + ["."]
    elif positive:
        search.update(includes=positive, hidden=True, ignored=True)
    else:
        search["excludes"] = _plain_names(excluded)
    return search, flags, words


def _search(name, args, cwd, piped, forced):
    if name in GREPS:
        search, flags, words = _grep_search(os.environ.get("GREP_OPTIONS", "").split() + args, forced)
    elif name == "rg":
        configured = [] if "--no-config" in args else _configured("RIPGREP_CONFIG_PATH", cwd)
        search, flags, words = _rg_search(configured + args, forced)
    else:
        return None
    if not search:
        return None
    if not {"-e", "-f", "--regexp", "--file"}.intersection(flags):
        words = words[1:]
    if not words and name == "rg" and piped:
        return None
    search["targets"] = words or ["."]
    return search


def _plain_form(name):
    return re.sub(r"\*{2,}", "*", re.sub(r"[^A-Za-z0-9._\-]", "*", name))


def _unfiltered(search):
    return dict(search, includes=[], excludes=[], dir_excludes=[])


def _exclusions(names, extra):
    found = {}
    for name in names:
        parts = name.split("/")
        for at in range(1, len(parts)):
            if guard.never_read("/".join(parts[:at]) + "/\0", extra):
                found[(_plain_form(parts[at - 1]), True)] = True
                break
        else:
            found[(_plain_form(parts[-1]), False)] = True
    return list(found)


def _listed(names):
    more = ", and %d more" % (len(names) - 5) if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def _recursive_search(repo, name, args, cwd, extra, piped, forced):
    search = _search(name, args, cwd, piped, forced)
    if not search:
        return None
    folders = []
    for target in search["targets"]:
        found = glob.glob(os.path.join(glob.escape(cwd), target)) if any(c in target for c in "*?[") else []
        folders += [folder for folder in (_full(path, cwd) for path in (found or [target])) if os.path.isdir(folder)]
    read, reachable = [], []
    for folder in folders:
        secrets, too_large = _secrets_in_reach(repo, folder, extra, search)
        read += secrets
        if too_large and not secrets:
            return "this folder is too large to check for secret files: %s. Search a smaller folder." % folder
        reachable += secrets + _secrets_in_reach(repo, folder, extra, _unfiltered(search))[0]
    if not read:
        return None
    flags = []
    for excluded, is_folder in _exclusions(reachable, extra):
        if name == "rg":
            flags.append("-g '!%s'" % excluded)
        else:
            flags.append("--exclude%s='%s'" % ("-dir" if is_folder else "", excluded))
    return (
        "this search would read %s, which is never read. Remove any other file filter, add %s and run it again."
        % (_listed(list(dict.fromkeys(read))), " ".join(dict.fromkeys(flags)))
    )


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
    forced = any(token.startswith(OPTION_VARIABLES) for token in tokens)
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
        reason = _recursive_search(repo, name, args, cwd, extra, before == "|", forced)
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
                    if plausible and _secret_file(repo, path, cwd, extra) and _read_as_a_path(path, cwd, extra):
                        return "%s may hold secrets and is never read." % os.path.basename(path.rstrip("/"))
    return None


def _grep_tool(repo, given, cwd, extra):
    folder = _full(str(given.get("path") or "."), cwd)
    if not os.path.isdir(folder):
        return None
    pattern = str(given.get("glob") or "")
    args = _configured("RIPGREP_CONFIG_PATH", cwd) + ["--hidden"]
    if pattern:
        args.append("--glob=" + pattern)
    if given.get("type"):
        args.append("--type=%s" % given["type"])
    search, _, _ = _rg_search(args, False)
    secrets, too_large = _secrets_in_reach(repo, folder, extra, search)
    if secrets:
        plain, _, _ = _rg_search(_configured("RIPGREP_CONFIG_PATH", cwd) + ["--hidden"], False)
        reachable = secrets + _secrets_in_reach(repo, folder, extra, plain)[0]
        names = list(dict.fromkeys(excluded for excluded, _ in _exclusions(reachable, extra)))
        form = "!" + names[0] if len(names) == 1 else "!{%s}" % ",".join(names)
        return (
            'this search would read %s, which is never read. Set glob to "%s" and drop any type filter, or search a '
            "narrower path." % (_listed(secrets), form)
        )
    if too_large:
        return "this folder is too large to check for secret files. Search a smaller folder."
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
    return all(_program(segment)[0] in ("sdlc-gate", "cd") for segment, _ in _segments(tokens))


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
    reason = _grep_tool(repo, given, cwd, extra)
    if reason:
        return reason
    if pattern and not pattern.startswith("!") and _secret_file(repo, pattern, cwd, extra):
        return "%s may hold secrets and is never read." % os.path.basename(pattern)
    return None
