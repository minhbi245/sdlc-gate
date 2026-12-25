import hashlib
import json

from core import guard
from core.result import Refused

PATH = ".sdlc/config.json"

SHAPE = {
    "": {"schema", "commands", "test_paths", "frozen_paths", "verify", "risky_paths", "never_read", "allowed_tools", "codex"},
    "commands": {"setup", "test", "junit", "minutes"},
    "verify": {"program", "usage", "examples", "data", "minutes", "skip_paths"},
    "codex": {"model", "effort", "minutes"},
}


def _bad(message):
    raise Refused("The config at the base commit is not usable: %s." % message)


def _keys(value, name):
    if not isinstance(value, dict):
        _bad("%s must be an object" % (name or "the file"))
    unknown = sorted(set(value) - SHAPE[name])
    if unknown:
        _bad("unknown field %s" % ", ".join((name + "." if name else "") + key for key in unknown))


def _strings(value, name, required=False):
    if value is None and not required:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        _bad("%s must be a list of strings" % name)
    if required and not value:
        _bad("%s must not be empty" % name)
    return value


def _patterns(value, name, required=False):
    for item in _strings(value, name, required):
        if any(mark in item for mark in "{[") or item.startswith("!"):
            _bad("%s uses {, [ or !, which are not supported: %s" % (name, item))
    return _strings(value, name, required)


def _covering(value, name):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(line, str) for line in value):
        _bad("%s must be a list of strings" % name)
    for line in value:
        try:
            guard.meaning(line)
        except guard.BadLine as problem:
            _bad("%s has the line %s, which is refused: %s" % (name, json.dumps(line), problem))
    return value


def _text(value, name, required=True):
    if value is None and not required:
        return ""
    if not isinstance(value, str) or not value.strip():
        _bad("%s must be a non-empty string" % name)
    return value


def _minutes(value, default, name):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 120:
        _bad("%s must be a number of minutes above 0 and at most 120" % name)
    return value


def parse(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _bad("it is not valid JSON")
    _keys(data, "")
    if data.get("schema") != 1:
        _bad("schema must be 1")
    commands = data.get("commands")
    _keys(commands, "commands")
    junit = _text(commands.get("junit"), "commands.junit")
    if junit.startswith("/") or ".." in junit.split("/"):
        _bad("commands.junit must be a path inside the output folder")
    verify = data.get("verify") or {}
    _keys(verify, "verify")
    codex = data.get("codex")
    _keys(codex, "codex")
    program = _strings(verify.get("program"), "verify.program")
    return {
        "setup": _text(commands.get("setup"), "commands.setup", required=False),
        "test": _text(commands.get("test"), "commands.test"),
        "junit": junit,
        "minutes": _minutes(commands.get("minutes"), 10, "commands.minutes"),
        "test_paths": _patterns(data.get("test_paths"), "test_paths", required=True),
        "frozen_paths": _covering(data.get("frozen_paths"), "frozen_paths"),
        "risky_paths": _covering(data.get("risky_paths"), "risky_paths"),
        "never_read": _covering(data.get("never_read"), "never_read"),
        "allowed_tools": _strings(data.get("allowed_tools"), "allowed_tools", required=True),
        "program": program,
        "usage": _text(verify.get("usage"), "verify.usage", required=bool(program)),
        "examples": _strings(verify.get("examples"), "verify.examples"),
        "data": _patterns(verify.get("data"), "verify.data"),
        "verify_minutes": _minutes(verify.get("minutes"), 2, "verify.minutes"),
        "skip_paths": _patterns(verify.get("skip_paths"), "verify.skip_paths"),
        "model": _text(codex.get("model"), "codex.model"),
        "effort": _text(codex.get("effort"), "codex.effort"),
        "codex_minutes": _minutes(codex.get("minutes"), 20, "codex.minutes"),
    }


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def load(repo, commit, plugin_root=None):
    raw = repo.blob(commit, PATH)
    if raw is None:
        hint = " Copy one of examples/config.node.json or examples/config.python.json"
        if plugin_root:
            hint = " Copy %s/examples/config.node.json or config.python.json" % plugin_root
        raise Refused("There is no %s on the base branch.%s, commit it to the default branch and push it." % (PATH, hint))
    return parse(raw), digest(raw)
