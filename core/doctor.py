import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from core import claude_rules, config, context, github, guard, intake, sandbox, store
from core.adapters import agentkit, codex
from core.gitio import Repo
from core.result import LIMIT_APPS, LIMIT_FEATURES, STEP_NAMES, Stop

CLAUDE_MINIMUM = (2, 1, 295)
PROTECTS = (
    "These layers prevent accidents and are not a lock. Files in never_read, dotenv files and key files are kept out "
    "of what the plugin sends to Codex and closed to your tests and your program. Claude's own reading is held back by "
    "the Read rules in .claude/settings.json. A search over the whole repo or a script can still read such a file. For "
    "git push and gh the lock is GitHub branch protection."
)
TINY = {"type": "object", "additionalProperties": False, "required": ["answer"], "properties": {"answer": {"type": "string"}}}


def _line(check, state, note, fix=""):
    return {"check": check, "state": state, "note": note, "fix": fix if state != "ok" else ""}


def _output(args):
    try:
        done = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return done.returncode, done.stdout.decode("utf-8", "replace").strip()


def _claude():
    code, text = _output(["claude", "--version"])
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    fix = "Update Claude Code to %d.%d.%d or later." % CLAUDE_MINIMUM
    if code != 0 or not found:
        return _line("Claude Code", "unknown", "the version could not be read", fix)
    version = tuple(int(part) for part in found.groups())
    return _line("Claude Code", "ok" if version >= CLAUDE_MINIMUM else "missing", found.group(0), fix)


def _tools():
    lines = [_claude()]
    code, text = _output(["git", "--version"])
    lines.append(_line("git", "ok" if code == 0 else "missing", text or "not found", "Install git."))
    if not shutil.which("gh"):
        lines.append(_line("gh", "missing", "not installed", "Install gh and run gh auth login."))
    else:
        code, _ = _output(["gh", "auth", "status"])
        state = "ok" if code == 0 else "unknown" if code is None else "missing"
        lines.append(_line("gh", state, "signed in" if state == "ok" else "not signed in", "Run gh auth login."))
    python = "%d.%d.%d" % sys.version_info[:3]
    lines.append(_line("Python", "ok" if sys.version_info >= (3, 9) else "missing", python, "Use Python 3.9 or later."))
    state = codex.Codex().check(None)
    lines.append(_line("Codex", state, "signed in" if state == "ok" else "not signed in or not installed", "Run codex login."))
    return lines


def _skills(root):
    adapter = agentkit.work()
    found, missing = adapter.detect(root), adapter.check(root)
    note = ", ".join("%s %s" % item for item in sorted(found.items())) or "none found"
    return _line(agentkit.LABEL, "missing" if missing else "ok", note, "Install the missing skills: " + ", ".join(missing))


def _sandbox():
    fix = "This preview needs macOS with sandbox-exec."
    try:
        sandbox.require()
        rules = sandbox.profile([], [], [], [], False)
        inside, _ = _output([sandbox.SANDBOX, "-p", rules, "/usr/bin/true"])
        outside, _ = _output([sandbox.SANDBOX, "-p", rules, "/bin/ls", os.path.expanduser("~")])
    except Stop as stop:
        return _line("sandbox-exec", "missing", stop.reason, fix)
    if inside == 0 and outside not in (0, None):
        return _line("sandbox-exec", "ok", "a command runs and the home folder is closed to it")
    return _line("sandbox-exec", "missing", "the smoke test did not behave as expected", fix)


def _isolation(cwd):
    fix = "This preview needs macOS with sandbox-exec."
    try:
        closed = codex.marker_stays_closed(Repo(cwd))
    except Stop as stop:
        return _line("Codex isolation", "unknown", stop.reason, fix)
    except codex.CodexFailed as failed:
        return _line("Codex isolation", "missing", failed.reason, fix)
    except (OSError, subprocess.TimeoutExpired):
        return _line("Codex isolation", "unknown", "the smoke test could not be run", fix)
    note = "a program runs and the repo is closed to it" if closed else "the smoke test did not behave as expected"
    return _line("Codex isolation", "ok" if closed else "missing", note, fix)


def _other_commands(root):
    found = []
    for base in (Path(root) / ".claude", Path(os.path.expanduser("~")) / ".claude"):
        for name in ("sdlc", "ok"):
            for path in (base / "commands" / (name + ".md"), base / "skills" / name / "SKILL.md"):
                if path.exists():
                    found.append(str(path))
    return _line(
        "other commands called sdlc or ok",
        "missing" if found else "ok",
        ", ".join(found) or "none",
        "Rename them, or type /sdlc:sdlc and /sdlc:ok.",
    )


