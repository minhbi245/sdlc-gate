import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from core import guard
from core.adapters.base import Reviewer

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
)
QUIET_ITEMS = ("agent_message", "reasoning")
TOOL_RECORDS = ("function_call", "custom_tool_call", "local_shell_call", "web_search_call", "tool_search_call")
PREAMBLE = "Use no tool, run no command and search nothing. Answer only from the text below, in the required JSON form.\n\n"


class CodexFailed(Exception):
    def __init__(self, reason, nothing_returned=False):
        super().__init__(reason)
        self.reason = reason
        self.nothing_returned = nothing_returned


def command(binary, model, effort, schema_path):
    args = [binary, "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"]
    args += ["--sandbox", "read-only", "-m", model, "-c", 'model_reasoning_effort="%s"' % effort]
    args += ["--output-schema", schema_path, "-c", 'web_search="disabled"']
    for feature in OFF:
        args += ["--disable", feature]
    return args + ["-"]


def _plain_failure(message):
    if "Not logged in" in message:
        return "Codex is not signed in. Run `codex login`, then run this step again."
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


def _session_record(thread_id, model, effort):
    home = Path(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"))
    if not re.match(r"^[\w\-]+$", thread_id or ""):
        raise CodexFailed("Codex did not name its run, so the model used cannot be checked.")
    files = sorted((home / "sessions").glob("**/*%s*.jsonl" % thread_id))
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
        binary = self.detect(None)
        if not binary:
            raise CodexFailed("Codex is not installed.", True)
        data = (PREAMBLE + prompt).encode("utf-8", "replace")
        guard.require_no_secret(data, "the text for Codex")
        with tempfile.TemporaryDirectory(prefix="sdlc-codex-") as base:
            empty = os.path.join(base, "empty")
            os.mkdir(empty)
            schema_path = os.path.join(base, "schema.json")
            with open(schema_path, "w", encoding="utf-8") as handle:
                json.dump(schema, handle)
            out, err, code = self._launch(command(binary, model, effort, schema_path), empty, data, minutes)
        guard.require_no_secret(out + b"\n" + err, "the output of Codex")
        answer = self._accept(out, err, code, model, effort)
        guard.require_no_secret(answer, "the answer of Codex")
        return answer

    def _launch(self, args, cwd, data, minutes):
        try:
            process = subprocess.Popen(
                args,
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            raise CodexFailed("Codex could not be started.", True)
        try:
            out, err = process.communicate(data, timeout=minutes * 60)
        except subprocess.TimeoutExpired:
            _stop_group(process)
            out, err = process.communicate()
            raise CodexFailed("Codex did not finish in %s minutes." % minutes, b'"item.' not in out)
        return out, err, process.returncode

    def _accept(self, out, err, code, model, effort):
        nothing = b'"item.' not in out
        text = (out + b"\n" + err).decode("utf-8", "replace")
        try:
            events = _events(out)
        except CodexFailed as failed:
            raise CodexFailed(_plain_failure(text) or failed.reason, nothing)
        failed = any(e.get("type") in ("turn.failed", "error") for e in events)
        if code != 0 or failed:
            raise CodexFailed(_plain_failure(text) or "Codex failed with exit code %s." % code, nothing)
        thread_id, answer = "", None
        for event in events:
            kind = event.get("type")
            if kind == "thread.started":
                thread_id = event.get("thread_id") or ""
            elif str(kind).startswith("item."):
                item = event.get("item") or {}
                if item.get("type") not in QUIET_ITEMS:
                    raise CodexFailed("Codex used a tool, so its answer is refused.", False)
                if kind == "item.completed" and item.get("type") == "agent_message":
                    answer = item.get("text")
            elif kind not in ("turn.started", "turn.completed"):
                raise CodexFailed("Codex returned an event this version does not know, so its answer is refused.")
        if answer is None:
            raise CodexFailed("Codex returned no answer.", nothing)
        _session_record(thread_id, model, effort)
        try:
            value = json.loads(answer)
        except (ValueError, TypeError):
            raise CodexFailed("The answer of Codex is not in the required form.")
        if not isinstance(value, dict):
            raise CodexFailed("The answer of Codex is not in the required form.")
        return value
