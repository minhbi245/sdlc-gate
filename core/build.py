import collections
import contextlib
import hashlib
import importlib
import os
import shlex

from core import context, diffs, flow, guard, intake, junit, sandbox
from core.result import Refused, Unchecked

FAMILIES = (("claude", "anthropic"), ("gpt", "openai"), ("codex", "openai"), ("o1", "openai"), ("o3", "openai"), ("o4", "openai"), ("gemini", "google"))


def family(model):
    for prefix, name in FAMILIES:
        if model.lower().startswith(prefix):
            return name
    return None


def _current(repo):
    from core import store

    return store.current(repo)


def _stop(ticket, step, reason):
    context.stop_ticket(ticket, step, reason)
    raise Refused("Stopped for a person: %s." % reason, say="Stopped for a person: %s." % reason)


@contextlib.contextmanager
def _way_on(ticket, advice):
    try:
        yield
    except Refused as problem:
        if problem.do is None and ticket.state.get("phase") != "stopped":
            problem.do = advice
        raise


def _check_commits(repo, ticket, cfg, step, head):
    try:
        diffs.check_commits(repo, cfg, ticket.state["base"], head)
    except diffs.NeedsPerson as problem:
        _stop(ticket, step, str(problem))


def read_report(out, cfg, suffix=""):
    path = out / (cfg["junit"] + suffix)
    real = os.path.realpath(str(path))
    if not real.startswith(os.path.realpath(str(out)) + os.sep) or os.path.islink(str(path)) or not os.path.isfile(real):
        return None
    with open(real, "rb") as handle:
        return handle.read(10_000_000)


def run_suite(box, cfg, tree, label):
    out = box.fresh("out")
    done = box.run(["/bin/sh", "-c", cfg["test"]], tree, cfg["minutes"], out=out)
    if not done.started:
        raise Unchecked("BLOCKED: the test command could not start in the sandbox.")
    report = read_report(out, cfg)
    left = read_report(out, cfg, ".not-run") or b""
    guard.require_no_secret(left, "the list of tests %s that were not run" % label)
    text = done.out + b"\n" + done.err
    guard.require_no_secret(text, "the output of the tests %s" % label)
    if report is not None:
        guard.require_no_secret(report, "the test report %s" % label)
    if done.timed_out:
        raise Unchecked(box.explain("The tests %s did not finish in %s minutes." % (label, cfg["minutes"]), done))
    if report is None:
        reason = "The tests %s wrote no report at SDLC_OUT/%s (exit %s)." % (label, cfg["junit"], done.code)
        raise Unchecked(box.explain(reason, done))
    cases = junit.parse(report, str(tree))
    return done.code, cases, sandbox.tail(done.out, done.err), left.decode("utf-8", "replace").splitlines()


def red(repo, path):
    ticket = _current(repo)
    with ticket.change():
        state = ticket.state
        advice = (
            "Fix what `reason` names and keep exactly one commit on top of the base: git commit --amend, or, if there "
            "are more commits already, git reset --soft %s and commit the test file alone. Then run sdlc-gate red "
            "again." % state["head"]
        )
        with _way_on(ticket, advice):
            context.require(repo, ticket, ("red",), exact_head=False)
            return _red(repo, ticket, context.settings(repo, state), repo.head(), path)


def _red(repo, ticket, cfg, head, path):
    state = ticket.state
    data = intake.read_input(repo, path, "red")
    tests = data.get("tests")
    name = data.get("file")
    if set(data) != {"file", "tests"} or not isinstance(tests, list) or not tests or not isinstance(name, str):
        raise Refused('red needs {"file": path, "tests": [{"name": .., "criteria": [..]}]}.')
    known = [c["id"] for c in state["proposal"]["data"]["criteria"]]
    names = []
    for item in tests:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise Refused("Each test needs a name.")
        criteria = item.get("criteria")
        if not isinstance(criteria, list) or not criteria or any(c not in known for c in criteria):
            raise Refused("Each test needs criteria from: %s." % ", ".join(known))
        names.append(item["name"])
    if len(repo.commits(state["head"], head)) != 1:
        raise Refused("red takes exactly one commit on top of the base: the new test file alone.")
    changes = repo.changes(state["head"], head)
    if len(changes) != 1 or changes[0]["status"] != "A" or changes[0]["path"] != name:
        raise Refused("The red commit must add exactly the one new file %s and nothing else." % name)
    if not guard.matches(name, cfg["test_paths"]):
        raise Refused("%s is not under test_paths (%s)." % (name, ", ".join(cfg["test_paths"])))
    _check_commits(repo, ticket, cfg, "red", head)
    problems, unchecked = diffs.comment_report(repo, state["head"], head)
    if problems or unchecked:
        raise Refused(
            "The red test file must have no new comment and must be checkable: %s." % ", ".join(problems + unchecked)
        )
    with sandbox.Box(repo, cfg, logs=ticket.dir / "logs") as box:
        tree = box.tree(state["base"], head, only=[name])
        _, cases, output, _ = run_suite(box, cfg, tree, "on the old code")
    if not cases:
        raise Refused("No test ran on the old code, so the red test did not run. Last lines:\n" + output)
    for wanted in names:
        case = junit.one(cases, wanted)
        if case is None:
            raise Refused("The report does not hold exactly one case named %r." % wanted)
        if case.status != "failed" or not case.assertion:
            got = "passed" if case.status == "passed" else "%s, not a failed comparison" % case.status
            raise Refused(
                "%r must fail on a comparison on the old code. It %s. Load errors, other exceptions and skips "
                "do not count." % (wanted, got)
            )
    digest = hashlib.sha256(repo.blob(head, name)).hexdigest()
    state["head"] = head
    state["red"] = {"head": head, "file": name, "digest": digest, "tests": tests, "binding": context.binding(state)}
    state["phase"] = "build"
    state.pop("rework", None)
    ticket.save()
    ticket.audit("red", "%s failed on the old code at %s" % (", ".join(names), head[:10]))
    return flow.answer(repo, ticket, "red", say="The new test fails on the old code, on a comparison.")


