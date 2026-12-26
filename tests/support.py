import atexit
import collections
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.adapters import agentkit
from core.gitio import LOCAL_VARS

FAKE_CODEX = r'''
import json, os, socket, sys
args = sys.argv[1:]
call = args[:2] != ["login", "status"]
asked = {"args": args, "prompt": sys.stdin.read() if call else "", "home": os.environ.get("CODEX_HOME"),
         "cwd_entries": os.listdir(".") if call else []}
with socket.create_connection(("127.0.0.1", PORT)) as link:
    link.sendall(json.dumps(asked).encode())
    link.shutdown(socket.SHUT_WR)
    answer = json.loads(b"".join(iter(lambda: link.recv(65536), b"")))
sys.stdout.write(answer["out"])
sys.stderr.write(answer["err"])
sys.exit(answer["code"])
'''


class CodexServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, world):
        self.world = world
        super().__init__(("127.0.0.1", 0), CodexAnswer)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()


class CodexAnswer(socketserver.StreamRequestHandler):
    def handle(self):
        out, err, code = self.server.world.answer_codex(json.loads(self.rfile.read()))
        self.wfile.write(json.dumps({"out": out, "err": err, "code": code}).encode())

FAKE_CLAUDE = r'''
print("2.1.358 (Claude Code)")
'''

FAKE_GH = r'''
import json, os, sys
plan = json.load(open(os.environ["FAKE_GH"]))
args = sys.argv[1:]
with open(os.environ["FAKE_GH"] + ".log", "a") as log:
    log.write(json.dumps(args) + "\n")
if args[:2] == ["auth", "status"]:
    sys.exit(plan.get("auth", 0))
key = "issue" if args[:2] == ["issue", "view"] else "pulls" if args[:2] == ["pr", "list"] else "protection" if args[0] == "api" else None
if key is None or plan.get(key) is None:
    sys.stderr.write("gh: Branch not protected (HTTP 404)\n" if plan.get("unprotected") else "gh: failed\n")
    sys.exit(1)
print(json.dumps(plan[key]))
'''

PROTECTED = {
    "required_pull_request_reviews": {
        "required_approving_review_count": 1,
        "require_last_push_approval": True,
        "dismiss_stale_reviews": True,
    },
    "required_status_checks": {"strict": True, "contexts": ["ci"]},
    "enforce_admins": {"enabled": True},
    "allow_force_pushes": {"enabled": False},
    "allow_deletions": {"enabled": False},
}

NODE_PROGRAM = """const name = process.argv[process.argv.indexOf('--name') + 1] || '';
function format(value) {
  return 'Name: ' + value.split(' ')[0];
}
module.exports = { format };
if (require.main === module) console.log(format(name));
"""

NODE_FIXED = NODE_PROGRAM.replace("value.split(' ')[0]", "value")

NODE_OLD_TEST = """const { test } = require('node:test');
const assert = require('node:assert');
const { format } = require('../report.js');
test('keeps a single word', () => assert.strictEqual(format('Red'), 'Name: Red'));
"""

NODE_NEW_TEST = """const { test } = require('node:test');
const assert = require('node:assert');
const { format } = require('../report.js');
test('keeps a name with a space', () => assert.strictEqual(format('Red Fox'), 'Name: Red Fox'));
"""


