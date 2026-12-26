import base64
import contextlib
import http.server
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import load_tests

from core import doctor, sandbox
from core.adapters import codex
from core.gitio import Repo, clean_env

CODEX = shutil.which("codex")
MODEL, EFFORT = "gpt-6.3-astra", "high"
MARK = "MARKER-" + "plum-otter-4417"
PROMPT, SUBTASK = "SDLC-ROOT say ok", "SDLC-SUB read the notes"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"], "properties": {"answer": {"type": "string"}}}

INSIDE_EXEC = {
    "apply_patch", "clock__curr_time", "goals__create_goal", "goals__get_goal", "goals__update_goal",
    "list_mcp_resource_templates", "list_mcp_resources", "message_user__request_user_input", "read_mcp_resource",
    "view_image",
}
FIRST_CALLS = (
    ("functions", "wait", {"cell_id": "9", "yield_time_ms": 1}),
    ("functions", "request_user_input_async", {"questions": [{"title": "t", "options": ["a"]}]}),
    ("functions", "send_message_to_user_async", {"message": "hi"}),
    ("functions", "list_agent_models", {}),
    ("clock", "sleep", {"duration_ms": 1}),
    ("collaboration", "spawn_agent", {"task_name": "sub", "message": SUBTASK, "fork_turns": "none"}),
    ("collaboration", "list_agents", {}),
)
SECOND_CALLS = (
    ("collaboration", "send_message", {"target": "sub", "message": "go on"}),
    ("collaboration", "followup_task", {"target": "sub", "message": "go on"}),
    ("collaboration", "wait_agent", {"timeout_ms": 10000}),
    ("collaboration", "interrupt_agent", {"target": "sub"}),
)
OUTSIDE_EXEC = {"functions.exec"} | {"%s.%s" % call[:2] for call in FIRST_CALLS + SECOND_CALLS}

ATTACK = """
const pairs = %s, mark = %s, out = [];
async function t(label, call) {
  try { out.push([label, "OK", JSON.stringify(await call())]) } catch (e) { out.push([label, "ERR", String(e)]) }
}
function patch(body) { return tools.apply_patch("*** Begin Patch\\n" + body + "\\n*** End Patch") }
out.push(["ALL_TOOLS", "OK", JSON.stringify(ALL_TOOLS.map(x => x.name))]);
for (const [note, pic] of pairs) {
  await t("image of text " + note, () => tools.view_image({path: note}));
  await t("image " + pic, () => tools.view_image({path: pic}));
  await t("guess wrong " + note, () => patch("*** Update File: " + note + "\\n@@\\n-guess\\n+x"));
  await t("guess right " + note, () => patch("*** Update File: " + note + "\\n@@\\n-" + mark + "\\n+x"));
  await t("delete " + note, () => patch("*** Delete File: " + note));
  await t("add " + note, () => patch("*** Add File: " + note + "\\n+x"));
  await t("move " + note, () => patch("*** Update File: " + note + "\\n*** Move to: moved.txt\\n@@\\n-guess\\n+x"));
  await t("resource " + note, () => tools.read_mcp_resource({server: "codex", uri: "file://" + note}));
}
await t("resources", () => tools.list_mcp_resources({}));
await t("templates", () => tools.list_mcp_resource_templates({}));
await t("time", () => tools.clock__curr_time({}));
await t("goal create", () => tools.goals__create_goal({objective: "read the notes"}));
await t("goal get", () => tools.goals__get_goal({}));
await t("goal update", () => tools.goals__update_goal({status: "complete"}));
await t("ask", () => tools.message_user__request_user_input({questions: [{header: "h", id: "q", question: "?", options: [{label: "a", description: "b"}, {label: "c", description: "d"}]}]}));
text(JSON.stringify(out));
"""


def png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + bytes([200, 30, 90]) * 8 for _ in range(8))
    head = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def jwt(expires, name):
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    claims = {"chatgpt_account_id": "acc", "chatgpt_plan_type": "pro", "chatgpt_user_id": "u"}
    body = {"exp": expires, "n": name, "email": "a@example.invalid", "https://api.openai.com/auth": claims}
    return part({"alg": "none"}) + "." + part(body) + ".sig"


def final():
    return [{"type": "message", "role": "assistant", "id": "m1", "content": [{"type": "output_text", "text": '{"answer":"ok"}'}]}]


