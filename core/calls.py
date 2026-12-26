import os
import time
import uuid

from core import context, guard
from core.adapters import codex
from core.result import Refused, Unchecked

LAUNCH_LIMIT = 6


def seen(state):
    return state["phase"], state["head"], state["generation"]


def reviewer_call(repo, ticket, step, prompt, schema, cfg, accept, built_from):
    guard.require_no_secret(prompt, "the text for Codex")
    with ticket.change():
        state = ticket.state
        if seen(state) != built_from:
            raise Refused("The ticket moved while this step was being prepared. Run it again.")
        lost = state.get("pending")
        if lost:
            ticket.audit(step, "took over the lost launch %s" % lost["id"])
        if state["failed_launches"] >= LAUNCH_LIMIT:
            reason = "Codex failed %d times on this ticket, which is the limit. A person takes over." % LAUNCH_LIMIT
            context.stop_ticket(ticket, step, reason)
            raise Refused(reason)
        attempt = {
            "id": uuid.uuid4().hex,
            "step": step,
            "phase": state["phase"],
            "head": state["head"],
            "generation": state["generation"],
            "pid": os.getpid(),
            "started": time.time(),
            "minutes": cfg["codex_minutes"],
        }
        state["pending"] = attempt
        state["failed_launches"] += 1
        ticket.save()
        ticket.audit(step, "launch " + attempt["id"])
    try:
        value = codex.Codex().run(prompt, schema, cfg["model"], cfg["effort"], cfg["codex_minutes"])
    except codex.CodexFailed as failed:
        _failed(ticket, attempt, step)
        raise Unchecked(failed.reason)
    except Refused:
        _failed(ticket, attempt, step)
        raise
    with ticket.lock(wait=True):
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
        state["failed_launches"] -= 1
        try:
            return accept(state, value)
        except Refused:
            if ticket.state.get("phase") in ("build", "stopped"):
                raise
            state["failed_launches"] += 1
            ticket.save()
            ticket.audit(step, "result of %s refused" % attempt["id"])
            raise


def _failed(ticket, attempt, step):
    with ticket.lock(wait=True):
        if ticket.state.get("pending") == attempt:
            ticket.state.pop("pending")
            ticket.save()
        ticket.audit(step, "launch %s failed" % attempt["id"])