def _environment():
    forced = os.environ.get("CLAUDE_CODE_SUBAGENT_MODEL_FORCE")
    attended = os.environ.get(intake.ATTENDED)
    return [
        _line(
            "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
            "missing" if forced else "ok",
            "set, so the builder may run another model" if forced else "not set",
            "Unset it.",
        ),
        _line(
            intake.ATTENDED,
            "ok" if attended == "1" else "missing" if attended is not None else "unknown",
            "value %s" % attended if attended is not None else "not set here",
            "/ok works only where this is exactly 1. Use a terminal session if it is not.",
        ),
    ]


def _covered(repo, cfg, sha):
    files = [entry[3] for entry in repo.files(sha) if entry[1] == "blob"]
    lines = []
    for field in ("never_read", "risky_paths", "frozen_paths"):
        for line in cfg[field]:
            count = sum(guard.covers(path, (line,)) for path in files)
            note = "covers %d file%s" % (count, "" if count == 1 else "s") if count else "covers no file now"
            fix = "Check how it is written, or keep it if such files come later."
            lines.append(_line('%s "%s"' % (field, line), "ok" if count else "unknown", note, fix))
    return lines


def _repository(cwd):
    try:
        repo = Repo(cwd)
        branch, sha = repo.remote_default()
        repo.fetch(branch, sha)
        cfg, _ = config.load(repo, sha, context.PLUGIN_ROOT)
        lines = [_line("config on the base", "ok", "%s at %s" % (branch, sha[:10]))] + _covered(repo, cfg, sha)
    except Stop as stop:
        return [
            _line("config on the base", "missing" if stop.code == 1 else "unknown", stop.reason, "See the examples folder."),
            _line("branch protection", "unknown", "the base could not be read", "Fix the line above first."),
        ], None
    slug = github.slug(repo.origin_url())
    fix = "Ask a repo admin to protect the default branch."
    if not slug:
        return lines + [_line("branch protection", "unknown", "origin is not a GitHub remote", fix)], cfg
    try:
        missing = github.missing_protection(github.protection(slug, branch))
    except github.Unreadable as problem:
        return lines + [_line("branch protection", "unknown", str(problem), fix)], cfg
    note = "missing: " + ", ".join(missing) if missing else "complete"
    return lines + [_line("branch protection", "missing" if missing else "ok", note, fix)], cfg


def _rules(root, cfg, write):
    if cfg is None:
        note = "the config on the base could not be read, so the rules were not compared"
        return _line(claude_rules.CHECK, "unknown", note), []
    state, note, written = claude_rules.check(Path(root), cfg["never_read"], write)
    return _line(claude_rules.CHECK, state, note), written


def _live(cwd):
    reviewer = codex.Codex()
    try:
        repo = Repo(cwd)
        branch, sha = repo.remote_default()
        repo.fetch(branch, sha)
        cfg, _ = config.load(repo, sha)
        text = codex.compose(repo, cfg["never_read"], ['Answer with the word "ready".'])
        reviewer.run(text, TINY, cfg["model"], cfg["effort"], 5)
    except Stop as stop:
        return _line("live Codex call", "unknown", stop.reason, "Fix the config on the base first.")
    except codex.CodexFailed as failed:
        return _line("live Codex call", "missing", failed.reason, "Fix what this line names, then run doctor --live again.")
    return _line("live Codex call", "ok", "answered with the configured model and effort")


def run(cwd, live=False, accept=False, rules=False):
    code, top = _output(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"])
    root = top if code == 0 and top else str(cwd)
    lines = _tools() + [_skills(root), _sandbox(), _isolation(root), _other_commands(root)] + _environment()
    repository, cfg = _repository(cwd)
    held, written = _rules(root, cfg, rules)
    lines += repository + [held]
    if live:
        lines.append(_live(cwd))
    path = intake.choice_path()
    choice = {"work": agentkit.work().name, "reviewer": codex.Codex().name, "disabled": []}
    if accept:
        choice["disabled"] = intake.saved_choice().get("disabled") or []
        store.write_atomic(path, json.dumps(choice, indent=1))
    saved = "saved in %s" % path if path.exists() else "not saved. After the person agrees: sdlc-gate doctor --accept"
    say = [PROTECTS]
    say += ["%s: %s - %s%s" % (l["check"], l["state"], l["note"], " Fix: " + l["fix"] if l["fix"] else "") for l in lines]
    say += written
    say.append("Adapters: work=%s, reviewer=%s, %s." % (choice["work"], choice["reviewer"], saved))
    say += [LIMIT_APPS, LIMIT_FEATURES]
    return {
        "ok": True,
        "step": "doctor",
        "progress": "0 of %d steps done, next: %s" % (len(STEP_NAMES), STEP_NAMES[0]),
        "say": "\n".join(say),
        "do": "Read out `say`. Change nothing without the person's agreement.",
        "checks": lines,
    }
