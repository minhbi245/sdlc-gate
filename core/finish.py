import shlex

from core import context, diffs, flow, github, guard, prtext, store
from core.result import LIMITS, Refused


def _evidence(repo, state):
    head = state["head"]
    binding = context.binding(state)
    records = {"checks": state.get("gates"), "review": state.get("review"), "verify": state.get("verified")}
    for name, record in records.items():
        if not record or record["binding"] != binding:
            raise Refused("The %s evidence does not belong to this commit and generation. Run that step again." % name)
    digest = diffs.diff_digest(repo, state["base"], head)
    if records["checks"]["diff"] != digest or records["review"]["diff"] != digest:
        raise Refused("The diff is not the one that was checked and reviewed.")
    if any(f["blocking"] for f in records["review"]["findings"]):
        raise Refused("The review still has blocking findings.")
    expected = state.get("expected") or {}
    verify = state["verify_results"].get(records["verify"]["key"])
    wanted = (digest, expected.get("digest"), state["config_digest"])
    if not verify or (verify["diff"], verify["cases"], verify["config"]) != wanted:
        raise Refused("The verify evidence does not belong to this diff, these cases and this config. Run verify again.")
    if any(r["diff"] == digest and r["result"] == "FAIL" for r in state["verify_results"].values()):
        raise Refused("verify failed for this diff.")
    approval = state.get("approval") or {}
    if not (expected.get("proposal") == approval.get("digest") == state["proposal"]["digest"]):
        raise Refused("The expected results do not belong to the accepted proposal.")
    return verify, records["review"]


def _protection(state):
    if not state.get("repo"):
        return False, "Branch protection could not be read: origin is not a GitHub remote."
    try:
        missing = github.missing_protection(github.protection(state["repo"], state["default_branch"]))
    except github.Unreadable as problem:
        return False, "Branch protection could not be read (%s)." % problem
    if missing:
        return False, "Branch protection on %s is missing: %s." % (state["default_branch"], ", ".join(missing))
    return True, "Branch protection on %s is complete." % state["default_branch"]


def run(repo):
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require(repo, ticket, ("finish", "finished"))
        context.settings(repo, state)
        context.require_base(repo, state)
        verify, review = _evidence(repo, state)
        title, body, open_rows = prtext.build(state, verify, review)
        guard.require_no_secret(title + "\n" + body, "the PR text")
        path = ticket.dir / "pr.md"
        store.write_atomic(path, body)
        store.write_atomic(ticket.dir / "pr-title.txt", title + "\n")
        complete, line = _protection(state)
        say = ["Title: %s" % title]
        if open_rows:
            names = ", ".join(r["id"] for r in open_rows)
            say.insert(0, "Draft: verify is %s. Not verified: %s." % (verify["result"], names))
            say += ["- %s: %s" % (r["id"], r["manual"] or r["why"] or r["result"]) for r in open_rows]
        say.append("Branch %s is ready and was not pushed. PR text: %s" % (state["branch"], path))
        say.append(line)
        if complete:
            create = [
                "gh", "pr", "create", "--repo", state["repo"], "--base", state["default_branch"],
                "--head", state["branch"], "--title", title, "--body-file", str(path),
            ]
            if open_rows:
                create.append("--draft")
            say.append("To open the PR, a person runs:")
            say.append("git push -u origin %s" % shlex.quote(state["branch"]))
            say.append(" ".join(map(shlex.quote, create)))
        else:
            say.append("No push command is given until the branch protection is complete.")
        say.append(LIMITS)
        state["phase"] = "finished"
        state["finish"] = {"say": "\n".join(say), "title": title, "binding": context.binding(state)}
        ticket.save()
        ticket.audit("finish", title)
        return flow.answer(repo, ticket, "finish")