def writer_models(ticket):
    rows = ticket.sessions()
    if not rows:
        raise Refused("There is no record of which session wrote the code, so the writer's model is unknown.")
    models = set()
    for row in rows:
        try:
            reader = importlib.import_module("harness.%s.transcripts" % row["harness"])
            models |= reader.models(row["transcript"], row["session"])
        except Exception as error:
            if type(error).__name__ != "Unreadable":
                raise
            raise Refused("The models of the writer cannot be checked: %s." % error)
    if not models:
        raise Refused("The writer's model is unknown: no session record holds an answer from a model.")
    return sorted(models)


def require_other_family(models, reviewer_family):
    for model in models:
        name = family(model)
        if name is None:
            raise Refused("A session used a model this version cannot place (%s), so this stops." % model)
        if name == reviewer_family:
            raise Refused("A session used %s, the same model family as the reviewer, so this stops." % model)


def built(repo, path):
    ticket = _current(repo)
    with ticket.change():
        state = ticket.state
        advice = "Fix what `reason` names, commit it if the fix is in the code, then run sdlc-gate built again."
        with _way_on(ticket, advice):
            context.require(repo, ticket, ("build",), exact_head=False)
            context.settings(repo, state)
            return _built(repo, ticket, repo.head(), path)


def _built(repo, ticket, head, path):
    state = ticket.state
    data = intake.read_input(repo, path, "built")
    mapping = data.get("tests")
    known = [c["id"] for c in state["proposal"]["data"]["criteria"]]
    if set(data) != {"tests"} or not isinstance(mapping, dict) or sorted(mapping) != sorted(known):
        raise Refused('built needs {"tests": {..}} with exactly these keys: %s.' % ", ".join(known))
    for criterion, value in mapping.items():
        if isinstance(value, str):
            if not value.startswith("deferred:") or not value[len("deferred:") :].strip():
                raise Refused("%s needs a list of test names or 'deferred: <reason>'." % criterion)
        elif not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
            raise Refused("%s needs a list of test names or 'deferred: <reason>'." % criterion)
    regression = {t["name"] for t in state["red"]["tests"]}
    if not any(isinstance(v, list) and regression.intersection(v) for v in mapping.values()):
        raise Refused("The map must name at least one regression test from red: %s." % ", ".join(sorted(regression)))
    repo.commits(state["head"], head)
    if head == state["red"]["head"]:
        raise Refused(
            "There is no new commit with the fix.", do="Commit the fix on top of the red commit, then run "
            "sdlc-gate built again."
        )
    if state.get("rework_diff") == diffs.diff_digest(repo, state["base"], head):
        raise Refused(
            "There is no new commit with the fix: the diff is the one that was sent back.",
            do="Commit a change that fixes the cause, then run sdlc-gate built again.",
        )
    red_file = state["red"]["file"]
    content = repo.blob(head, red_file)
    if content is None or hashlib.sha256(content).hexdigest() != state["red"]["digest"]:
        raise Refused(
            "The red test file %s changed after red. The fix goes in other files." % red_file,
            do="Restore it with git checkout %s -- %s, commit, then run sdlc-gate built again."
            % (state["red"]["head"], shlex.quote(red_file)),
        )
    try:
        models = writer_models(ticket)
    except Refused as problem:
        problem.do = "Run sdlc-gate built again; if it says this again, stop and report to the person."
        raise
    try:
        require_other_family(models, "openai")
    except Refused as problem:
        _stop(ticket, "built", problem.reason.rstrip("."))
    state["head"] = head
    state["built"] = {"head": head, "map": mapping, "models": models, "binding": context.binding(state)}
    state["phase"] = "gates"
    state.pop("rework", None)
    state.pop("rework_diff", None)
    ticket.save()
    ticket.audit("built", "code at %s by %s" % (head[:10], ", ".join(models)))
    return flow.answer(repo, ticket, "built")