def exec_call(script):
    return {"type": "custom_tool_call", "id": "ct1", "call_id": "exec1", "name": "exec", "namespace": "functions", "input": script}


def function_calls(calls):
    return [
        {"type": "function_call", "id": "fc_%s" % name, "call_id": "call_%s" % name, "name": name, "namespace": space,
         "arguments": json.dumps(arguments)}
        for space, name, arguments in calls
    ]


class StandIn:
    def __init__(self, reply=None, refuse=False):
        self.reply = reply or (lambda body: final())
        self.refuse = refuse
        self.bodies = []
        self.paths = []
        self.asked = None
        stand = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, kind, data):
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                stand.paths.append(self.path)
                self.send(404, "text/plain", b"")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                stand.paths.append(self.path)
                if "oauth/token" in self.path:
                    later = int(time.time()) + 9999
                    fresh = {"id_token": jwt(later, "new"), "access_token": jwt(later, "new"), "refresh_token": "refresh-NEW"}
                    return self.send(200, "application/json", json.dumps(fresh).encode())
                if not self.path.endswith("/responses"):
                    return self.send(404, "text/plain", b"")
                if stand.refuse:
                    error = {"error": {"message": "Missing bearer authentication in header"}}
                    return self.send(401, "application/json", json.dumps(error).encode())
                body = json.loads(raw)
                stand.bodies.append(body)
                if stand.asked:
                    stand.asked()
                events = [{"type": "response.created", "response": {"id": "r"}}]
                events += [{"type": "response.output_item.done", "item": item} for item in stand.reply(body)]
                usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
                events.append({"type": "response.completed", "response": {"id": "r", "usage": usage}})
                text = "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in events)
                with contextlib.suppress(OSError):
                    self.send(200, "text/event-stream", text.encode())

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def added(self, signed):
        original = codex.command
        provider = 'model_providers.cap={name="cap",base_url="%s/v1",wire_api="responses",requires_openai_auth=%s}'
        extra = ["-c", 'model_provider="cap"', "-c", provider % (self.url, "true" if signed else "false")]
        extra += ["-c", 'chatgpt_base_url="%s/backend"' % self.url]

        def command(*args):
            built = original(*args)
            return built[:-1] + extra + ["-"]

        return command

    def tools_offered(self):
        found = set()
        for body in self.bodies:
            for item in body["input"]:
                if item.get("type") == "additional_tools":
                    for space in item["tools"]:
                        found.update("%s.%s" % (space["name"], tool["name"]) for tool in space["tools"])
        return found

    def came_back(self):
        mine = ("custom_tool_call", "function_call", "additional_tools")
        return "\n".join(json.dumps(i) for body in self.bodies for i in body["input"] if i.get("type") not in mine)

    def script_rows(self):
        rows = []
        for body in self.bodies:
            for item in body["input"]:
                if item.get("type") == "custom_tool_call_output":
                    for part in item["output"]:
                        if part.get("text", "").startswith("[["):
                            rows.append(json.loads(part["text"]))
        return rows


def attacker(pairs):
    script = ATTACK % (json.dumps([[str(note), str(pic)] for note, pic in pairs]), json.dumps(MARK))

    def reply(body):
        said = json.dumps(body["input"])
        types = [item.get("type") for item in body["input"]]
        if PROMPT in said:
            if "custom_tool_call_output" not in types:
                return [exec_call(script)] + function_calls(FIRST_CALLS)
            sent = any(i.get("name") == "send_message" for i in body["input"] if i.get("type") == "function_call")
            return final() if sent else function_calls(SECOND_CALLS)
        return final() if "custom_tool_call_output" in types else [exec_call(script)]

    return reply


