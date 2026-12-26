import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import tempfile
import time

from core.result import Refused, Unchecked


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()


def live(state):
    attempt = state.get("pending")
    if not attempt or not attempt.get("pid") or time.time() >= _until(attempt):
        return None
    try:
        os.kill(attempt["pid"], 0)
    except ProcessLookupError:
        return None
    except OSError:
        return attempt
    return attempt


def _until(attempt):
    return attempt.get("started", 0) + attempt.get("minutes", 20) * 60 + 60


def _clock(seconds):
    return time.strftime("%H:%M:%S", time.localtime(seconds))


def running(attempt):
    return (
        "A Codex launch of the %s step is still running for this ticket, since %s (process %s)."
        % (attempt.get("step", "review"), _clock(attempt.get("started", 0)), attempt["pid"])
    )


def wait_for(attempt):
    return (
        "Wait for it. Every step that changes the ticket, back included, is possible again when it ends or when its "
        "time limit is over, at %s." % _clock(_until(attempt))
    )


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    with os.fdopen(handle, "wb") as out:
        out.write(data if isinstance(data, bytes) else data.encode("utf-8", "replace"))
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, str(path))


class Ticket:
    def __init__(self, repo, name):
        self.name = name
        self.dir = repo.state_root / name
        self.state_path = self.dir / "state.json"
        self.state = {}

    def exists(self):
        return self.state_path.exists()

    def load(self):
        try:
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise Unchecked("The state of ticket %s could not be read." % self.name)
        return self

    def save(self):
        write_atomic(self.state_path, json.dumps(self.state, indent=1, sort_keys=True))

    def audit(self, step, action, how="script"):
        self.dir.mkdir(parents=True, exist_ok=True)
        row = {"at": now(), "step": step, "action": action, "how": how, "generation": self.state.get("generation")}
        with open(self.dir / "audit.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")

    @contextlib.contextmanager
    def change(self):
        with self.lock():
            attempt = live(self.state)
            if attempt:
                raise Refused("%s %s" % (running(attempt), wait_for(attempt)))
            yield self

    @contextlib.contextmanager
    def lock(self, wait=False):
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "lock", "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refused("Another command is working on this ticket. Run this again when it has finished.")
            try:
                if self.exists():
                    self.load()
                yield self
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def record_session(self, session_id, transcript, harness):
        if not session_id:
            return
        row = {"session": session_id, "transcript": transcript or "", "harness": harness}
        if row not in self.sessions():
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.dir / "sessions.jsonl", "a", encoding="utf-8") as out:
                out.write(json.dumps(row) + "\n")

    def sessions(self):
        path = self.dir / "sessions.jsonl"
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                raise Unchecked("The session record of ticket %s is damaged." % self.name)
        return rows


def tickets(repo):
    if not repo.state_root.is_dir():
        return []
    found = []
    for child in sorted(repo.state_root.iterdir()):
        ticket = Ticket(repo, child.name)
        if ticket.exists():
            found.append(ticket.load())
    return found


def current(repo):
    branch = repo.branch()
    all_tickets = tickets(repo)
    for ticket in all_tickets:
        if ticket.state.get("branch") == branch:
            return ticket
    mine = [t for t in all_tickets if t.state.get("checkout") == str(repo.root) and t.state.get("phase") != "finished"]
    if mine:
        raise Refused(
            "This checkout is on %s. Ticket %s lives on %s. Switch back with: git switch %s"
            % (branch or "no branch", mine[-1].name, mine[-1].state["branch"], mine[-1].state["branch"])
        )
    raise Refused("There is no ticket on this branch. Start one with /sdlc <sentence or issue number>.")


def open_tickets(repo, branch):
    return [
        t
        for t in tickets(repo)
        if t.state.get("branch") == branch
        or (t.state.get("checkout") == str(repo.root) and t.state.get("phase") not in ("finished", "stopped"))
    ]