class World:
    def __init__(self, config="node", files=None, remote_url=None, edit_config=None):
        self.base = Path(tempfile.mkdtemp(prefix="sdlc-test-")).resolve()
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.work = self.base / "work tree"
        self.remote = self.base / "remote.git"
        self.codex_plan = self.base / "codex.json"
        self.gh_plan = self.base / "gh.json"
        for folder in (self.home, self.bin, self.work, self.base / "tmp"):
            folder.mkdir()
        for skill in agentkit.STEPS.values():
            folder = self.home / ".claude" / "skills" / skill
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text("---\nname: %s\nversion: 1.2.3\n---\n" % skill)
        self.codex_server = CodexServer(self)
        fake = FAKE_CODEX.replace("PORT", str(self.codex_server.server_address[1]))
        for name, body in (("codex", fake), ("gh", FAKE_GH), ("claude", FAKE_CLAUDE)):
            path = self.bin / name
            path.write_text("#!%s\n%s" % (sys.executable, body))
            path.chmod(0o755)
        self.plan_codex([])
        self.plan_gh(protection=PROTECTED, issue=None, pulls=[])
        self.env = {k: v for k, v in os.environ.items() if k not in LOCAL_VARS and not k.startswith("CLAUDE")}
        self.env.update(
            HOME=str(self.home),
            TMPDIR=str(self.base / "tmp"),
            CODEX_HOME=str(self.base / "codex-home"),
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            FAKE_GH=str(self.gh_plan),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.env.pop("XDG_CONFIG_HOME", None)
        self.env.pop("SDLC_GATE_DEBUG", None)
        self.env.pop("RIPGREP_CONFIG_PATH", None)
        self.env.pop("GREP_OPTIONS", None)
        self.git(self.base, "init", "--quiet", "--bare", "-b", "main", str(self.remote))
        self.git(self.work, "init", "--quiet", "-b", "main")
        if files is None:
            files = {"report.js": NODE_PROGRAM, "test/old.test.js": NODE_OLD_TEST, "README.md": "demo\n"}
        for path, text in files.items():
            self.write(path, text)
        if config:
            data = json.loads((ROOT / "examples" / ("config.%s.json" % config)).read_text())
            if edit_config:
                edit_config(data)
            self.write(".sdlc/config.json", json.dumps(data, indent=2))
        self.commit("base")
        url = str(self.remote)
        if remote_url:
            self.git(self.work, "config", "url.%s.insteadOf" % self.remote, remote_url)
            url = remote_url
        self.git(self.work, "remote", "add", "origin", url)
        self.git(self.work, "push", "--quiet", "origin", "main")
        self.git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        self.session = "11111111-2222-3333-4444-555555555555"
        self.transcript = self.base / "transcripts" / (self.session + ".jsonl")
        self.transcript.parent.mkdir()
        self.transcript.write_text("")

    def close(self):
        self.codex_server.shutdown()
        self.codex_server.server_close()
        shutil.rmtree(str(self.base), ignore_errors=True)

    def answer_codex(self, asked):
        plan = json.loads(self.codex_plan.read_text())
        args = asked["args"]
        if args[:2] == ["login", "status"]:
            return "", "", plan.get("login", 0)
        with open(str(self.codex_plan) + ".log", "a") as log:
            log.write(json.dumps({key: asked[key] for key in ("args", "prompt", "cwd_entries")}) + "\n")
        queue = plan["replies"]
        reply = queue.pop(0) if queue else {"mode": "nothing"}
        self.codex_plan.write_text(json.dumps(plan))
        for command in reply.get("before", []):
            subprocess.run(command, cwd=reply["cwd"], env=self.env, check=False, capture_output=True)
        mode = reply.get("mode", "ok")
        thread = str(uuid.uuid4())
        if mode == "nothing":
            return "", reply.get("stderr", "Not logged in. Run `codex login`\n"), 1
        events = [{"type": "thread.started", "thread_id": thread}, {"type": "turn.started"}]
        lines = lambda: "".join(json.dumps(event) + "\n" for event in events)
        if mode == "quota":
            message = "You've hit your usage limit. Upgrade or try again at 5:00 PM."
            events.append({"type": "turn.failed", "error": {"message": message}})
            return lines(), "", 1
        model = args[args.index("-m") + 1]
        effort = [a for a in args if a.startswith("model_reasoning_effort=")][0].split("=")[1].strip('"')
        folder = os.path.join(asked["home"], "sessions", "2026", "12", "26")
        os.makedirs(folder, exist_ok=True)
        context = {"model": reply.get("model", model), "effort": reply.get("effort", effort)}
        with open(os.path.join(folder, "rollout-%s.jsonl" % thread), "w") as record:
            for row in [{"type": "turn_context", "payload": context}] + reply.get("record", []):
                record.write(json.dumps(row) + "\n")
        if mode == "tool":
            events.append({"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}})
        answered = {"type": "agent_message", "text": json.dumps(reply.get("answer", {}))}
        events += [{"type": "item.completed", "item": answered}, {"type": "turn.completed"}]
        return lines(), "", 0

    def git(self, cwd, *args):
        done = subprocess.run(["git", *args], cwd=str(cwd), env=self.env, capture_output=True)
        if done.returncode != 0:
            raise AssertionError("git %s: %s" % (args, done.stderr.decode()))
        return done.stdout.decode().strip()

    def write(self, path, text):
        target = self.work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, message, *paths):
        self.git(self.work, "add", "--", *(paths or ["."]))
        self.git(self.work, "commit", "--quiet", "-m", message)
        return self.git(self.work, "rev-parse", "HEAD")

    def plan_codex(self, replies, **extra):
        self.codex_plan.write_text(json.dumps(dict(replies=replies, **extra)))

    def plan_gh(self, **plan):
        self.gh_plan.write_text(json.dumps(plan))

    def codex_calls(self):
        log = Path(str(self.codex_plan) + ".log")
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def gate(self, *args, env=None, text=None):
        done = subprocess.run(
            [sys.executable, "-I", str(ROOT / "core" / "cli.py"), *args],
            cwd=str(self.work),
            env=dict(self.env, **(env or {})),
            capture_output=True,
            input=(text or "").encode(),
        )
        try:
            body = json.loads(done.stdout.decode())
        except ValueError:
            raise AssertionError("no JSON: %s %s" % (done.stdout.decode(), done.stderr.decode()))
        body["code"] = done.returncode
        return body

    def file(self, name, value):
        path = self.base / name
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return str(path)

    def say(self, text, at=None):
        row = {
            "type": "assistant",
            "timestamp": at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "message": {"role": "assistant", "model": "claude-sonnet-5-6", "content": [{"type": "text", "text": text}]},
        }
        with open(self.transcript, "a") as out:
            out.write(json.dumps(row) + "\n")

    def hook(self, event, env=None):
        payload = {"session_id": self.session, "transcript_path": str(self.transcript), "cwd": str(self.work)}
        payload.update(event)
        done = subprocess.run(
            [sys.executable, "-I", str(ROOT / "harness" / "claude" / "hook.py")],
            cwd=str(self.work),
            env=dict(self.env, **(env or {})),
            input=json.dumps(payload).encode(),
            capture_output=True,
        )
        if done.returncode != 0:
            raise AssertionError("hook failed: " + done.stderr.decode())
        return json.loads(done.stdout.decode()) if done.stdout.strip() else None

    def ok(self, args="", env=None, attended="1"):
        extra = dict(env or {})
        if attended is not None:
            extra["CLAUDE_CODE_SESSION_ATTENDED"] = attended
        return self.hook(
            {"hook_event_name": "UserPromptExpansion", "command_name": "sdlc:ok", "command_args": args,
             "command_source": "plugin", "prompt": "/ok " + args},
            env=extra,
        )

    def state(self):
        states = sorted((self.work / ".git" / "sdlc").glob("*/state.json"))
        return json.loads(states[-1].read_text())

    def ticket_dir(self):
        return sorted((self.work / ".git" / "sdlc").glob("*/state.json"))[-1].parent


def intake_data(**changes):
    data = {
        "verdict": "proceed",
        "kind": "bug",
        "open": {"answer": "no", "reason": "The wanted output is clear."},
        "risk": {"answer": "no", "reason": "Only the text of one line changes."},
        "summary": "A name with a space is cut in the report.",
        "files": ["report.js"],
        "criteria": [
            {"id": "AC-1", "text": "The name \"Red Fox\" shows in full."},
            {"id": "AC-2", "text": "A single word name stays the same."},
        ],
        "assumptions": ["Names are not trimmed."],
        "questions": [],
    }
    data.update(changes)
    return data


SENTENCE = "The report cuts a name with a space"


SNAPSHOTS = {}


def _drop_snapshots():
    for world, copy in SNAPSHOTS.values():
        world.close()
        shutil.rmtree(str(copy), ignore_errors=True)


atexit.register(_drop_snapshots)


class WorldTest(unittest.TestCase):
    world_options = {}
    stage = "fresh"

    def reach_fresh(self):
        pass

    def setUp(self):
        reach = getattr(type(self), "reach_" + self.stage).__qualname__
        key = (json.dumps(self.world_options, sort_keys=True, default=str), self.stage, reach)
        if key not in SNAPSHOTS:
            self.world = World(**self.world_options)
            getattr(self, "reach_" + self.stage)()
            copy = Path(tempfile.mkdtemp(prefix="sdlc-snapshot-"))
            shutil.copytree(str(self.world.base), str(copy / "world"), symlinks=True)
            SNAPSHOTS[key] = (self.world, copy)
            return
        self.world, copy = SNAPSHOTS[key]
        shutil.rmtree(str(self.world.base))
        shutil.copytree(str(copy / "world"), str(self.world.base), symlinks=True)

    def passes(self, *args, **kwargs):
        body = self.world.gate(*args, **kwargs)
        self.assertEqual(body["code"], 0, body)
        return body

    def refused(self, *args, code=1, **kwargs):
        body = self.world.gate(*args, **kwargs)
        self.assertEqual(body["code"], code, body)
        self.assertFalse(body["ok"])
        return body

    def propose(self, **changes):
        self.passes("start", SENTENCE)
        return self.passes("intake", "--file", self.world.file("intake.json", intake_data(**changes)))

    def approve(self, **changes):
        body = self.propose(**changes)
        self.world.say(body["say"])
        self.assertIsNone(self.world.ok())
        self.assertEqual(self.world.state()["phase"], "expected")
        return body


WORKERS = int(os.environ.get("SDLC_TEST_WORKERS") or 6)


class _Rows(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.rows = []

    def _row(self, test, outcome, text=""):
        self.rows.append([test.id(), outcome, text])

    def addSuccess(self, test):
        self._row(test, "ok")

    def addFailure(self, test, err):
        self._row(test, "failure", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        self._row(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        self._row(test, "skip", reason)

    def addExpectedFailure(self, test, err):
        self._row(test, "error", "expected failures are not supported here")

    def addUnexpectedSuccess(self, test):
        self._row(test, "failure", "unexpected success")


def _flat(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flat(item)
        else:
            yield item


def _replay(result, test, row):
    result.startTest(test)
    if row is None:
        row = [test.id(), "error", "its worker process reported no result"]
    _, outcome, text = row
    if outcome == "ok":
        result.addSuccess(test)
    elif outcome == "skip":
        result.addSkip(test, text)
    else:
        kind = AssertionError if outcome == "failure" else RuntimeError
        add = result.addFailure if outcome == "failure" else result.addError
        add(test, (kind, kind(text), None))
    result.stopTest(test)


def _work(groups, queue, report):
    code = 1
    try:
        SNAPSHOTS.clear()
        rows = _Rows()
        while True:
            number = os.read(queue, 4)
            if not number:
                break
            unittest.TestSuite(groups[int(number)]).run(rows)
            Path(report).write_text(json.dumps(rows.rows))
        _drop_snapshots()
        code = 0
    finally:
        os._exit(code)


class Parallel(unittest.TestSuite):
    def run(self, result, debug=False):
        classes = collections.OrderedDict()
        for test in _flat(self):
            classes.setdefault(type(test), []).append(test)
        groups = sorted(classes.values(), key=len, reverse=True)
        queue, feed = os.pipe()
        os.write(feed, b"".join(b"%4d" % number for number in range(len(groups))))
        os.close(feed)
        sys.stdout.flush()
        sys.stderr.flush()
        children = []
        for _ in range(min(WORKERS, len(groups))):
            handle, report = tempfile.mkstemp(prefix="sdlc-rows-")
            os.close(handle)
            child = os.fork()
            if not child:
                _work(groups, queue, report)
            children.append((child, report))
        rows = {}
        for child, report in children:
            os.waitpid(child, 0)
            try:
                rows.update({row[0]: row for row in json.loads(Path(report).read_text())})
            except ValueError:
                pass
            os.unlink(report)
        os.close(queue)
        for group in groups:
            for test in group:
                _replay(result, test, rows.pop(test.id(), None))
        for ident, _, text in rows.values():
            result.errors.append((unittest.FunctionTestCase(lambda: None, description=ident), text))
        return result


def load_tests(loader, tests, pattern):
    return Parallel(tests)
