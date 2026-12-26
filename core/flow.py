import contextlib

from core import context, store
from core.adapters import agentkit
from core.result import LIMITS, Refused, reply

INTAKE_FIELDS = (
    '{"verdict":"proceed|needs-info|reject","kind":"bug|feature",'
    '"open":{"answer":"yes|no|unsure","reason":""},"risk":{"answer":"yes|no|unsure","reason":""},'
    '"summary":"","files":["path at the base"],"criteria":[{"id":"AC-1","text":""}],'
    '"assumptions":[],"questions":[{"id":"Q-1","question":"","recommended":""}]}'
)


def instructions(repo, ticket):
    state = ticket.state
    phase = state["phase"]
    number = state.get("number")
    subject = "issue #%s: %s" % (number, state["title"]) if number else state["title"]
    if phase == "intake":
        box = context.inbox(ticket)
        return (
            "Ticket %s, %s. Reading the code to write a proposal." % (ticket.name, subject),
            "Read the issue in `issue` and the code. Write JSON of the form %s to %s/intake.json, then run "
            "sdlc-gate intake --file '%s/intake.json'. Ask nothing here: put open points in questions."
            % (INTAKE_FIELDS, box, box),
        )
    if phase == "answers":
        box = context.inbox(ticket)
        lines = ["%s: %s (recommended: %s)" % (q["id"], q["question"], q["recommended"]) for q in state["questions"]]
        return (
            "A few questions before the proposal:\n" + "\n".join(lines),
            "Ask each question with the picker, recommended choice first, free text allowed. Write "
            '{"answers":[{"id":"Q-1","answer":""}]} to %s/answers.json and run sdlc-gate answers --file '
            "'%s/answers.json'." % (box, box),
        )
    if phase == "proposal":
        return (
            state["proposal"]["say"],
            "Put the whole of `say` in your reply, unchanged, then end your turn and wait for the person. "
            "Only the person types /ok. If they write anything else, treat it as a change: run sdlc-gate intake again.",
        )
    if phase == "expected":
        return ("Writing the expected results before any code.", "Run sdlc-gate expected in the background and wait for it.")
    if phase == "red":
        box = context.inbox(ticket)
        return (
            "Expected results are locked. Next: one failing test.",
            "Start the sdlc:builder subagent. It adds exactly one new test file under the test paths, commits it "
            'alone, writes {"file":"","tests":[{"name":"","criteria":["AC-1"]}]} to %s/red.json and runs '
            "sdlc-gate red --file '%s/red.json'. Only criteria that fail on the old code go in red.json. "
            "No code change before red passes. %s"
            % (box, box, agentkit.work().instruction("red")),
        )
    if phase == "build":
        box = context.inbox(ticket)
        note = state.get("rework")
        return (
            ("Back to the code: %s" % note) if note else "The test fails on the old code. Next: the fix.",
            "Start the sdlc:builder subagent. It changes the code, not the red test file, commits, writes "
            '{"tests":{"AC-1":["test name"],"AC-2":"deferred: reason"}} to %s/built.json and runs '
            "sdlc-gate built --file '%s/built.json'. %s" % (box, box, agentkit.work().instruction("build")),
        )
    if phase == "gates":
        return ("The code is committed. Next: the checks.", "Run sdlc-gate gates in the background and wait for it.")
    if phase == "review":
        return ("Checks passed. Next: review by Codex.", "Run sdlc-gate review in the background and wait for it.")
    if phase == "verify":
        return ("Review done. Next: running the program.", "Run sdlc-gate verify.")
    if phase == "finish":
        return ("Verify recorded. Next: the PR text.", "Run sdlc-gate finish.")
    if phase == "finished":
        return (state["finish"]["say"], "Read out `say`. Do nothing more. Never push, open a PR or merge.")
    return (
        "Stopped for a person: %s\n%s" % (state.get("stopped", ""), LIMITS),
        "Read out `say` and stop. Do not work around this.",
    )


def _waiting(attempt):
    return (
        "%s %s" % (store.running(attempt), store.wait_for(attempt)),
        "Wait for the running Codex launch to finish. Do not start it again and change nothing.",
    )


def answer(repo, ticket, step, say=None, extra=None):
    attempt = store.live(ticket.state)
    default_say, do = _waiting(attempt) if attempt else instructions(repo, ticket)
    text = default_say if say is None else say + ("\n" + default_say if ticket.state["phase"] in ("proposal", "answers", "stopped") else "")
    body = reply(ticket.state, step, text, do)
    if ticket.state["phase"] == "intake":
        body["issue"] = ticket.state["text"]
        if ticket.state.get("answers"):
            body["answers"] = ticket.state["answers"]
    if extra:
        body.update(extra)
    return body


def next_step(repo):
    ticket = store.current(repo)
    with contextlib.nullcontext() if store.live(ticket.state) else ticket.lock():
        context.require_branch(repo, ticket.state)
        repo.require_clean()
        return answer(repo, ticket, "next")


def status(repo):
    ticket = store.current(repo)
    state = ticket.state
    facts = {
        "ticket": ticket.name,
        "title": state["title"],
        "phase": state["phase"],
        "tier": state.get("tier"),
        "branch": state["branch"],
        "base": state["base"],
        "head": state["head"],
        "generation": state["generation"],
        "review_rounds": state.get("review_rounds", 0),
        "verify_failures": state.get("verify_failures", 0),
        "not_checked": state.get("not_checked", []),
    }
    say = "Ticket %s is at %s on %s." % (ticket.name, state["phase"], state["branch"])
    if state.get("stopped"):
        say += " Stopped: %s" % state["stopped"]
    do = "Read out `say`. Change nothing."
    attempt = store.live(state)
    if attempt:
        waiting, wait = _waiting(attempt)
        say, do = say + " " + waiting, do + " " + wait
    body = reply(state, "status", say, do)
    body["facts"] = facts
    return body


def back(repo, target):
    if target not in ("intake", "build"):
        raise Refused("back goes to intake or build only.")
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require_branch(repo, state)
        repo.require_clean()
        if target == "build":
            if state["phase"] == "stopped":
                raise Refused("A stopped ticket goes on only with sdlc-gate back intake.")
            used = context.used_up(state)
            if used:
                raise Refused("%s, so back build is not possible. Only sdlc-gate back intake goes on." % used.capitalize())
            if not state.get("red"):
                raise Refused("There is no red test yet, so there is nothing to go back to. Use back intake.")
            state["phase"] = "build"
            state["rework"] = "a person or the script asked to redo the code."
        else:
            _repin(repo, ticket)
        state["generation"] += 1
        state.pop("finish", None)
        state.pop("pending", None)
        context.withdraw(ticket)
        ticket.save()
        ticket.audit("back", "back to " + target)
        return answer(repo, ticket, "back")


def _repin(repo, ticket):
    from core import intake

    state = ticket.state
    branch, sha = repo.remote_default()
    repo.fetch(branch, sha)
    digest = intake.config_at(repo, sha)[1]
    moved = sha != state["base"]
    if moved or repo.head() != sha:
        new_branch = "%s-g%d" % (state["branch_stem"], state["generation"] + 1)
        repo.bytes("switch", "--quiet", "-c", new_branch, sha)
        state["branch"] = new_branch
    state.update(base=sha, head=sha, default_branch=branch, config_digest=digest, phase="intake", answers=[])
    for name in ("proposal", "approval", "red", "built", "gates", "review", "rework", "rework_diff", "verified",
                 "stopped", "questions"):
        state.pop(name, None)
