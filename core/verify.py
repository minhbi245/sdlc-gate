import json
import shlex

from core import context, diffs, flow, guard, sandbox, store
from core.result import Refused

FAILURES = context.VERIFY_FAILURES


def compare(case, code, output):
    lines = iter(line.rstrip() for line in output.split("\n"))
    in_order = all(wanted.rstrip() in lines for wanted in case["lines"])
    return in_order and code == case["exit"]


def _run_case(box, cfg, base, commit, case):
    argv = list(cfg["program"]) + case["args"]
    stdin = None if case.get("stdin") is None else case["stdin"].encode("utf-8", "replace")
    for _ in range(2):
        tree = box.tree(base, commit)
        done = box.run(argv, tree, cfg["verify_minutes"], stdin=stdin)
        out = done.out + (b"\n" if done.out and not done.out.endswith(b"\n") else b"") + done.err
        guard.require_no_secret(out, "the output of the verify case %s" % case["criterion"])
        if done.started and not done.timed_out:
            text = out.decode("utf-8", "replace")
            status = "PASS" if compare(case, done.code, text) else "FAIL"
            return {"command": " ".join(map(shlex.quote, argv)), "output": text, "exit": done.code, "status": status}
    why = "it did not finish in %s minutes" % cfg["verify_minutes"] if done.timed_out else "it could not start"
    command = " ".join(map(shlex.quote, argv))
    last = sandbox.tail(done.out, done.err)
    return {"command": command, "output": "", "exit": None, "status": "BLOCKED", "why": why, "last": last}


def overall(results, only_skipped):
    statuses = [r["status"] for r in results]
    if "FAIL" in statuses:
        return "FAIL"
    if "MANUAL" in statuses or "BLOCKED" in statuses:
        return "BLOCKED"
    if only_skipped:
        return "SKIPPED"
    return "PASS"


def _execute(repo, ticket, cfg):
    state = ticket.state
    base, head = state["base"], state["head"]
    paths = [c["path"] for c in repo.changes(base, head)]
    only_skipped = bool(paths) and bool(cfg["skip_paths"]) and all(guard.matches(p, cfg["skip_paths"]) for p in paths)
    cases = state["expected"]["cases"]
    results = [{"criterion": c["criterion"], "status": "MANUAL", "how": c["manual"]} for c in cases if "manual" in c]
    commands = [c for c in cases if "manual" not in c]
    if commands:
        with sandbox.Box(repo, cfg, logs=ticket.dir / "logs") as box:
            for case in commands:
                entry = _run_case(box, cfg, base, head, case)
                try:
                    old = _run_case(box, cfg, base, base, case)
                except Refused as problem:
                    context.stop_ticket(ticket, "verify", problem.reason.rstrip("."))
                    raise Refused(problem.reason, say="Stopped for a person: %s" % problem.reason)
                entry.update(criterion=case["criterion"], expected=case["lines"], expected_exit=case["exit"])
                entry["base"] = {key: old[key] for key in ("status", "exit", "output")}
                results.append(entry)
    results.sort(key=lambda r: int(r["criterion"].split("-")[1]))
    for entry in results:
        store.write_atomic(
            ticket.dir / "verify" / head / (entry["criterion"] + ".json"), json.dumps(entry, indent=1, ensure_ascii=False)
        )
    return {
        "result": overall(results, only_skipped),
        "criteria": {
            r["criterion"]: {k: r.get(k) for k in ("status", "command", "exit", "how", "why", "last")} for r in results
        },
        "shows_the_bug": any(r.get("base", {}).get("status") == "FAIL" for r in results),
        "ran": len(commands),
        "changed_paths": paths,
        "only_skipped_paths": only_skipped,
    }


def _summary(record):
    lines = []
    for name, entry in record["criteria"].items():
        detail = entry.get("how") if entry["status"] == "MANUAL" else entry.get("command")
        lines.append("%s %s: %s" % (name, "NOT VERIFIED, manual" if entry["status"] == "MANUAL" else entry["status"], detail))
        if entry.get("why"):
            lines.append("  %s. Last lines: %s" % (entry["why"], entry.get("last") or "none"))
    return "\n".join(lines)


def _send_back(repo, ticket, reason, say=None):
    state = ticket.state
    state["phase"] = "build"
    state["rework"] = reason
    state["rework_diff"] = diffs.diff_digest(repo, state["base"], state["head"])
    ticket.save()
    raise Refused(
        reason.split("\n")[0],
        say=say,
        do="Run sdlc-gate next, fix with a new commit, then run sdlc-gate built.",
    )


def run(repo):
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require(repo, ticket, ("verify", "finish"))
        cfg = context.settings(repo, state)
        review = state.get("review")
        if not review or review["binding"] != context.binding(state) or any(f["blocking"] for f in review["findings"]):
            raise Refused("There is no clean review of this commit. Run sdlc-gate review.")
        head = state["head"]
        diff = diffs.diff_digest(repo, state["base"], head)
        cases = state["expected"]["digest"]
        records = state["verify_results"]
        key = store.digest([diff, cases, state["config_digest"]])
        failed = [r for r in records.values() if r["diff"] == diff and r["result"] == "FAIL"]
        record = failed[0] if failed else records.get(key)
        first = record is None
        if first and state["verify_failures"] >= FAILURES:
            context.stop_ticket(ticket, "verify", "verify has failed %d times" % FAILURES)
            raise Refused("verify has failed %d times; stopped for a person" % FAILURES)
        if first:
            try:
                record = _execute(repo, ticket, cfg)
            except Refused as problem:
                if state["phase"] == "stopped":
                    raise
                _send_back(repo, ticket, problem.reason + " Remove it from what the program prints.")
            record.update(diff=diff, cases=cases, config=state["config_digest"])
            records[key] = record
            if record["result"] == "FAIL":
                state["verify_failures"] += 1
        result = record["result"]
        ticket.audit("verify", "%s at %s%s" % (result, head[:10], "" if first else " (first result stands)"))
        summary = _summary(record)
        if result == "FAIL":
            if state["verify_failures"] >= FAILURES or state["review_rounds"] >= context.REVIEW_ROUNDS:
                context.stop_ticket(ticket, "verify", "verify failed and no further round is allowed")
                text = "FAIL. Stopped for a person.\n" + summary
                raise Refused("verify failed; stopped for a person", say=text)
            reason = "verify failed" + ("" if first else " on this diff before; the first result stands")
            _send_back(repo, ticket, reason + ":\n" + summary, say="FAIL\n" + summary)
        state["verified"] = {"key": key, "binding": context.binding(state)}
        state["phase"] = "finish"
        ticket.save()
        say = "%s\n%s" % (result, summary)
        if result == "BLOCKED":
            say += "\nNot everything was verified, so the PR text will be a draft."
        return flow.answer(repo, ticket, "verify", say=say)
