import json

from core import guard, store

CHECK = "Claude Code rules"
PATH = ".claude/settings.json"
ASK = ("Bash(git push *)", "Bash(gh pr create *)")
NESTED_SECRETS = (
    "If you remove the line for secrets/** from never_read, or keep real secrets in a secrets folder below another "
    "folder, those files are open to Claude and to Codex."
)


class Unusable(Exception):
    pass


def _rule(line):
    if line.startswith("./"):
        return "Read(/%s)" % line[2:]
    if "/" in line.rstrip("/"):
        return "Read(/%s)" % line
    return "Read(%s)" % line


def _wanted(never_read):
    return {"deny": list(dict.fromkeys(map(_rule, guard.NEVER_READ + tuple(never_read)))), "ask": list(ASK)}


def _reject(value):
    raise ValueError(value)


def _read(path):
    try:
        data = json.loads(path.read_bytes().decode("utf-8"), parse_constant=_reject)
    except FileNotFoundError:
        return {}
    except OSError:
        raise Unusable("%s could not be read, so it was left as it is." % PATH)
    except ValueError:
        raise Unusable("%s is not valid JSON, so it was left as it is." % PATH)
    permissions = data.get("permissions", {}) if isinstance(data, dict) else None
    lists = [permissions.get(name, []) for name in ("deny", "ask")] if isinstance(permissions, dict) else [None]
    if not all(isinstance(rules, list) and all(isinstance(rule, str) for rule in rules) for rules in lists):
        raise Unusable("%s has another shape than Claude Code settings, so it was left as it is." % PATH)
    return data


def _missing(data, wanted):
    have = data.get("permissions", {})
    found = {name: [rule for rule in rules if rule not in have.get(name, [])] for name, rules in wanted.items()}
    return {name: rules for name, rules in found.items() if rules}


def _lines(rules):
    return ["permissions.%s: %s" % (name, json.dumps(rule)) for name in rules for rule in rules[name]]


def check(root, never_read, write=False):
    path = root / PATH
    wanted = _wanted(never_read)
    try:
        data = _read(path)
    except Unusable as problem:
        return "missing", "\n".join([str(problem), "Add these lines by hand:", *_lines(wanted), NESTED_SECRETS]), []
    missing = _missing(data, wanted)
    if not missing:
        return "ok", "%s holds them" % PATH, []
    if not write:
        note = "%s does not hold these lines. To add them, after the person agrees: sdlc-gate doctor --rules" % PATH
        return "missing", "\n".join([note, *_lines(missing), NESTED_SECRETS]), []
    permissions = data.setdefault("permissions", {})
    for name, rules in missing.items():
        permissions.setdefault(name, []).extend(rules)
    store.write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    written = ["Written to %s:" % PATH, *_lines(missing), "Commit %s yourself." % PATH]
    return "ok", "%s holds them" % PATH, written
