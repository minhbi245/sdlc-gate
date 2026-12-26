import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True

OK_COMMAND = "sdlc:ok"


def state_root(cwd):
    at = os.path.abspath(cwd or os.getcwd())
    while True:
        dot = os.path.join(at, ".git")
        if os.path.isdir(dot):
            return os.path.join(dot, "sdlc")
        if os.path.isfile(dot):
            with open(dot, encoding="utf-8") as handle:
                target = handle.read().split("gitdir:", 1)[-1].strip()
            if not os.path.isabs(target):
                target = os.path.join(at, target)
            common = os.path.join(target, "commondir")
            if os.path.isfile(common):
                with open(common, encoding="utf-8") as handle:
                    target = os.path.join(target, handle.read().strip())
            return os.path.join(os.path.realpath(target), "sdlc")
        parent = os.path.dirname(at)
        if parent == at:
            return None
        at = parent


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))


def deny(reason):
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def approve(event):
    from core import intake
    from core.gitio import Repo
    from core.result import Stop
    from harness.claude import transcripts

    try:
        said = transcripts.said(event.get("transcript_path") or "")
    except transcripts.Unreadable:
        said = None
    try:
        repo = Repo(event.get("cwd") or os.getcwd())
        intake.approve(
            repo,
            event.get("session_id") or "",
            event.get("command_args") or "",
            os.environ,
            said,
            event.get("cwd") or str(repo.root),
        )
        record(event, repo)
    except Stop as stop:
        block("sdlc: " + stop.reason)
    except Exception as error:
        block("sdlc: /ok could not be checked (%s), so it was not recorded." % type(error).__name__)


def record(event, repo):
    from core import store

    for ticket in store.open_tickets(repo, repo.branch()):
        ticket.record_session(event.get("session_id"), event.get("transcript_path"), "claude")
        written = event.get("agent_transcript_path")
        if written and (event.get("agent_type") != "" or os.path.isfile(written)):
            ticket.record_session("%s#%s" % (event.get("session_id"), event.get("agent_id")), written, "claude")


def main():
    event = json.load(sys.stdin)
    name = event.get("hook_event_name")
    if name == "UserPromptExpansion":
        if event.get("command_name") == OK_COMMAND:
            approve(event)
        return
    root = state_root(event.get("cwd"))
    if not root or not os.path.isdir(root):
        return
    from core import store
    from core.gitio import Repo

    repo = Repo(event.get("cwd") or os.getcwd())
    if not store.open_tickets(repo, repo.branch()):
        return
    record(event, repo)
    if name == "PreToolUse":
        from core import fence

        reason = fence.refuse(repo, event.get("tool_name"), event.get("tool_input") or {}, event.get("cwd"))
        if reason:
            deny("sdlc: " + reason)


if __name__ == "__main__":
    main()
