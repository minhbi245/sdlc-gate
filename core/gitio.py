import os
import subprocess
from pathlib import Path

from core.result import Refused, Unchecked

LOCAL_VARS = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
)

SAFE_OPTIONS = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "protocol.ext.allow=never",
)


def clean_env():
    env = dict(os.environ)
    for name in LOCAL_VARS:
        env.pop(name, None)
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def run(cwd, args, data=None, timeout=120):
    try:
        return subprocess.run(
            ["git", *SAFE_OPTIONS, *args],
            cwd=str(cwd),
            env=clean_env(),
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Unchecked("git could not run: git %s" % args[0])


class Repo:
    def __init__(self, cwd):
        done = run(cwd, ["rev-parse", "--show-toplevel", "--git-common-dir"])
        if done.returncode != 0:
            raise Refused("This folder is not inside a git checkout.")
        lines = done.stdout.decode("utf-8", "replace").splitlines()
        self.root = Path(lines[0]).resolve()
        common = Path(lines[1])
        if not common.is_absolute():
            common = Path(cwd) / common
        self.common = common.resolve()
        self.state_root = self.common / "sdlc"

    def bytes(self, *args, data=None):
        done = run(self.root, list(args), data)
        if done.returncode != 0:
            raise Unchecked("git %s failed" % args[0])
        return done.stdout

    def text(self, *args):
        return self.bytes(*args).decode("utf-8", "replace").strip()

    def ok(self, *args):
        return run(self.root, list(args)).returncode == 0

    def head(self):
        return self.text("rev-parse", "HEAD")

    def branch(self):
        done = run(self.root, ["symbolic-ref", "--quiet", "--short", "HEAD"])
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""

    def require_clean(self):
        dirty = self.bytes("status", "--porcelain", "--untracked-files=all", "-z")
        if not dirty:
            return
        entries = iter(dirty.decode("utf-8", "replace").split("\0"))
        names, only_untracked = [], True
        for entry in entries:
            if not entry:
                continue
            status, name = entry[:2], entry[3:]
            names.append(name)
            only_untracked = only_untracked and status == "??"
            if "R" in status or "C" in status:
                next(entries, None)
        shown = ", ".join(names[:10]) + (" and %d more" % (len(names) - 10) if len(names) > 10 else "")
        if only_untracked:
            raise Refused(
                "The working tree is not clean, only because of untracked files: %s. To go on, move them out of the "
                "checkout, commit them on a branch of your own, or list them in .git/info/exclude, then run this "
                "again." % shown
            )
        raise Refused("The working tree is not clean: %s. Commit or remove these files first." % shown)

    def blob(self, commit, path):
        done = run(self.root, ["cat-file", "blob", "%s:%s" % (commit, path)])
        return done.stdout if done.returncode == 0 else None

    def blobs(self, shas):
        if not shas:
            return {}
        out = self.bytes("cat-file", "--batch", data="".join(s + "\n" for s in shas).encode())
        found, at = {}, 0
        for sha in shas:
            end = out.index(b"\n", at)
            header = out[at:end].split()
            if len(header) != 3:
                raise Unchecked("git could not read an object")
            size = int(header[2])
            found[sha] = out[end + 1 : end + 1 + size]
            at = end + 1 + size + 1
        return found

    def files(self, commit):
        out = self.bytes("ls-tree", "-r", "-z", "--full-tree", commit)
        entries = []
        for record in out.split(b"\0"):
            if not record:
                continue
            meta, path = record.split(b"\t", 1)
            mode, kind, sha = meta.decode().split()
            entries.append((mode, kind, sha, path.decode("utf-8", "surrogateescape")))
        return entries

    def changes(self, old, new):
        out = self.bytes("diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", old, new)
        parts = out.split(b"\0")
        entries = []
        for index in range(0, len(parts) - 1, 2):
            fields = parts[index].decode().lstrip(":").split()
            entries.append(
                {
                    "old_mode": fields[0],
                    "new_mode": fields[1],
                    "old": fields[2],
                    "new": fields[3],
                    "status": fields[4][0],
                    "path": parts[index + 1].decode("utf-8", "surrogateescape"),
                }
            )
        return entries

    def commits(self, old, new):
        if not self.ok("merge-base", "--is-ancestor", old, new):
            raise Refused("The new commits do not descend from %s. History must not be rewritten." % old[:10])
        rows = self.text("rev-list", "--reverse", "--parents", "%s..%s" % (old, new)).splitlines()
        chain = []
        for row in rows:
            ids = row.split()
            if len(ids) != 2:
                raise Refused("Commit %s is a merge commit. Merge commits are not accepted." % ids[0][:10])
            chain.append((ids[0], ids[1]))
        return chain

    def diff(self, old, new, *extra):
        return self.bytes(
            "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--full-index", "--text", *extra, old, new
        )

    def origin_url(self):
        done = run(self.root, ["config", "--get", "remote.origin.url"])
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""

    def remote_default(self):
        if not self.origin_url():
            raise Refused("There is no remote named origin. Add one, then run this again.")
        done = run(self.root, ["ls-remote", "--symref", "origin", "HEAD"])
        if done.returncode != 0:
            raise Unchecked("The remote origin did not answer, so the base could not be checked.")
        branch, sha = "", ""
        for line in done.stdout.decode("utf-8", "replace").splitlines():
            left, _, right = line.partition("\t")
            if left.startswith("ref: refs/heads/") and right == "HEAD":
                branch = left[len("ref: refs/heads/") :]
            elif right == "HEAD":
                sha = left
        if not branch or not sha:
            raise Unchecked("The remote origin did not name its default branch.")
        return branch, sha

    def fetch(self, branch, sha):
        done = run(self.root, ["fetch", "--quiet", "--no-tags", "origin", branch])
        if done.returncode != 0 or not self.ok("cat-file", "-e", sha + "^{commit}"):
            raise Unchecked("The base commit could not be fetched from origin.")
