import json
import re
import shutil
import subprocess


class Unreadable(Exception):
    pass


def slug(url):
    found = re.match(
        r"^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.\-]+)/([\w.\-]+?)(?:\.git)?/?$",
        url or "",
    )
    return "%s/%s" % (found.group(1), found.group(2)) if found else None


def _gh(args):
    if not shutil.which("gh"):
        raise Unreadable("gh is not installed")
    try:
        done = subprocess.run(["gh", *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise Unreadable("gh did not answer")
    return done


def _json(args):
    done = _gh(args)
    if done.returncode != 0:
        raise Unreadable("gh could not read GitHub")
    try:
        return json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        raise Unreadable("gh did not return JSON")


def issue(repo_slug, number):
    return _json(["issue", "view", str(number), "--repo", repo_slug, "--json", "number,title,body,state"])


def pulls(repo_slug):
    return _json(["pr", "list", "--repo", repo_slug, "--state", "open", "--limit", "200", "--json", "number,title,body,headRefName"])


def protection(repo_slug, branch):
    done = _gh(["api", "--method", "GET", "repos/%s/branches/%s/protection" % (repo_slug, branch)])
    if done.returncode != 0:
        if b"Branch not protected" in done.stdout + done.stderr:
            return {}
        raise Unreadable("gh could not read the branch protection")
    try:
        return json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        raise Unreadable("gh did not return JSON")


def missing_protection(rules):
    reviews = rules.get("required_pull_request_reviews") or {}
    statuses = rules.get("required_status_checks") or {}
    checks = [
        ("a required approving review", (reviews.get("required_approving_review_count") or 0) >= 1),
        ("approval by someone other than the last pusher", bool(reviews.get("require_last_push_approval"))),
        ("stale approvals dismissed on new commits", bool(reviews.get("dismiss_stale_reviews"))),
        ("required status checks", bool(statuses.get("contexts") or statuses.get("checks"))),
        ("rules applied to administrators", bool((rules.get("enforce_admins") or {}).get("enabled"))),
        ("force pushes blocked", bool(rules) and not (rules.get("allow_force_pushes") or {}).get("enabled", True)),
        ("branch deletion blocked", bool(rules) and not (rules.get("allow_deletions") or {}).get("enabled", True)),
    ]
    return [name for name, present in checks if not present]