def _back_to_code(ticket, step, reason, do):
    ticket.state["phase"] = "build"
    ticket.state["rework"] = reason
    ticket.save()
    ticket.audit(step, "back to the code: " + reason)
    raise Refused(reason, do=do)


def _rework(repo, ticket, step, reason):
    ticket.state["rework_diff"] = diffs.diff_digest(repo, ticket.state["base"], ticket.state["head"])
    _back_to_code(
        ticket, step, reason, "Run sdlc-gate next, fix the cause with a new commit, then run sdlc-gate built."
    )


def _wrong_name(ticket, step, reason):
    reason += " If only the name in the map is wrong, correct the map; no new commit is needed."
    _back_to_code(
        ticket,
        step,
        reason,
        "Run sdlc-gate next, correct the test names in built.json and run sdlc-gate built again; no new commit is "
        "needed. If the test itself is at fault, fix it with a new commit first.",
    )


def _compare_suites(repo, ticket, old_cases, new_cases, code, output):
    counts = {
        status: sum(1 for c in new_cases if c.status == status) for status in ("passed", "failed", "error", "skipped")
    }
    bad = [c for c in new_cases if c.status in ("failed", "error")]
    if code != 0 or bad or not new_cases:
        reason = "The tests do not pass at the head (exit %s, %d cases, failing: %s)." % (
            code,
            len(new_cases),
            ", ".join(c.name for c in bad[:10]) or "none named",
        )
        broken_before = {c.key for c in old_cases if c.status in ("failed", "error")}
        both = [c.name for c in bad if c.key in broken_before]
        if both:
            reason += " These also fail on the base: %s." % ", ".join(both[:10])
        if not bad:
            reason += " Last lines:\n" + output
        _rework(repo, ticket, "gates", reason)
    before = collections.Counter(c.key for c in old_cases if c.status == "passed")
    after = collections.Counter(c.key for c in new_cases if c.status == "passed")
    for case in old_cases:
        if after[case.key] < before[case.key]:
            _rework(
                repo,
                ticket,
                "gates",
                "The test %r passed %d times at the base and passes %d times at the head."
                % (case.name, before[case.key], after[case.key]),
            )
    return counts


def gates(repo):
    ticket = _current(repo)
    with ticket.change():
        state = ticket.state
        context.require(repo, ticket, ("gates", "review"))
        cfg = context.settings(repo, state)
        context.require_base(repo, state)
        base, head = state["base"], state["head"]
        _check_commits(repo, ticket, cfg, "gates", head)
        problems, unchecked = diffs.comment_report(repo, base, head)
        if unchecked:
            _stop(ticket, "gates", "these files could not be checked for comments: %s" % ", ".join(unchecked[:10]))
        if problems:
            _rework(repo, ticket, "gates", "New comments were added at %s. Remove them." % ", ".join(problems[:10]))
        red_file = state["red"]["file"]
        if hashlib.sha256(repo.blob(head, red_file) or b"").hexdigest() != state["red"]["digest"]:
            _rework(repo, ticket, "gates", "The red test file %s is not the one that failed." % red_file)
        with sandbox.Box(repo, cfg, logs=ticket.dir / "logs") as box:
            try:
                _, old_cases, _, _ = run_suite(box, cfg, box.tree(base, base), "at the base")
            except Refused as problem:
                _stop(ticket, "gates", problem.reason.rstrip("."))
            try:
                code, new_cases, output, not_run = run_suite(box, cfg, box.tree(base, head), "at the head")
            except Refused as problem:
                _rework(repo, ticket, "gates", problem.reason + " Remove it from what the tests print.")
        counts = _compare_suites(repo, ticket, old_cases, new_cases, code, output)
        mapped = {t["name"] for t in state["red"]["tests"]}
        for value in state["built"]["map"].values():
            if isinstance(value, list):
                mapped.update(value)
        for wanted in sorted(mapped):
            case = junit.one(new_cases, wanted)
            if case is None or case.status != "passed":
                _wrong_name(ticket, "gates", "The test name %r does not match exactly one case that ran and passed." % wanted)
        state["gates"] = {
            "binding": context.binding(state),
            "diff": diffs.diff_digest(repo, base, head),
            "tests": counts,
            "base_tests": len(old_cases),
            "not_run": not_run,
            "comments": "no new comments",
            "secrets": "no secret-like string in any commit",
        }
        state["phase"] = "review"
        ticket.save()
        ticket.audit("gates", "passed at %s: %s" % (head[:10], counts))
        say = "Checks passed: %d tests pass at %s, no new comment, no secret-like string." % (counts["passed"], head[:10])
        if not_run:
            say += "\nA person must check these test files:\n" + "\n".join("- %s" % line for line in not_run)
        return flow.answer(repo, ticket, "gates", say=say)
