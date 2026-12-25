import hashlib
import json
import os
import re

from core import comments, guard

PLAIN = ("--no-color", "--no-ext-diff", "--no-textconv", "--text", "--src-prefix=a/", "--dst-prefix=b/")


class NeedsPerson(Exception):
    pass


def forbidden(path, cfg):
    if path.lower() == ".sdlc" or path.lower().startswith(".sdlc/"):
        return "a file of the plugin config"
    if guard.never_read(path, cfg["never_read"]):
        return "a never-read file"
    if guard.covers(path, cfg["risky_paths"]):
        return "a risky path"
    if guard.frozen(path, cfg["frozen_paths"]) or guard.matches(path, cfg["data"], fold=True):
        return "a frozen file"
    return None


def left_out(path, blobs, never_read, covered):
    return guard.never_read(path, never_read) or any(blob in covered for blob in blobs)


def covered_files(repo, never_read, base, head):
    found = {}
    for commit in [base] + repo.text("rev-list", "%s..%s" % (base, head)).split():
        for _, kind, blob, path in repo.files(commit):
            if kind == "blob" and guard.never_read(path, never_read):
                found.setdefault(blob, path)
    root, here = str(repo.root), []
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name != ".git"]
        for name in files:
            full = os.path.join(folder, name)
            path = os.path.relpath(full, root)
            if guard.never_read(path, never_read) and os.path.isfile(full) and os.access(full, os.R_OK):
                here.append(path)
    for at in range(0, len(here), 500):
        some = here[at : at + 500]
        for blob, path in zip(repo.text("hash-object", "--", *some).split(), some):
            found.setdefault(blob, path)
    found.pop(repo.text("hash-object", "-t", "blob", "/dev/null"), None)
    return found


def command_files(repo, cfg, base):
    files = {e[3] for e in repo.files(base)}
    try:
        scripts = json.loads((repo.blob(base, "package.json") or b"{}").decode("utf-8")).get("scripts")
    except (UnicodeDecodeError, ValueError, AttributeError):
        scripts = None
    scripts = scripts if isinstance(scripts, dict) else {}
    scripts = {name: text for name, text in scripts.items() if isinstance(text, str)}
    named = {}
    for kind in ("test", "setup"):
        for path in guard.named_files(cfg.get(kind), files, scripts):
            named.setdefault(path.lower(), kind)
    return named


def check_commits(repo, cfg, base, head):
    existing = {e[3].lower() for e in repo.files(base)}
    commands = command_files(repo, cfg, base)
    covered = covered_files(repo, cfg["never_read"], base, head)
    for commit, parent in repo.commits(base, head):
        message = repo.bytes("cat-file", "commit", commit)
        rule = guard.secret_rule(message)
        if rule:
            raise NeedsPerson("commit %s has a secret-like string in its message (rule %s)" % (commit[:10], rule))
        for change in repo.changes(parent, commit):
            path, short = change["path"], commit[:10]
            why = forbidden(path, cfg)
            if why:
                raise NeedsPerson("commit %s touches %s: %s" % (short, why, path))
            twin = covered.get(change["new"]) or covered.get(change["old"])
            if twin:
                raise NeedsPerson(
                    "commit %s touches a copy of a never-read file: %s has the content of %s" % (short, path, twin)
                )
            if path.lower() in commands:
                raise NeedsPerson(
                    "commit %s touches %s: the %s command names this file, so a ticket cannot change it"
                    % (short, path, commands[path.lower()])
                )
            modes = (change["old_mode"], change["new_mode"])
            if "120000" in modes or "160000" in modes:
                raise NeedsPerson("commit %s touches a symlink or submodule: %s" % (short, path))
            if path.lower() in existing and guard.matches(path, cfg["test_paths"], fold=True):
                raise NeedsPerson(
                    "commit %s changes, deletes or renames an existing test file: %s. Only new test files are allowed."
                    % (short, path)
                )
            if change["status"] != "D":
                _require_clean_blob(repo, change, short)


def _require_clean_blob(repo, change, short):
    wanted = [change["new"]] + ([change["old"]] if change["status"] == "M" else [])
    blobs = repo.blobs(wanted)
    data = blobs[change["new"]]
    if b"\0" not in data and change["status"] == "M":
        old = set(blobs[change["old"]].split(b"\n"))
        data = b"\n".join(line for line in data.split(b"\n") if line not in old)
    rule = guard.secret_rule(data) or guard.secret_rule(change["path"])
    if rule:
        raise NeedsPerson("commit %s adds a secret-like string in %s (rule %s)" % (short, change["path"], rule))


def _changed_paths(repo, base, head):
    out = repo.bytes("diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", base, head)
    parts = out.split(b"\0")
    at = 0
    while at < len(parts) - 1:
        status = parts[at][:1]
        count = 2 if status in (b"R", b"C") else 1
        paths = [part.decode("utf-8", "surrogateescape") for part in parts[at + 1 : at + 1 + count]]
        at += 1 + count
        if status != b"D":
            yield paths


def added_lines(repo, base, head):
    added, unread = {}, []
    for paths in _changed_paths(repo, base, head):
        out = repo.bytes("--literal-pathspecs", "diff", *PLAIN, "-M", "-U0", base, head, "--", *paths)
        lines = added.setdefault(paths[-1], set())
        hunks = 0
        for found in re.finditer(rb"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", out, re.MULTILINE):
            start, count = int(found.group(1)), int(found.group(2) or 1)
            lines.update(range(start, start + count))
            hunks += 1
        if not hunks and repo.blob(head, paths[-1]) not in (b"", repo.blob(base, paths[0])):
            unread.append(paths[-1])
    return added, unread


def comment_report(repo, base, head):
    old = {e[3] for e in repo.files(base)}
    added, unchecked = added_lines(repo, base, head)
    problems = []
    for path, lines in sorted(added.items()):
        data = repo.blob(head, path)
        if data is None:
            unchecked.append(path)
            continue
        if b"\0" in data:
            if comments.kind_of(path, "") != "data":
                unchecked.append(path)
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            unchecked.append(path)
            continue
        found, unknown = comments.check(path, text.replace("\r\n", "\n"), lines, path not in old)
        problems += found
        if unknown:
            unchecked.append(path)
    return problems, sorted(set(unchecked))


def diff_digest(repo, base, head):
    return hashlib.sha256(repo.diff(base, head)).hexdigest()