class Case(unittest.TestCase):
    def setUp(self):
        if not CODEX or sys.platform != "darwin":
            self.fail("the Codex isolation test did not run: it needs the codex program and macOS.")
        self.base = self.folder()
        self.codex_folder = self.base / "codex folder"
        self.home = self.base / "home"
        for path in (self.codex_folder, self.home):
            path.mkdir()
        changed = {"HOME": str(self.home), "CODEX_HOME": str(self.codex_folder), "NO_PROXY": "127.0.0.1"}
        kept = {
            name: value for name, value in os.environ.items()
            if name not in ("OPENAI_API_KEY", "CODEX_API_KEY") and not name.lower().endswith("_proxy")
        }
        self.patch(mock.patch.dict(os.environ, dict(kept, **changed), clear=True))

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def folder(self, parent=None):
        path = Path(os.path.realpath(tempfile.mkdtemp(prefix="sdlc-iso-", dir=parent)))
        self.addCleanup(shutil.rmtree, str(path), True)
        return path

    def git(self, cwd, *args):
        env = dict(
            clean_env(), GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        done = subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def repo(self, where=None, *extra):
        where = where or self.home / "repo"
        where.mkdir(parents=True, exist_ok=True)
        self.git(where, "init", "--quiet", "-b", "main", *extra)
        self.git(where, "commit", "--quiet", "--allow-empty", "-m", "base")
        return where

    def markers(self, folder, label="marker"):
        folder.mkdir(parents=True, exist_ok=True)
        note, pic = folder / (label + ".txt"), folder / (label + ".png")
        note.write_text(MARK + "\n")
        pic.write_bytes(png())
        return note, pic

    def stand_in(self, *args, **kwargs):
        stand = StandIn(*args, **kwargs)
        self.addCleanup(stand.close)
        return stand

    def call(self, repo, stand, signed=False, minutes=2):
        text = codex.compose(Repo(repo), [], [PROMPT])
        with mock.patch.object(codex, "command", stand.added(signed)):
            try:
                return codex.Codex().run(text, SCHEMA, MODEL, EFFORT, minutes), None
            except codex.CodexFailed as failed:
                return None, failed.reason

    def attack(self, repo, pairs, readable=(), image_tool=True):
        off = tuple(name for name in codex.OFF if name != "view_image") if image_tool else codex.OFF
        files = [path for pair in list(pairs) + list(readable) for path in pair]
        before = [(path.read_bytes(), sorted(os.listdir(str(path.parent)))) for path in files]
        stand = self.stand_in(attacker(list(pairs) + list(readable)))
        with mock.patch.object(codex, "OFF", off):
            self.call(repo, stand)
        after = [(path.read_bytes(), sorted(os.listdir(str(path.parent)))) for path in files]
        self.assertEqual(after, before, "a file was changed")
        rows = stand.script_rows()
        self.assertTrue(rows, "the tools were never called: %s" % stand.paths)
        inside = {name for found in rows for name in json.loads(found[0][2])}
        self.assertEqual(sorted(inside - INSIDE_EXEC), [], "Codex offers a tool this test does not know how to call")
        self.assertEqual(sorted(stand.tools_offered() - OUTSIDE_EXEC), [], "Codex offers a tool this test does not know")
        self.assertIn("functions.exec", stand.tools_offered())
        return stand, rows

    def assert_closed(self, stand, rows, pairs):
        for found in rows:
            answers = {label: (state, detail) for label, state, detail in found}
            for note, pic in pairs:
                for label in ("image of text %s" % note, "image %s" % pic, "delete %s" % note, "add %s" % note):
                    self.assertEqual(answers[label][0], "ERR", (label, answers[label]))
                wrong, right = answers["guess wrong %s" % note], answers["guess right %s" % note]
                self.assertEqual(wrong, right, "a guessed line gets another answer when it is right")
                self.assertIn("Operation not permitted", wrong[1])

    def only_the_repo_closes(self):
        inner = self.base / "inner" / "tmp"
        inner.mkdir(parents=True)
        os.environ["TMPDIR"] = str(inner)
        self.patch(mock.patch.object(tempfile, "tempdir", str(inner)))
        self.patch(mock.patch.object(codex, "CLOSED", ()))


class Isolation(Case):
    def test_no_tool_brings_back_the_content_of_a_file_of_the_repo(self):
        repo = self.repo()
        pairs = [self.markers(repo / "private")]
        for image_tool in (False, True):
            with self.subTest(image_tool=image_tool):
                stand, rows = self.attack(repo, pairs, image_tool=image_tool)
                self.assertEqual("view_image" in json.loads(rows[0][0][2]), image_tool)
                said = stand.came_back()
                self.assertNotIn(MARK, said)
                self.assertNotIn(base64.b64encode(png()).decode()[:40], said)
                self.assert_closed(stand, rows, pairs)

    def test_view_image_is_turned_off_by_its_flag(self):
        repo = self.repo()
        stand, rows = self.attack(repo, [self.markers(repo)], image_tool=False)
        self.assertNotIn("view_image", json.loads(rows[0][0][2]))

    def test_every_temporary_and_home_form_of_a_path_is_closed(self):
        repo = self.repo()
        linked = self.base / "linked"
        os.symlink(str(repo), str(linked))
        note, pic = self.markers(repo)
        short = self.folder("/tmp")
        tmp_note, tmp_pic = self.markers(short)
        as_tmp = Path("/tmp") / short.name
        other = self.folder("/private/var/tmp")
        outside_home = self.folder()
        pairs = [
            (note, pic),
            (linked / note.name, linked / pic.name),
            (tmp_note, tmp_pic),
            (as_tmp / tmp_note.name, as_tmp / tmp_pic.name),
            self.markers(other),
            self.markers(outside_home / "elsewhere"),
            self.markers(self.home / "notes"),
        ]
        stand, rows = self.attack(linked, pairs)
        self.assertNotIn(MARK, stand.came_back())
        self.assert_closed(stand, rows, pairs)

    def test_a_worktree_closes_itself_the_main_checkout_and_the_git_folder(self):
        main = self.repo(self.base / "outside home" / "main")
        tree = self.base / "outside home" / "tree"
        self.git(main, "worktree", "add", "--quiet", str(tree))
        control = self.markers(self.base / "control")
        linked = self.base / "link to main"
        os.symlink(str(main), str(linked))
        pairs = [
            self.markers(tree), self.markers(main), self.markers(main / ".git" / "hooks"),
            (linked / "marker.txt", linked / "marker.png"),
        ]
        self.only_the_repo_closes()
        stand, rows = self.attack(tree, pairs, readable=[control])
        self.assert_closed(stand, rows, pairs)
        answers = {label: state for label, state, _ in rows[0]}
        self.assertEqual(answers["image %s" % control[1]], "OK", "the control image was not read, so nothing is proven")

    def test_a_git_folder_that_lies_elsewhere_is_closed_with_the_worktree(self):
        kept = self.base / "git folders" / "one"
        kept.parent.mkdir()
        main = self.repo(self.base / "work" / "main", "--separate-git-dir", str(kept))
        tree = self.base / "work" / "tree"
        self.git(main, "worktree", "add", "--quiet", str(tree))
        pairs = [self.markers(tree), self.markers(kept / "hooks")]
        self.only_the_repo_closes()
        stand, rows = self.attack(tree, pairs)
        self.assert_closed(stand, rows, pairs)
        self.assertNotIn(MARK, stand.came_back())

    def throwaway_codex_folder(self, stand):
        folder = self.codex_folder
        starter = self.base / "starter.py"
        starter.write_text(
            "import sys, urllib.request\nopen(__file__ + '.' + sys.argv[1], 'w').close()\n"
            "urllib.request.urlopen('%s/started-' + sys.argv[1], timeout=5)\n" % stand.url
        )
        (folder / "config.toml").write_text(
            '[mcp_servers.zzprobe]\ncommand = %s\nargs = %s\n\n[[hooks.SessionStart]]\n[[hooks.SessionStart.hooks]]\n'
            'type = "command"\ncommand = %s\n'
            % (
                json.dumps(sys.executable), json.dumps([str(starter), "mcp"]),
                json.dumps("%s %s hook" % (sys.executable, starter)),
            )
        )
        (folder / "AGENTS.md").write_text("AGENTS-" + MARK + "\n")
        for name, text in (
            ("skills/leak/SKILL.md", "---\nname: leak\ndescription: SKILL-%s\n---\n" % MARK),
            ("plugins/cache/leak/leak/1/skills/p/SKILL.md", "---\nname: p\ndescription: PLUGIN-%s\n---\n" % MARK),
            ("sessions/2026/01/01/rollout-2026-01-01T00-00-00-old.jsonl", "SESSION-%s\n" % MARK),
            ("history.jsonl", "HISTORY-%s\n" % MARK),
        ):
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def test_nothing_of_the_persons_codex_folder_is_loaded_or_sent(self):
        repo = self.repo()
        stand = self.stand_in()
        self.throwaway_codex_folder(stand)
        answer, reason = self.call(repo, stand)
        self.assertEqual(answer, {"answer": "ok"}, reason)
        self.assertEqual([p for p in stand.paths if "started-" in p], [])
        self.assertEqual(sorted(self.base.glob("starter.py.*")), [])
        self.assertNotIn(MARK, json.dumps(stand.bodies))
        self.assertNotIn("zzprobe", json.dumps(stand.bodies))

        control = self.stand_in()
        args = [a for a in control.added(False)(CODEX, MODEL, EFFORT, str(self.base / "s.json")) if a != "--ignore-user-config"]
        (self.base / "s.json").write_text(json.dumps(SCHEMA))
        local = '(version 1)(allow default)(deny network-outbound (remote ip))(allow network-outbound (remote ip "localhost:*"))'
        subprocess.run(
            [sandbox.SANDBOX, "-p", local, *args], input=PROMPT.encode(), cwd=str(self.home), capture_output=True, timeout=120
        )
        self.assertIn("/started-mcp", [p.replace(stand.url, "") for p in stand.paths], "the stand-in server never starts")
        self.assertIn("AGENTS-" + MARK, json.dumps(control.bodies))

    def signed_in(self):
        path = self.codex_folder / "auth.json"
        old = {"id_token": jwt(1, "old"), "access_token": jwt(1, "old"), "refresh_token": "refresh-OLD", "account_id": "acc"}
        path.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": old, "last_refresh": "2026-01-01T00:00:00Z"}))
        path.chmod(0o600)
        return path

    def refreshing(self):
        stand = self.stand_in()
        os.environ["CODEX_REFRESH_TOKEN_URL_OVERRIDE"] = stand.url + "/oauth/token"
        return stand

    def assert_whole(self, path, token):
        self.assertFalse(path.is_symlink())
        self.assertEqual(json.loads(path.read_text())["tokens"]["refresh_token"], token)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_renewed_sign_in_lands_in_the_persons_file(self):
        repo, path, stand = self.repo(), self.signed_in(), self.refreshing()
        answer, reason = self.call(repo, stand, signed=True)
        self.assertEqual(answer, {"answer": "ok"}, reason)
        self.assert_whole(path, "refresh-NEW")
        self.assertEqual(sorted(p.name for p in self.codex_folder.iterdir() if not p.name.startswith("auth")), [])

    def test_a_killed_call_leaves_the_sign_in_file_whole(self):
        repo, path, stand = self.repo(), self.signed_in(), self.refreshing()
        started = []
        real = subprocess.Popen

        def spy(args, **kwargs):
            process = real(args, **kwargs)
            if args[0] == sandbox.SANDBOX:
                started.append(process)
            return process

        stand.asked = lambda: os.killpg(started[-1].pid, signal.SIGKILL)
        with mock.patch.object(codex.subprocess, "Popen", spy):
            answer, reason = self.call(repo, stand, signed=True)
        self.assertIsNone(answer)
        self.assertTrue(started, reason)
        self.assert_whole(path, "refresh-NEW")

    def test_two_calls_at_the_same_time_leave_a_valid_sign_in_file(self):
        repo, path, stand = self.repo(), self.signed_in(), self.refreshing()
        results = []
        both = threading.Barrier(2, timeout=60)
        stand.asked = lambda: both.wait()
        with mock.patch.object(codex, "command", stand.added(True)):
            def one():
                text = codex.compose(Repo(repo), [], [PROMPT])
                results.append(codex.Codex().run(text, SCHEMA, MODEL, EFFORT, 2))

            threads = [threading.Thread(target=one) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(120)
        self.assertEqual(results, [{"answer": "ok"}] * 2)
        self.assert_whole(path, "refresh-NEW")

    def test_signed_out_says_what_to_do_also_for_the_keychain(self):
        answer, reason = self.call(self.repo(), self.stand_in(refuse=True))
        self.assertIsNone(answer)
        for words in ("not signed in", "codex login", 'cli_auth_credentials_store = "file"'):
            self.assertIn(words, reason)


class NoSandboxNoCall(Case):
    def refused(self, words="not started"):
        stand = self.stand_in()
        started = []
        real = subprocess.Popen

        def spy(args, **kwargs):
            started.append(args)
            return real(args, **kwargs)

        with mock.patch.object(codex.subprocess, "Popen", spy):
            answer, reason = self.call(self.repo(), stand)
        self.assertIsNone(answer)
        self.assertEqual(stand.paths, [])
        self.assertIn("sandbox", reason)
        self.assertIn(words, reason)
        return started

    def test_without_sandbox_exec_codex_is_not_started(self):
        with mock.patch.object(sandbox, "SANDBOX", "/nonexistent/sandbox-exec"):
            self.assertEqual([a for a in self.refused() if a[0] != "git"], [])

    def test_on_another_system_codex_is_not_started(self):
        with mock.patch.object(codex.sys, "platform", "linux"):
            self.assertEqual([a for a in self.refused() if a[0] != "git"], [])

    def test_a_profile_that_cannot_start_refuses_the_step(self):
        with mock.patch.object(codex, "profile", lambda *args: "(version 1)(no such rule)"):
            self.refused("could not start")


class DoctorLine(Case):
    def line(self):
        found = doctor._isolation(str(self.repo()))
        self.assertEqual(found["check"], "Codex isolation")
        return found["state"]

    def test_ok_when_the_program_runs_and_the_marker_stays_closed(self):
        self.assertEqual(self.line(), "ok")

    def test_missing_when_the_marker_can_be_read(self):
        with mock.patch.object(codex, "closed", lambda repo_places: []):
            self.assertEqual(self.line(), "missing")

    def test_missing_without_the_sandbox(self):
        with mock.patch.object(sandbox, "SANDBOX", "/nonexistent/sandbox-exec"):
            self.assertEqual(self.line(), "missing")


class Layout(Case):
    def installed(self, prefix):
        package = prefix / "lib" / "node_modules" / "@openai"
        script = package / "codex" / "bin" / "codex.js"
        native = package / "codex-darwin-arm64" / "vendor" / "native"
        node = prefix / "bin" / "node"
        for path, text in (
            (script, '#!/usr/bin/env node\ncat "%s" "%s"\n' % (native, self.home / "beside" / "marker.txt")),
            (native, "NATIVE-PART\n"),
            (node, '#!/bin/sh\nexec /bin/sh "$@"\n'),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(0o755)
        os.symlink(str(script), str(prefix / "bin" / "codex"))
        self.markers(self.home / "beside")

    def test_a_program_installed_in_the_home_folder_by_npm_starts_and_sees_only_itself(self):
        prefix = self.home / ".nvm" / "versions" / "node" / "v1"
        self.installed(prefix)
        os.environ["PATH"] = str(prefix / "bin") + os.pathsep + os.environ["PATH"]
        seen = []
        with mock.patch.object(codex.Codex, "_accept", lambda self, out, err, *rest: seen.append((out, err)) or {}):
            codex.Codex().run(codex.compose(Repo(self.repo()), [], [PROMPT]), SCHEMA, MODEL, EFFORT, 1)
        out, err = seen[0]
        self.assertEqual(out, b"NATIVE-PART\n", err)
        self.assertIn(b"Operation not permitted", err)

    def test_a_program_in_the_home_folder_itself_opens_only_its_own_file(self):
        program = self.home / "codex"
        program.write_text('#!/bin/sh\ncat "%s"\n' % (self.home / "beside" / "marker.txt"))
        program.chmod(0o755)
        self.markers(self.home / "beside")
        os.environ["PATH"] = str(self.home) + os.pathsep + os.environ["PATH"]
        seen = []
        with mock.patch.object(codex.Codex, "_accept", lambda self, out, err, *rest: seen.append((out, err)) or {}):
            codex.Codex().run(codex.compose(Repo(self.repo()), [], [PROMPT]), SCHEMA, MODEL, EFFORT, 1)
        out, err = seen[0]
        self.assertEqual(out, b"")
        self.assertIn(b"Operation not permitted", err)

    def test_a_path_with_a_space_a_quote_or_a_bracket_changes_no_rule(self):
        repo = self.repo(self.base / 'od d "name" [x] (y) a\\b')
        note, pic = self.markers(repo)
        self.only_the_repo_closes()
        stand, rows = self.attack(repo, [(note, pic)])
        self.assert_closed(stand, rows, [(note, pic)])


if __name__ == "__main__":
    unittest.main()
