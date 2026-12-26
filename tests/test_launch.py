import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import ROOT, SENTENCE, intake_data, load_tests
from tests.test_e2e import BUILT, CASES, CLEAN, RED, Flow

from core import store
from core.gitio import Repo

CLI = [sys.executable, "-I", str(ROOT / "core" / "cli.py")]
AGE = (
    "import json,pathlib,sys;p=pathlib.Path(sys.argv[1]);s=json.loads(p.read_text());"
    "s['pending']['started']=0;p.write_text(json.dumps(s))"
)


class Launch(Flow):
    stage = "checked"

    def phase(self):
        return self.world.state()["phase"]

    def state_path(self):
        return self.world.ticket_dir() / "state.json"

    def edit_state(self, change):
        data = json.loads(self.state_path().read_text())
        change(data)
        self.state_path().write_text(json.dumps(data))

    def pending(self, pid, age):
        state = self.world.state()
        attempt = {
            "id": "lost", "step": "review", "phase": state["phase"], "head": state["head"],
            "generation": state["generation"], "pid": pid, "started": time.time() - age, "minutes": 20,
        }
        self.edit_state(lambda s: s.update(pending=attempt))

    def commands(self):
        answers = self.world.file("a.json", {"answers": []})
        return [
            ("start", ["start", SENTENCE]),
            ("intake", ["intake", "--file", self.world.file("i.json", intake_data(files=[self.program]))]),
            ("answers", ["answers", "--file", answers]),
            ("raise", ["raise", "--tier", "2"]),
            ("expected", ["expected"]),
            ("red", ["red", "--file", self.world.file("red.json", RED)]),
            ("built", ["built", "--file", self.world.file("built.json", BUILT)]),
            ("gates", ["gates"]),
            ("review", ["review"]),
            ("verify", ["verify"]),
            ("finish", ["finish"]),
            ("back intake", ["back", "intake"]),
            ("back build", ["back", "build"]),
            ("/ok", None),
        ]

    def run_command(self, argv):
        if argv is None:
            reply = self.world.ok()
            return (1, reply["reason"]) if reply else (0, "")
        body = self.world.gate(*argv)
        return body["code"], body.get("reason", "")

    @contextlib.contextmanager
    def kept(self):
        with tempfile.TemporaryDirectory(prefix="sdlc-kept-") as folder:
            copy = Path(folder) / "world"
            shutil.copytree(str(self.world.base), str(copy), symlinks=True)
            try:
                yield
            finally:
                shutil.rmtree(str(self.world.base))
                shutil.copytree(str(copy), str(self.world.base), symlinks=True)

    def ran_like_with_no_launch(self, pid, age):
        for name, argv in self.commands():
            with self.kept():
                baseline = self.run_command(argv)
            with self.kept():
                self.pending(pid, age)
                got = self.run_command(argv)
            self.assertEqual(got, baseline, name)
            self.assertNotIn("still running", got[1], name)


