import os
from pathlib import Path

from core import config, store
from core.result import AFTER_STOP, Refused

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REVIEW_ROUNDS = 2
VERIFY_FAILURES = 2


def require_branch(repo, state):
    if repo.branch() != state["branch"]:
        raise Refused("This ticket lives on %s. Switch with: git switch %s" % (state["branch"], state["branch"]))


def require(repo, ticket, phases, exact_head=True):
    state = ticket.state
    if state["phase"] == "stopped":
        raise Refused("This ticket is stopped for a person: %s" % state.get("stopped", "no reason recorded"))
    require_branch(repo, state)
    repo.require_clean()
    if exact_head and repo.head() != state["head"]:
        raise Refused(
            "HEAD is %s but the recorded head is %s. Only the red and built steps take new commits."
            % (repo.head()[:10], state["head"][:10])
        )
    if state["phase"] not in phases:
        raise Refused(
            "This step does not run now. The ticket is at: %s. Run sdlc-gate next." % state["phase"]
        )


def settings(repo, state):
    cfg, digest = config.load(repo, state["base"], PLUGIN_ROOT)
    if digest != state["config_digest"]:
        raise Refused("The pinned config no longer matches. Run sdlc-gate back intake.")
    return cfg


def require_base(repo, state):
    branch, sha = repo.remote_default()
    if branch != state["default_branch"] or sha != state["base"]:
        raise Refused(
            "The base moved: origin/%s is now %s, the ticket was pinned at %s. Run sdlc-gate back intake to pin again."
            % (branch, sha[:10], state["base"][:10])
        )


def binding(state):
    return {
        "base": state["base"],
        "config": state["config_digest"],
        "proposal": state["proposal"]["digest"],
        "generation": state["generation"],
        "head": state["head"],
    }


def used_up(state):
    if state.get("review_rounds", 0) >= REVIEW_ROUNDS:
        return "%d review rounds are used" % REVIEW_ROUNDS
    if state.get("verify_failures", 0) >= VERIFY_FAILURES:
        return "verify has failed %d times" % VERIFY_FAILURES
    return None


def withdraw(ticket):
    for name in ("pr.md", "pr-title.txt"):
        path = ticket.dir / name
        if path.exists():
            path.replace(ticket.dir / (name + ".withdrawn"))


def stop_ticket(ticket, step, reason):
    ticket.state["done"] = done_count(ticket.state)
    ticket.state["phase"] = "stopped"
    ticket.state["stopped"] = reason
    ticket.state.pop("pending", None)
    ticket.state.pop("finish", None)
    withdraw(ticket)
    ticket.save()
    ticket.audit(step, "stopped: " + reason)
    store.write_atomic(ticket.dir / "stop.md", "# Stopped for a person\n\n%s\n\n%s\n" % (reason, AFTER_STOP))


def done_count(state):
    from core.result import DONE_BY_PHASE

    return DONE_BY_PHASE.get(state.get("phase"), state.get("done", 0))


def inbox(ticket):
    path = ticket.state.get("inbox")
    if not path or not os.path.isdir(path):
        import tempfile

        path = tempfile.mkdtemp(prefix="sdlc-inbox-")
        ticket.state["inbox"] = path
        ticket.save()
    return path
