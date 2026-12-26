from core.build import family


def _rows(state, verify):
    rows = []
    for criterion in state["proposal"]["data"]["criteria"]:
        name = criterion["id"]
        mapped = state["built"]["map"][name]
        deferred = mapped if isinstance(mapped, str) else None
        entry = verify["criteria"][name]
        if entry["status"] == "MANUAL":
            result = "not verified (manual check)"
        elif verify["result"] == "SKIPPED":
            result = "skipped"
        else:
            result = entry["status"]
        if deferred:
            result += "; test deferred"
        rows.append(
            {
                "id": name,
                "text": criterion["text"],
                "test": deferred or ", ".join(mapped),
                "result": result,
                "passed": entry["status"] == "PASS" and verify["result"] != "SKIPPED" and not deferred,
                "manual": entry.get("how"),
                "deferred": deferred,
                "why": entry.get("why"),
            }
        )
    return rows


def _cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def build(state, verify, review):
    data = state["proposal"]["data"]
    rows = _rows(state, verify)
    open_rows = [r for r in rows if not r["passed"]]
    title = ("Draft: " if open_rows else "") + state["title"]
    gates = state["gates"]
    lines = []
    if open_rows:
        lines.append("Not verified: " + "; ".join("%s (%s)" % (r["id"], r["result"]) for r in open_rows) + ".")
        lines.append("")
    lines += ["## Goal", "", data["summary"].strip(), ""]
    if state["number"]:
        lines += ["Refs #%d" % state["number"], ""]
    lines += ["## Criteria", "", "| Criterion | Text | Test | Verify |", "| --- | --- | --- | --- |"]
    lines += ["| %s | %s | %s | %s |" % (r["id"], _cell(r["text"]), _cell(r["test"]), r["result"]) for r in rows]
    lines += ["", "## Evidence", ""]
    lines.append("- Commit: %s on %s, from base %s" % (state["head"], state["branch"], state["base"]))
    lines.append(
        "- Tests at the head: %d passed, %d skipped. Tests at the base: %d cases."
        % (gates["tests"]["passed"], gates["tests"]["skipped"], gates["base_tests"])
    )
    lines.append(
        "- Red run: %s failed on a comparison at %s, in %s"
        % (", ".join(t["name"] for t in state["red"]["tests"]), state["red"]["head"][:10], state["red"]["file"])
    )
    lines.append("- Comment check: %s" % gates["comments"])
    lines.append("- Secret check: %s" % gates["secrets"])
    lines.append("- Reviewer: Codex, model %s, effort %s, family openai" % (review["model"], review["effort"]))
    writers = state["built"]["models"]
    lines.append("- Writer: %s, family %s" % (", ".join(writers), ", ".join(sorted({family(m) for m in writers}))))
    lines.append("- Verify: %s" % verify["result"])
    if verify["ran"] and not verify["shows_the_bug"]:
        lines.append("- These cases do not show the original bug: none of them fails on the base.")
    lines += ["", "## Review notes", ""]
    others = [f for f in review["findings"] if not f["blocking"]]
    lines += [
        "- %s %s%s: %s (%s)"
        % (f["id"], f["severity"], "" if f["severity"] == "minor" else ", concern without full proof", _cell(f["summary"]), _cell(f["place"]))
        for f in others
    ] or ["- none"]
    if review.get("binary"):
        lines += ["", "## Not reviewed, binary", ""]
        lines += ["- %s: not reviewed, binary" % _cell(path) for path in review["binary"]]
    lines += ["", "## Deferred criteria", ""]
    lines += ["- %s: %s" % (r["id"], _cell(r["deferred"])) for r in rows if r["deferred"]] or ["- none"]
    lines += ["", "## Assumptions", ""]
    lines += ["- %s" % _cell(a) for a in data["assumptions"]] or ["- none"]
    lines += ["", "## Checks a person must do", ""]
    checks = ["- %s: %s" % (r["id"], _cell(r["manual"] or r["why"])) for r in rows if r["manual"] or r["why"]]
    checks += ["- %s" % _cell(line) for line in gates.get("not_run", [])]
    lines += checks or ["- none"]
    lines += ["", "## Skipped", "", "- Plan and plan audit: a Tier 1 bug has no plan document."]
    if verify["only_skipped_paths"]:
        lines.append("- Every changed path matches verify.skip_paths.")
    if state["not_checked"]:
        lines += ["- Not verified at start: %s" % n for n in state["not_checked"]]
    return title, "\n".join(lines) + "\n", open_rows
