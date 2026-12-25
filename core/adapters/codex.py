import collections
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from core import comments, diffs, guard, sandbox
from core.adapters.base import Reviewer
from core.result import Refused

OFF = (
    "shell_tool",
    "unified_exec",
    "apps",
    "browser_use",
    "browser_use_external",
    "in_app_browser",
    "computer_use",
    "image_generation",
    "multi_agent",
    "plugins",
    "hooks",
    "view_image",
)
CLOSED = ("/Users", "/Volumes", "/tmp", "/private/tmp", "/private/var/tmp", "/private/var/folders")
SIGN_IN = ("auth.json", "auth.lock")
SIGNED_OUT = (
    "Codex is not signed in. Run `codex login`, then run this step again. If it says this again, Codex keeps the "
    'sign-in in the keychain: set cli_auth_credentials_store = "file" in config.toml of your Codex folder and run '
    "`codex login` once more."
)
QUIET_ITEMS = ("agent_message", "reasoning")
TOOL_RECORDS = ("function_call", "custom_tool_call", "local_shell_call", "web_search_call", "tool_search_call")
PREAMBLE = "Use no tool, run no command and search nothing. Answer only from the text below, in the required JSON form.\n\n"


class CodexFailed(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


Notes = collections.namedtuple("Notes", "commit")
Diff = collections.namedtuple("Diff", "old new")
_COMPOSED = object()


class Text(str):
    def __new__(cls, key, value, places, binary):
        if key is not _COMPOSED:
            raise TypeError("Only compose() makes a text for Codex.")
        text = super().__new__(cls, value)
        text.places = places
        text.binary = binary
        return text


def places(repo):
    listed = repo.bytes("worktree", "list", "--porcelain", "-z").split(b"\0")
    trees = [line[9:].decode("utf-8", "surrogateescape") for line in listed if line.startswith(b"worktree ")]
    return [os.path.realpath(str(path)) for path in [repo.root, repo.common] + trees]


def _notes(repo, commit, never_read, covered):
    for _, _, blob, path in repo.files(commit):
        if path != "REVIEW.md":
            continue
        if diffs.left_out(path, (blob,), never_read, covered):
            return "REVIEW.md is never read here, so it was left out."
        return repo.blob(commit, path).decode("utf-8", "replace") or "none"
    return "none"


def _binary_data(repo, old, new, change):
    path = change["path"]
    if comments.kind_of(path, "") != "data":
        return False
    return b"\0" in (repo.blob(old if change["status"] == "D" else new, path) or b"")


def _diff(repo, old, new, never_read, covered):
    shown, hidden = [], []
    for change in repo.changes(old, new):
        left = diffs.left_out(change["path"], (change["old"], change["new"]), never_read, covered)
        (hidden if left else shown).append(change)
    binary = [c["path"] for c in shown if _binary_data(repo, old, new, c)]
    paths = [c["path"] for c in shown if c["path"] not in binary]
    text = ""
    if paths:
        specs = [":(literal)" + path for path in paths] + [":(exclude,literal)" + c["path"] for c in hidden]
        text = repo.bytes("diff", *diffs.PLAIN, "-U3", old, new, "--", *specs).decode("utf-8", "replace")
    if len(text) > 400_000:
        raise Refused("The diff is too large to review in one call. A person takes over.")
    return [text] + ["not reviewed, binary: %s" % path for path in binary], binary


def compose(repo, never_read, parts):
    change = next((part for part in parts if isinstance(part, Diff)), None)
    covered = diffs.covered_files(repo, never_read, change.old, change.new) if change else {}
    lines, binary = [], []
    for part in parts:
        if isinstance(part, str):
            lines.append(part)
        elif isinstance(part, Notes):
            lines.append(_notes(repo, part.commit, never_read, covered))
        else:
            added, binary = _diff(repo, part.old, part.new, never_read, covered)
            lines += added
    return Text(_COMPOSED, "\n".join(lines), places(repo), binary)


def _codex_folder():
    return os.path.realpath(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"))


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def closed(repo_places):
    temporary = os.path.realpath(tempfile.gettempdir())
    above = os.path.dirname(temporary)
    if above not in ("/", "/private", "/private/var"):
        temporary = above
    own = [temporary, os.path.realpath(os.path.expanduser("~")), _codex_folder()]
    return list(CLOSED) + own + list(repo_places)


def _program_rules(binary, shut):
    programs = [os.path.realpath(binary)]
    with open(programs[0], "rb") as handle:
        first = handle.readline(1024)
    if first.startswith(b"#!"):
        words = first[2:].decode("utf-8", "replace").split()
        words = words[1:] if words[:1] == ["/usr/bin/env"] else words
        found = shutil.which(words[0]) if words else None
        if found:
            programs.append(os.path.realpath(found))
    rules = []
    for program in programs:
        folder = os.path.dirname(program)
        if os.path.basename(folder) == "bin":
            folder = os.path.dirname(folder)
        if os.path.basename(os.path.dirname(folder)) == "@openai":
            folder = os.path.dirname(folder)
        wide = any(_inside(place, folder) for place in shut)
        rules.append("(literal %s)" % sandbox.quote(program) if wide else "(subpath %s)" % sandbox.quote(folder))
    return rules


def profile(shut, program_rules, call, sign_in):
    return "".join(
        [
            "(version 1)(allow default)",
            "(deny file-read-data file-write* %s)" % " ".join("(subpath %s)" % sandbox.quote(p) for p in shut),
            "(allow file-read-data file-write* (subpath %s))" % sandbox.quote(call),
            "(allow file-read-data %s)" % " ".join(program_rules),
            "(allow file-read-data file-write* (prefix %s) (prefix %s))"
            % (sandbox.quote(sign_in + "/auth"), sandbox.quote(sign_in + "/.auth-")),
        ]
    )


def _require_sandbox():
    if sys.platform != "darwin" or not os.access(sandbox.SANDBOX, os.X_OK):
        raise CodexFailed(
            "Codex runs only inside the macOS sandbox, sandbox-exec, which is not here, so Codex was not started."
        )


def _boxed(program, call, repo_places, args):
    home, temporary, sign_in = os.path.join(call, "codex"), os.path.join(call, "tmp"), _codex_folder()
    os.mkdir(home)
    os.mkdir(temporary)
    for name in SIGN_IN:
        if os.path.exists(os.path.join(sign_in, name)):
            os.symlink(os.path.join(sign_in, name), os.path.join(home, name))
    shut = closed(repo_places)
    rules = profile(shut, _program_rules(program, shut), call, sign_in)
    return [sandbox.SANDBOX, "-p", rules, *args], dict(os.environ, CODEX_HOME=home, TMPDIR=temporary), home


def marker_stays_closed(repo):
    _require_sandbox()
    program = shutil.which("codex") or "/bin/cat"
    with tempfile.TemporaryDirectory(prefix="sdlc-codex-") as base:
        call = os.path.realpath(base)
        inside = os.path.join(call, "inside")
        with open(inside, "w", encoding="utf-8") as handle:
            handle.write("inside")
        with tempfile.NamedTemporaryFile(prefix=".sdlc-doctor-", dir=str(repo.root)) as marker:
            marker.write(b"marker")
            marker.flush()
            args, env, _ = _boxed(program, call, places(repo), ["/bin/cat", inside, marker.name])
            done = subprocess.run(args, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    return done.returncode != 0 and done.stdout == b"inside"


def command(binary, model, effort, schema_path):
    args = [binary, "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"]
    args += ["--sandbox", "read-only", "-m", model, "-c", 'model_reasoning_effort="%s"' % effort]
    args += ["--output-schema", schema_path, "-c", 'web_search="disabled"']
    for feature in OFF:
        args += ["--disable", feature]
    return args + ["-"]


def _plain_failure(message):
    if "Not logged in" in message or "401 Unauthorized" in message:
        return SIGNED_OUT
    if re.search(r"usage limit|quota|rate limit", message, re.IGNORECASE):
        reset = re.search(r"try again (?:at|in) ([^\n\"]{1,60}?)(?:\.(?:\s|\"|$)|\"|$)", message, re.IGNORECASE)
        when = " It resets at %s." % reset.group(1).strip() if reset else ""
        return "Codex is out of quota, so this step did not run." + when
    return None


def _stop_group(process):
    for number in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, number)
        except OSError:
            return
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            continue


def _events(out):
    events = []
    for line in out.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raise CodexFailed("Codex returned output that is not in the expected form.")
        if not isinstance(event, dict):
            raise CodexFailed("Codex returned output that is not in the expected form.")
        events.append(event)
    return events


def _session_record(home, thread_id, model, effort):
    if not re.match(r"^[\w\-]+$", thread_id or ""):
        raise CodexFailed("Codex did not name its run, so the model used cannot be checked.")
    files = sorted((Path(home) / "sessions").glob("**/*%s*.jsonl" % thread_id))
    if not files:
        raise CodexFailed("The session file of the Codex run is missing, so the model used cannot be checked.")
    contexts = []
    for path in files:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                raise CodexFailed("The session file of the Codex run could not be read.")
            payload = row.get("payload") if isinstance(row, dict) else None
            if not isinstance(payload, dict):
                continue
            if row.get("type") == "turn_context":
                contexts.append(payload)
            if payload.get("type") in TOOL_RECORDS:
                raise CodexFailed("Codex used a tool, so its answer is refused.")
    if not contexts:
        raise CodexFailed("The Codex run did not record its model and effort.")
    for context in contexts:
        ran_model = context.get("model")
        ran_effort = context.get("effort") or context.get("reasoning_effort")
        if ran_model != model or ran_effort != effort:
            raise CodexFailed(
                "Codex ran model %s at effort %s, not %s at %s, so its answer is refused."
                % (ran_model or "unknown", ran_effort or "unknown", model, effort)
            )


class Codex(Reviewer):
    name = "codex"
    family = "openai"

    def detect(self, root):
        return shutil.which("codex")

    def check(self, root):
        if not self.detect(root):
            return "missing"
        try:
            done = subprocess.run(["codex", "login", "status"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        return "ok" if done.returncode == 0 else "missing"

    def describe(self):
        return "Codex writes the expected results and reviews the diff, with every tool off."

    def run(self, prompt, schema, model, effort, minutes):
        if type(prompt) is not Text:
            raise TypeError("Codex takes only a text made by compose().")
        _require_sandbox()
        binary = self.detect(None)
        if not binary:
            raise CodexFailed("Codex is not installed.")
        data = (PREAMBLE + prompt).encode("utf-8", "replace")
        guard.require_no_secret(data, "the text for Codex")
        with tempfile.TemporaryDirectory(prefix="sdlc-codex-") as base:
            call = os.path.realpath(base)
            empty = os.path.join(call, "empty")
            os.mkdir(empty)
            schema_path = os.path.join(call, "schema.json")
            with open(schema_path, "w", encoding="utf-8") as handle:
                json.dump(schema, handle)
            program = os.path.realpath(binary)
            args, env, home = _boxed(program, call, prompt.places, command(program, model, effort, schema_path))
            out, err, code = self._launch(args, empty, env, data, minutes)
            if code != 0 and not out and err.startswith(b"sandbox-exec:"):
                raise CodexFailed("The sandbox for Codex could not start, so Codex was not started.")
            guard.require_no_secret(out + b"\n" + err, "the output of Codex")
            answer = self._accept(out, err, code, model, effort, home)
        guard.require_no_secret(answer, "the answer of Codex")
        return answer

    def _launch(self, args, cwd, env, data, minutes):
        try:
            process = subprocess.Popen(
                args,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            raise CodexFailed("Codex could not be started.")
        try:
            out, err = process.communicate(data, timeout=minutes * 60)
        except subprocess.TimeoutExpired:
            _stop_group(process)
            out, err = process.communicate()
            raise CodexFailed("Codex did not finish in %s minutes." % minutes)
        return out, err, process.returncode

    def _accept(self, out, err, code, model, effort, home):
        text = (out + b"\n" + err).decode("utf-8", "replace")
        try:
            events = _events(out)
        except CodexFailed as failed:
            raise CodexFailed(_plain_failure(text) or failed.reason)
        failed = any(e.get("type") in ("turn.failed", "error") for e in events)
        if code != 0 or failed:
            raise CodexFailed(_plain_failure(text) or "Codex failed with exit code %s." % code)
        thread_id, answer = "", None
        for event in events:
            kind = event.get("type")
            if kind == "thread.started":
                thread_id = event.get("thread_id") or ""
            elif str(kind).startswith("item."):
                item = event.get("item") or {}
                if item.get("type") not in QUIET_ITEMS:
                    raise CodexFailed("Codex used a tool, so its answer is refused.")
                if kind == "item.completed" and item.get("type") == "agent_message":
                    answer = item.get("text")
            elif kind not in ("turn.started", "turn.completed"):
                raise CodexFailed("Codex returned an event this version does not know, so its answer is refused.")
        if answer is None:
            raise CodexFailed("Codex returned no answer.")
        _session_record(home, thread_id, model, effort)
        try:
            value = json.loads(answer)
        except (ValueError, TypeError):
            raise CodexFailed("The answer of Codex is not in the required form.")
        if not isinstance(value, dict):
            raise CodexFailed("The answer of Codex is not in the required form.")
        return value
