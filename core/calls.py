import os
import time
import uuid

from core import guard
from core.adapters import codex
from core.result import Refused, Unchecked

LAUNCH_LIMIT = 6


def seen(state):
    return state["phase"], state["head"], state["generation"]


def _running(attempt, cfg):
    if time.time() - attempt.get("started", 0) > cfg["codex_minutes"] * 60 + 60 or not attempt.get("pid"):
        return False
    try:
        os.kill(attempt["pid"], 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def reviewer_call(repo, ticket, step, prompt, schema, cfg, accept, built_from, count=None, uncount=None):
    guard.require_no_secret(prompt, "the text for Codex")
    with ticket.lock():
        state = ticket.state
        if seen(state) != built_from:
            raise Refused("The ticket moved while this step was being prepared. Run it again.")
        lost = state.get("pending")
        if lost:
            if _running(lost, cfg):
                raise Refused("A Codex launch for this ticket is still running (process %s). Wait for it." % lost["pid"])
            ticket.audit(step, "took over the lost launch %s" % lost["id"])
        if state["failed_launches"] >= LAUNCH_LIMIT:
            raise Refused("Codex failed %d times on this ticket, which is the limit. A person takes over." % LAUNCH_LIMIT)
        attempt = {
            "id": uuid.uuid4().hex,
            "step": step,
            "phase": state["phase"],
            "head": state["head"],
            "generation": state["generation"],
            "pid": os.getpid(),
            "started": time.time(),
        }
        state["pending"] = attempt
        if count:
            count(state)
        ticket.save()
        ticket.audit(step, "launch " + attempt["id"])
    try:
        value = codex.Codex().run(prompt, schema, cfg["model"], cfg["effort"], cfg["codex_minutes"])
    except codex.CodexFailed as failed:
        _failed(ticket, attempt, step, uncount if failed.nothing_returned else None)
        raise Unchecked(failed.reason)
    except Refused:
        _failed(ticket, attempt, step, None)
        raise
    with ticket.lock():
        state = ticket.state
        if (
            state.get("pending") != attempt
            or state["phase"] != attempt["phase"]
            or state["generation"] != attempt["generation"]
            or state["head"] != attempt["head"]
            or repo.head() != attempt["head"]
        ):
            ticket.audit(step, "late result of %s refused" % attempt["id"])
            raise Refused("This Codex result came back after the ticket moved on, so it is refused.")
        state.pop("pending")
        try:
            return accept(state, value)
        except Refused:
            if ticket.state.get("phase") in ("build", "stopped"):
                raise
            state["failed_launches"] += 1
            ticket.save()
            ticket.audit(step, "result of %s refused" % attempt["id"])
            raise


def _failed(ticket, attempt, step, uncount):
    with ticket.lock():
        state = ticket.state
        if state.get("pending") == attempt:
            state.pop("pending")
        state["failed_launches"] += 1
        if uncount:
            uncount(state)
        ticket.save()
        ticket.audit(step, "launch %s failed" % attempt["id"])
