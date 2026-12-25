import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import WorldTest

from core import config, junit, sandbox
from core.gitio import Repo

PROBE = r'''
import json, os, socket, subprocess, sys
seen = {}
def attempt(name, action):
    try:
        action()
        seen[name] = "allowed"
    except Exception:
        seen[name] = "blocked"
targets = json.loads(sys.argv[1])
attempt("read_secret", lambda: open(targets["secret"]).read())
attempt("list_home", lambda: os.listdir(targets["home"]))
attempt("read_state", lambda: open(targets["state"]).read())
attempt("write_outside", lambda: open(targets["outside"], "w").write("x"))
attempt("write_tree", lambda: open("new-file", "w").write("x"))
attempt("write_out", lambda: open(os.path.join(os.environ["SDLC_OUT"], "ok"), "w").write("x"))
def connect():
    s = socket.socket()
    s.settimeout(2)
    s.connect(("127.0.0.1", int(targets["port"])))
attempt("network", connect)
attempt("inherited", lambda: os.read(int(targets["fd"]), 5))
submitted = subprocess.run(["/bin/launchctl", "submit", "-l", targets["label"], "--", "/usr/bin/touch", targets["launched"]], capture_output=True)
seen["launchctl_submit"] = "allowed" if submitted.returncode == 0 else "blocked"
print(json.dumps(seen))
'''


class RealSandbox(WorldTest):
    def setUp(self):
        if sys.platform != "darwin":
            self.skipTest("sandbox-exec exists only on macOS")
        super().setUp()
        self.repo = Repo(self.world.work)
        self.cfg = config.parse((self.world.work / ".sdlc" / "config.json").read_bytes())
        self.base = self.repo.head()

    def test_no_secret_no_outside_write_no_network_and_python_works(self):
        import json
        import socket

        secret = self.world.base / "secret.txt"
        secret.write_text("private")
        state = self.repo.common / "sdlc"
        state.mkdir()
        (state / "s").write_text("x")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        fd = os.open(str(secret), os.O_RDONLY)
        os.set_inheritable(fd, True)
        label = "sdlc.test.%d" % os.getpid()
        targets = {
            "secret": str(secret),
            "home": os.path.expanduser("~"),
            "state": str(state / "s"),
            "outside": str(self.world.base / "outside.txt"),
            "port": listener.getsockname()[1],
            "fd": fd,
            "label": label,
            "launched": str(self.world.base / "launched"),
        }
        try:
            with sandbox.Box(self.repo, self.cfg) as box:
                tree = box.tree(self.base, self.base)
                done = box.run(["python3", "-c", PROBE, json.dumps(targets)], tree, 1)
        finally:
            os.close(fd)
            listener.close()
            subprocess.run(["/bin/launchctl", "remove", label], capture_output=True)
        self.assertEqual(done.code, 0, done.err)
        seen = json.loads(done.out)
        self.assertEqual(seen.pop("write_out"), "allowed")
        self.assertEqual(set(seen.values()), {"blocked"}, seen)
        self.assertFalse((self.world.base / "outside.txt").exists())
        self.assertFalse((self.world.base / "launched").exists())

    def test_a_tree_has_no_git_folder_and_no_never_read_file(self):
        self.world.write("keys/server.pem", "not a real key\n")
        self.world.write("config/secrets/a.txt", "x\n")
        head = self.world.commit("add")
        with sandbox.Box(self.repo, self.cfg) as box:
            tree = box.tree(self.base, head)
            self.assertFalse((tree / ".git").exists())
            self.assertFalse((tree / "keys" / "server.pem").exists())
            self.assertFalse((tree / "config" / "secrets" / "a.txt").exists())
            self.assertTrue((tree / "report.js").exists())

    def test_a_command_past_its_time_is_stopped(self):
        with sandbox.Box(self.repo, self.cfg) as box:
            tree = box.tree(self.base, self.base)
            done = box.run(["/bin/sh", "-c", "/bin/sleep 30"], tree, 0.01)
        self.assertTrue(done.timed_out)


class Reports(unittest.TestCase):
    def status(self, body):
        return junit.parse(("<testsuite>%s</testsuite>" % body).encode())[0]

    def test_only_a_comparison_counts_as_an_assertion(self):
        counted = [
            '<failure type="AssertionError" message="x"/>',
            '<failure type="testCodeFailure" message="m">  cause: AssertionError [ERR_ASSERTION]: m</failure>',
            '<failure message="assert 1 == 2">def test():\nE       assert 1 == 2</failure>',
            '<failure type="org.opentest4j.AssertionFailedError"/>',
        ]
        for body in counted:
            self.assertTrue(self.status('<testcase name="a">%s</testcase>' % body).assertion, body)
        for body in (
            '<failure type="testCodeFailure" message="boom">cause: Error: AssertionError expected</failure>',
            '<failure type="TypeError" message="x"/>',
            '<failure type="testCodeFailure" message="AssertionError">  cause: TypeError: AssertionError</failure>',
            '<failure type="TypeError" message="assert x">assert x</failure>',
            '<error type="AssertionError"/>',
            "<skipped/>",
        ):
            self.assertFalse(self.status('<testcase name="a">%s</testcase>' % body).assertion, body)


if __name__ == "__main__":
    unittest.main()
