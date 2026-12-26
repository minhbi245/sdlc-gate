import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

from core import config, context, flow, github, guard, store
from core.adapters import agentkit, codex
from core.result import LIMIT_APPS, LIMIT_FEATURES, LIMITS, Refused, Unchecked, reply

ATTENDED = "CLAUDE_CODE_SESSION_ATTENDED"
UNATTENDED = ("CLAUDE_CODE_HOST_SCHEDULED_RUN", "CLAUDE_CODE_REMOTE")


def config_at(repo, sha):
    return config.load(repo, sha, context.PLUGIN_ROOT)


def _slug(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return "-".join(re.findall(r"[a-z0-9]+", plain)[:6])[:40].strip("-")


def _branches(repo):
    local = repo.text("for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    remote = repo.text("ls-remote", "--heads", "origin").splitlines()
    return local + [line.split("refs/heads/", 1)[1] for line in remote if "refs/heads/" in line]


def _duplicates(repo, name, number, repo_slug):
    stem = "sdlc/%s" % name
    for branch in _branches(repo):
        if branch == stem or branch.startswith(stem + "-"):
            raise Refused("A branch for this ticket already exists: %s. It is a duplicate, so this stops." % branch)
        if number and re.match(r"^(?:[\w.\-]+/)*%d-" % number, branch):
            raise Refused("Branch %s already carries issue number %d. It is a duplicate, so this stops." % (branch, number))
    if not number:
        return ["open issues and pull requests that repeat this sentence: not checked"]
    try:
        pulls = github.pulls(repo_slug)
    except github.Unreadable as problem:
        return ["open pull requests for this issue: not verified (%s)" % problem]
    for pull in pulls:
        text = "%s\n%s" % (pull.get("title") or "", pull.get("body") or "")
        head = pull.get("headRefName") or ""
        if re.search(r"#%d\b" % number, text) or re.match(r"^(?:[\w.\-]+/)*%d-" % number, head):
            raise Refused("Open pull request #%s already covers issue #%d." % (pull.get("number"), number))
    return []


def _adapters(repo, cfg):
    work = agentkit.work()
    reviewer = codex.Codex()
    disabled = saved_choice().get("disabled") or []
    for adapter in (work, reviewer):
        if adapter.name in disabled:
            raise Refused("The adapter %s is turned off in your saved choice, so this stops." % adapter.name)
    missing = work.check(repo.root)
    if missing:
        raise Refused(work.missing_message(missing))
    if not reviewer.detect(repo.root):
        raise Refused("Codex is not installed. This preview needs it as the reviewer.")
    for tool in ("claude", "codex"):
        if tool not in cfg["allowed_tools"]:
            raise Refused("The repo config does not allow %s in allowed_tools, so this stops." % tool)
    return {"work": work.name, "reviewer": reviewer.name}


def choice_path():
    return Path(os.path.expanduser("~")) / ".config" / "sdlc-gate" / "adapters.json"


def saved_choice():
    path = choice_path()
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Unchecked("Your adapter choice file could not be read: %s" % path)
    return value if isinstance(value, dict) else {}


def start(repo, words):
    wanted = " ".join(words).strip()
    if not wanted:
        raise Refused("Say what to fix: /sdlc <sentence> or /sdlc <issue number>.")
    number_match = re.match(r"^#?(\d+)$", wanted)
    number = int(number_match.group(1)) if number_match else None
    name = str(number) if number else "local-" + hashlib.sha256(" ".join(wanted.lower().split()).encode()).hexdigest()[:8]
    ticket = store.Ticket(repo, name)
    if ticket.exists():
        return _resume(repo, ticket)
    guard.require_no_secret(wanted, "the request")
    repo.require_clean()
    branch, sha = repo.remote_default()
    repo.fetch(branch, sha)
    cfg, config_digest = config_at(repo, sha)
    adapters = _adapters(repo, cfg)
    repo_slug = github.slug(repo.origin_url())
    if number:
        if not repo_slug:
            raise Refused("An issue number needs a GitHub remote. Describe the bug in a sentence instead.")
        try:
            issue = github.issue(repo_slug, number)
        except github.Unreadable as problem:
            raise Unchecked("Issue #%d could not be read: %s." % (number, problem))
        if str(issue.get("state", "")).upper() != "OPEN":
            raise Refused("Issue #%d is not open." % number)
        title = issue.get("title") or "issue %d" % number
        text = "%s\n\n%s" % (title, issue.get("body") or "")
        guard.require_no_secret(text, "issue #%d" % number)
    else:
        title, text = wanted, wanted
    not_checked = _duplicates(repo, name, number, repo_slug)
    stem = "sdlc/%s" % name
    slug = _slug(title)
    ticket_branch = stem + ("-" + slug if slug else "")
    with ticket.lock():
        ticket.state = {
            "ticket": name,
            "number": number,
            "title": title.strip().splitlines()[0][:200],
            "text": text,
            "repo": repo_slug,
            "branch": ticket_branch,
            "branch_stem": ticket_branch,
            "checkout": str(repo.root),
            "base": sha,
            "head": sha,
            "default_branch": branch,
            "config_digest": config_digest,
            "adapters": adapters,
            "generation": 1,
            "phase": "intake",
            "open_yes": False,
            "risk_yes": False,
            "floor": 1,
            "feature": False,
            "tier": 1,
            "not_checked": not_checked,
            "review_rounds": 0,
            "failed_launches": 0,
            "verify_failures": 0,
            "verify_results": {},
            "answers": [],
        }
        ticket.save()
        repo.bytes("switch", "--quiet", "-c", ticket_branch, sha)
        ticket.audit("start", "pinned %s on %s" % (sha, branch))
        return flow.answer(repo, ticket, "start")


def _resume(repo, ticket):
    with ticket.change():
        state = ticket.state
        never_switched = state["phase"] == "intake" and state["head"] == state["base"]
        if never_switched and not repo.ok("show-ref", "--verify", "--quiet", "refs/heads/" + state["branch"]):
            repo.require_clean()
            repo.bytes("switch", "--quiet", "-c", state["branch"], state["base"])
        context.require_branch(repo, state)
        repo.require_clean()
        if state["phase"] not in ("red", "build", "stopped") and repo.head() != state["head"]:
            raise Refused("HEAD is %s but the recorded head is %s." % (repo.head()[:10], state["head"][:10]))
        return flow.answer(repo, ticket, "start", say="Resuming ticket %s. Nothing was reset." % ticket.name)


def read_input(repo, path, name):
    try:
        raw = open(path, "rb").read(200001)
    except OSError:
        raise Refused("The %s file could not be read: %s" % (name, path))
    if len(raw) > 200000:
        raise Refused("The %s file is too large." % name)
    guard.require_no_secret(raw, "the %s file" % name)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("The %s file is not valid JSON." % name)
    if not isinstance(value, dict):
        raise Refused("The %s file must hold a JSON object." % name)
    guard.require_no_secret(value, "the %s file" % name)
    return value


def _require_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Refused("%s must be a non-empty text." % name)
    return value.strip()


def _proposal_data(repo, state, data):
    wanted = {"verdict", "kind", "open", "risk", "summary", "files", "criteria", "assumptions", "questions"}
    missing = sorted(wanted - set(data))
    if missing:
        raise Refused("intake is missing: %s." % ", ".join(missing))
    extra = sorted(set(data) - wanted)
    if extra:
        raise Refused("intake has unknown fields: %s." % ", ".join(extra))
    if data["kind"] not in ("bug", "feature"):
        raise Refused("kind must be bug or feature.")
    for key in ("open", "risk"):
        value = data[key]
        if not isinstance(value, dict) or value.get("answer") not in ("yes", "no", "unsure"):
            raise Refused("%s.answer must be yes, no or unsure." % key)
        _require_text(value.get("reason"), key + ".reason")
    _require_text(data["summary"], "summary")
    for key in ("files", "criteria", "assumptions", "questions"):
        if not isinstance(data[key], list):
            raise Refused("%s must be a list." % key)
    if not data["files"]:
        raise Refused("files must name at least one file that exists at the base.")
    known = {path: mode for mode, kind, sha, path in repo.files(state["base"]) if kind == "blob"}
    for path in data["files"]:
        if not isinstance(path, str) or path not in known:
            raise Refused("This file does not exist at the base: %s" % path)
    if not data["criteria"]:
        raise Refused("criteria must hold at least AC-1.")
    for index, item in enumerate(data["criteria"], 1):
        if not isinstance(item, dict) or item.get("id") != "AC-%d" % index:
            raise Refused("criteria ids must be AC-1, AC-2 and so on, in order.")
        _require_text(item.get("text"), item["id"])
    for item in data["assumptions"]:
        _require_text(item, "each assumption")
    seen = set()
    for item in data["questions"]:
        if not isinstance(item, dict):
            raise Refused("each question must be an object with id, question and recommended.")
        for key in ("id", "question", "recommended"):
            _require_text(item.get(key), "question " + key)
        if item["id"] in seen:
            raise Refused("Question %s appears twice." % item["id"])
        seen.add(item["id"])
    return data


def _tier(state):
    computed = 1 + (1 if state["open_yes"] else 0) + (2 if state["risk_yes"] else 0)
    return max(computed, state["floor"], state["tier"])


def _scope_reason(state):
    reasons = []
    if state["feature"]:
        reasons.append("it is a feature")
    if state["tier"] != 1:
        reasons.append("it is Tier %d, and this preview runs Tier 1 only" % state["tier"])
    used = context.used_up(state)
    if used:
        reasons.append(used)
    return " and ".join(reasons)


def _proposal_text(state, cfg):
    data = state["proposal"]["data"]
    scope = _scope_reason(state)
    subject = "issue #%d" % state["number"] if state["number"] else state["ticket"]
    lines = [
        "Proposal for %s: %s" % (subject, data["summary"].strip()),
        "Tier %d %s." % (state["tier"], data["kind"]),
        "Open questions: %s. %s" % (data["open"]["answer"], data["open"]["reason"].strip()),
        "Risk: %s. %s" % (data["risk"]["answer"], data["risk"]["reason"].strip()),
    ]
    if not scope:
        lines.append("Will run: expected results, a failing test, the fix, checks, review by Codex, verify.")
        lines.append("Skipped: plan and plan audit, because a Tier 1 bug has no plan document.")
    lines.append("Criteria:")
    lines += ["- %s: %s" % (c["id"], c["text"].strip()) for c in data["criteria"]]
    lines.append("Assumptions:")
    lines += ["- %s" % a.strip() for a in data["assumptions"]] or ["- none"]
    if state["answers"]:
        lines.append("Your answers, read back:")
        lines += ["- %s %s -> %s" % (a["id"], a["question"], a["answer"]) for a in state["answers"]]
    lines.append("Files: %s" % ", ".join(data["files"]))
    if state["not_checked"]:
        lines.append("Not verified: %s." % "; ".join(state["not_checked"]))
    if not cfg["program"]:
        lines.append("The config names no program to run, so verify will be BLOCKED and the PR text will be a draft.")
    lines += [LIMIT_APPS, LIMIT_FEATURES]
    if scope:
        lines.append("This stops here: %s. /ok is not accepted for it." % scope)
    else:
        lines.append("Type /ok to start, or write what to change.")
    return "\n".join(lines)


def _settle(repo, ticket, step):
    state = ticket.state
    cfg = context.settings(repo, state)
    state["tier"] = _tier(state)
    proposal = state["proposal"]
    proposal["say"] = _proposal_text(state, cfg)
    proposal["made_at"] = store.now()
    proposal["digest"] = store.digest(
        [proposal["data"], state["answers"], state["tier"], state["base"], state["config_digest"], proposal["say"]]
    )
    state.pop("approval", None)
    scope = _scope_reason(state)
    if scope:
        context.stop_ticket(ticket, step, scope + ". The proposal is shown and nothing more is run.")
        return reply(state, step, proposal["say"], "Read out `say` and stop. No /ok is accepted for this.")
    state["phase"] = "proposal"
    ticket.save()
    ticket.audit(step, "proposal " + proposal["digest"])
    return flow.answer(repo, ticket, step)


def intake(repo, path):
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require(repo, ticket, ("intake", "proposal"))
        data = read_input(repo, path, "intake")
        if data.get("verdict") != "proceed":
            verdict = str(data.get("verdict"))[:40]
            context.stop_ticket(ticket, "intake", "the verdict is %s, not proceed." % verdict)
            raise Refused("The verdict is %s, not proceed, so the ticket stops." % verdict)
        _proposal_data(repo, state, data)
        state["open_yes"] = state["open_yes"] or data["open"]["answer"] != "no"
        state["risk_yes"] = state["risk_yes"] or data["risk"]["answer"] != "no"
        state["tier"] = _tier(state)
        state["feature"] = state["feature"] or data["kind"] == "feature"
        answered = {(a["id"], a["question"]) for a in state["answers"]}
        pending = [q for q in data["questions"] if (q["id"], q["question"]) not in answered]
        state["proposal"] = {"data": data}
        if pending:
            state["phase"] = "answers"
            state["questions"] = pending
            state.pop("approval", None)
            ticket.save()
            ticket.audit("intake", "%d questions" % len(pending))
            return flow.answer(repo, ticket, "intake")
        return _settle(repo, ticket, "intake")


def answers(repo, path):
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require(repo, ticket, ("answers",))
        data = read_input(repo, path, "answers")
        given = data.get("answers")
        if not isinstance(given, list):
            raise Refused("answers must be a list.")
        by_id = {}
        for item in given:
            if not isinstance(item, dict) or item.get("id") in by_id:
                raise Refused("each answer needs a distinct id and an answer.")
            by_id[item.get("id")] = _require_text(item.get("answer"), "each answer")
        wanted = [q["id"] for q in state["questions"]]
        if sorted(by_id, key=str) != sorted(wanted):
            raise Refused("Answer every question, and no other: %s." % ", ".join(wanted))
        for question in state["questions"]:
            state["answers"].append(
                {"id": question["id"], "question": question["question"], "answer": by_id[question["id"]]}
            )
        state["phase"] = "intake"
        state["questions"] = []
        ticket.save()
        ticket.audit("answers", "answered " + ", ".join(wanted), "session")
        return flow.answer(repo, ticket, "answers", say="Answers recorded. Hand in the full intake again.")


def raise_tier(repo, tier):
    if tier not in (2, 3, 4):
        raise Refused("raise takes --tier 2, 3 or 4. A tier is never lowered.")
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        context.require_branch(repo, state)
        repo.require_clean()
        if tier <= state["tier"]:
            raise Refused("The ticket is already at Tier %d. A tier is never lowered." % state["tier"])
        state["floor"] = tier
        state["tier"] = tier
        state["generation"] += 1
        state.pop("approval", None)
        ticket.audit("raise", "tier %d" % tier, "session")
        if state.get("proposal", {}).get("data"):
            return _settle(repo, ticket, "raise")
        ticket.save()
        return flow.answer(repo, ticket, "raise")


def squash(text):
    return "".join(c for c in unicodedata.normalize("NFC", text).lower() if c.isalnum())


def _after(stamp, made_at):
    import datetime

    try:
        said = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        made = datetime.datetime.fromisoformat(made_at)
        return said >= made - datetime.timedelta(milliseconds=1)
    except (ValueError, TypeError):
        return False


def approve(repo, session_id, args, env, said, cwd):
    ticket = store.current(repo)
    with ticket.change():
        state = ticket.state
        if (args or "").strip():
            raise Refused("/ok takes no text. To change the proposal, write the change without /ok.")
        steps = "To go on in a terminal: cd '%s', then claude --resume %s, then type /ok." % (cwd, session_id)
        if env.get(ATTENDED) != "1":
            raise Refused(
                "This session is not marked as attended (%s is not 1), so /ok is not accepted. %s" % (ATTENDED, steps)
            )
        if any(name in env for name in UNATTENDED):
            raise Refused("This is a scheduled or remote session, so /ok is not accepted. " + steps)
        if state["phase"] == "stopped":
            raise Refused(
                "This ticket is stopped, so /ok is not accepted: %s\n%s" % (state.get("stopped", ""), LIMITS)
            )
        if state["phase"] != "proposal":
            raise Refused("No proposal is waiting for /ok. The ticket is at: %s." % state["phase"])
        context.require(repo, ticket, ("proposal",))
        if said is None:
            raise Refused("The session transcript could not be read, so it cannot be checked that the proposal was shown.")
        want = squash(state["proposal"]["say"])
        shown = any(want and want in squash(text) and _after(stamp, state["proposal"]["made_at"]) for stamp, text in said)
        if not shown:
            raise Refused(
                "The whole proposal has not been shown in this session since it was made. "
                "Ask for it (sdlc-gate next), read it, then type /ok."
            )
        state["approval"] = {
            "digest": state["proposal"]["digest"],
            "session": session_id,
            "by": "typed command",
            "at": store.now(),
        }
        state["phase"] = "expected"
        ticket.save()
        ticket.audit("ok", "started the Tier 1 run", "typed command")
        return "/ok recorded for ticket %s. Run sdlc-gate next." % ticket.name