class Alive(Launch):
    def test_every_command_that_changes_the_state_is_refused_and_changes_nothing(self):
        self.pending(os.getpid(), 0)
        self.world.plan_codex([self.reply(CLEAN)])
        before = self.state_path().read_bytes()
        audit = (self.world.ticket_dir() / "audit.jsonl").read_bytes()
        calls = len(self.world.codex_calls())
        for name, argv in self.commands():
            code, reason = self.run_command(argv)
            self.assertEqual(code, 1, (name, reason))
            for words in ("the review step", "still running", "since ", "Wait for it", "back included"):
                self.assertIn(words, reason, name)
            self.assertEqual(self.state_path().read_bytes(), before, name)
        self.assertEqual((self.world.ticket_dir() / "audit.jsonl").read_bytes(), audit)
        self.assertEqual(len(self.world.codex_calls()), calls)

    def test_next_and_status_say_to_wait_and_never_to_start_it_again(self):
        self.pending(os.getpid(), 0)
        for command in ("next", "status"):
            body = self.passes(command)
            self.assertIn("still running", body["say"], command)
            self.assertIn("Wait", body["do"], command)
            self.assertNotIn("Run sdlc-gate", body["do"], command)

    def test_next_answers_while_another_command_holds_the_lock(self):
        self.pending(os.getpid(), 0)
        with open(self.world.ticket_dir() / "lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.passes("next")

    def test_a_second_review_during_round_two_leaves_round_two_to_finish(self):
        self.edit_state(lambda s: s.update(review_rounds=1))
        self.world.plan_codex([self.reply(CLEAN, before=[CLI + ["review"]], cwd=str(self.world.work))])
        self.passes("review")
        self.assertEqual((self.phase(), self.world.state()["review_rounds"]), ("verify", 2))
        self.assertEqual(len(self.world.codex_calls()), 2)


class Gone(Launch):
    def test_a_launch_whose_process_is_gone_blocks_no_command(self):
        done = subprocess.Popen(["/usr/bin/true"])
        done.wait()
        self.ran_like_with_no_launch(done.pid, 0)


class TooOld(Launch):
    def test_a_launch_past_its_time_limit_blocks_no_command(self):
        self.ran_like_with_no_launch(os.getpid(), 20 * 60 + 61)


class CannotStart(Launch):
    def review_with_program(self, script):
        (self.world.bin / "codex").write_text("#!/bin/sh\n" + script)
        return self.refused("review", code=2)["reason"]

    def test_a_codex_that_ends_with_no_json_says_it_could_not_start(self):
        for script in ("exit 126\n", "echo broken\nexit 126\n", "exit 0\n"):
            with self.subTest(script):
                self.assertEqual(
                    self.review_with_program(script),
                    "Codex could not start in its sandbox, and this kind of install is not supported by the preview.",
                )
                self.assertEqual(self.world.state()["review_rounds"], 0)

    def test_the_sign_in_and_quota_cases_keep_their_own_words(self):
        self.assertIn("not signed in", self.review_with_program("echo 'Not logged in' >&2\nexit 126\n"))
        self.assertIn("out of quota", self.review_with_program("echo 'usage limit' >&2\nexit 126\n"))


class Late(Launch):
    def overtaken(self, step, first, second):
        age = [sys.executable, "-I", "-c", AGE, str(self.state_path())]
        first.update(before=[age, CLI + [step]], cwd=str(self.world.work))
        self.world.plan_codex([first, second])
        return self.world.gate(step)

    def test_a_late_answer_after_a_take_over_is_refused(self):
        body = self.overtaken("review", self.reply(CLEAN), self.reply(CLEAN))
        self.assertIn("came back after the ticket moved on", body["reason"])
        self.assertEqual((self.phase(), self.world.state()["review_rounds"]), ("verify", 1))

    def test_a_late_failure_after_a_take_over_gives_no_round_back(self):
        body = self.overtaken("review", {"mode": "nothing"}, self.reply(CLEAN))
        self.assertEqual(body["code"], 2, body)
        state = self.world.state()
        self.assertEqual((state["phase"], state["review_rounds"], state["failed_launches"]), ("verify", 1, 1))
        self.assertNotIn("pending", state)

    def test_a_failure_of_the_pending_launch_still_gives_its_round_back(self):
        self.world.plan_codex([{"mode": "nothing"}])
        self.refused("review", code=2)
        self.assertEqual(self.world.state()["review_rounds"], 0)


class LateExpected(Launch):
    stage = "approved"

    def test_a_late_answer_for_the_expected_results_is_refused(self):
        age = [sys.executable, "-I", "-c", AGE, str(self.state_path())]
        first = self.reply(CASES, before=[age, CLI + ["expected"]], cwd=str(self.world.work))
        self.world.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        other = json.loads(json.dumps(CASES))
        other["cases"][1]["lines"] = ["Name: Other"]
        self.world.plan_codex([first, self.reply(other)])
        self.assertIn("came back after the ticket moved on", self.refused("expected")["reason"])
        self.assertEqual(self.world.state()["expected"]["cases"][1]["lines"], ["Name: Other"])


class WaitingLock(unittest.TestCase):
    def test_a_returning_launch_waits_for_the_lock_instead_of_losing_its_answer(self):
        with tempfile.TemporaryDirectory(prefix="sdlc-lock-") as folder:
            repo = mock.Mock(state_root=Path(folder))
            ticket = store.Ticket(repo, "t")
            ticket.dir.mkdir()
            waiting, got = threading.Event(), []
            real = fcntl.flock

            def spy(handle, operation):
                if operation == fcntl.LOCK_EX:
                    waiting.set()
                return real(handle, operation)

            def take():
                with store.Ticket(repo, "t").lock(wait=True):
                    got.append(True)

            with mock.patch.object(store.fcntl, "flock", spy):
                with ticket.lock():
                    thread = threading.Thread(target=take)
                    thread.start()
                    self.assertTrue(waiting.wait(10))
                    self.assertEqual(got, [])
                thread.join(10)
            self.assertEqual(got, [True])


if __name__ == "__main__":
    unittest.main()
