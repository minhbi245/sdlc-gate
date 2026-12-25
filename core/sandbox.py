import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from core import guard, store
from core.result import Unchecked

SANDBOX = "/usr/bin/sandbox-exec"
RUNNERS = Path(__file__).resolve().parent / "runners"
SYSTEM_READS = ("/usr", "/bin", "/sbin", "/System", "/Library/Developer", "/opt/homebrew", "/private/etc/ssl")
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
PRIVATE = (".ssh", ".aws", ".config", ".claude", ".codex", ".gnupg", ".netrc", "Library/Keychains")
LIMIT = 2_000_000
MIME_TYPES = "/private/etc/apache2/mime.types"
LOCAL_PREFIXES = ("/opt/homebrew", "/usr/local")
PYTHON_NAME = re.compile(r"^python(?:\d+(?:\.\d+)*)?$")


def require():
    if sys.platform != "darwin" or not os.access(SANDBOX, os.X_OK):
        raise Unchecked("BLOCKED: this preview runs repo commands only on macOS with sandbox-exec.")


def quote(path):
    return '"%s"' % str(path).replace("\\", "\\\\").replace('"', '\\"')


def _python_facts(binary):
    try:
        done = subprocess.run(
            [binary, "-I", "-c", "import json,sys;print(json.dumps([sys.executable,sys.base_prefix]))"],
            capture_output=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )
        return json.loads(done.stdout.decode())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise Unchecked("The python3 on PATH could not be asked where it is installed.")


def tool_roots(words, checkout):
    home = Path(os.path.realpath(os.path.expanduser("~")))
    inside_repo = os.path.realpath(str(checkout)) + os.sep
    folders, files, path = [], [], []
    for word in words:
        if os.sep in word and not os.path.isabs(word):
            continue
        found = word if os.path.isabs(word) else shutil.which(word)
        if not found or not os.path.isfile(found):
            continue
        real = os.path.realpath(found)
        if real.startswith(inside_repo):
            continue
        python = bool(PYTHON_NAME.match(os.path.basename(word)))
        prefix = os.path.dirname(os.path.dirname(real))
        if python:
            real, prefix = _python_facts(real)
            real, prefix = os.path.realpath(real), os.path.realpath(prefix)
        bin_dir = os.path.dirname(real)
        path.append(bin_dir)
        files.append(real)
        if not python and os.path.basename(bin_dir) != "bin":
            continue
        for root in (prefix, bin_dir):
            inside = Path(root)
            too_wide = inside == home or inside in home.parents or inside == Path("/")
            if inside != home and home in inside.parents:
                relative = inside.relative_to(home)
                too_wide = len(relative.parts) < 2 or relative.parts[0] in PRIVATE
            if not too_wide:
                folders.append(root)
    return sorted(set(folders)), sorted(set(files)), list(dict.fromkeys(path))


def profile(folders, files, writable, hidden, network):
    reads = " ".join("(subpath %s)" % quote(p) for p in list(SYSTEM_READS) + list(folders) + list(writable))
    reads += "".join(" (literal %s)" % quote(p) for p in list(files) + [MIME_TYPES])
    lines = [
        "(version 1)",
        "(deny default)",
        '(import "system.sb")',
        "(allow process-fork)",
        "(allow process-exec)",
        "(allow signal (target same-sandbox))",
        "(allow sysctl-read)",
        "(allow file-read-metadata)",
        "(allow ipc-posix-sem)",
    ]
    home = os.path.realpath(os.path.expanduser("~"))
    for secret in [os.path.join(home, name) for name in PRIVATE] + list(hidden):
        lines.append("(deny file-read-data file-write* (subpath %s))" % quote(secret))
    lines.append('(allow file-read* (literal "/") %s)' % reads)
    for prefix in LOCAL_PREFIXES:
        for name in ("var", "etc"):
            lines.append("(deny file-read-data (subpath %s))" % quote("%s/%s" % (prefix, name)))
        lines.append("(allow file-read-data (subpath %s))" % quote(prefix + "/etc/ca-certificates"))
        lines.append('(allow file-read-data (regex #"^%s/etc/openssl[^/]*/(cert\\.pem$|openssl\\.cnf$|certs/)"))' % prefix)
    for secret in hidden:
        lines.append("(deny file-read-data (subpath %s))" % quote(secret))
    writes = " ".join("(subpath %s)" % quote(p) for p in writable)
    lines.append('(allow file-write* %s (literal "/dev/null"))' % writes)
    lines.append("(deny appleevent-send)")
    lines.append("(deny mach-register)")
    lines.append("(deny mach-lookup)")
    names = ["com.apple.system.opendirectoryd.libinfo", "com.apple.system.logger", "com.apple.system.notification_center"]
    if network:
        lines.append("(allow network*)")
        lines.append("(allow system-socket)")
        names += ["com.apple.dnssd.service", "com.apple.trustd.agent", "com.apple.SystemConfiguration.configd"]
    else:
        lines.append("(deny network*)")
    lines.append("(allow mach-lookup %s)" % " ".join('(global-name "%s")' % n for n in names))
    return "\n".join(lines) + "\n"


def open_to_tests(entries, never_read):
    return [e for e in entries if e[1] == "blob" and not guard.never_read(e[3], never_read)]


class Outcome:
    def __init__(self, code, out, err, timed_out, started=True):
        self.code = code
        self.out = out
        self.err = err
        self.timed_out = timed_out
        self.started = started


def _stop_group(pid, number):
    try:
        os.killpg(pid, number)
    except OSError:
        pass


def tail(*streams):
    text = b"\n".join(part for part in streams if part).decode("utf-8", "replace")
    return "\n".join(text.strip().split("\n")[-15:])[-2000:]


def _remove(folder):
    for root, names, _ in os.walk(str(folder)):
        for name in names:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                os.chmod(path, 0o755)
    shutil.rmtree(str(folder))


def _read_back(handle):
    handle.seek(0)
    return handle.read(LIMIT)


class Box:
    def __init__(self, repo, cfg, words=(), logs=None):
        require()
        self.repo = repo
        self.cfg = cfg
        self.logs = logs
        self.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="sdlc-box-")))
        wanted = ["python3", "node", "npm"]
        for command in (cfg.get("setup"), cfg.get("test")):
            if command:
                wanted.append(command.split()[0])
        wanted += list(cfg.get("program") or [])[:1] + list(words)
        self.folders, self.files, self.path = tool_roots(wanted, repo.root)
        self.tools = self.base / "tools"
        shutil.copytree(str(RUNNERS), str(self.tools))
        self.prepared = None
        self.count = 0

    def close(self):
        shutil.rmtree(str(self.base), ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def fresh(self, name):
        self.count += 1
        folder = self.base / ("%s-%d" % (name, self.count))
        folder.mkdir()
        return folder

    def _write_files(self, commit, dest):
        entries = open_to_tests(self.repo.files(commit), self.cfg["never_read"])
        blobs = self.repo.blobs(sorted({e[2] for e in entries}))
        for mode, _, sha, path in entries:
            target = _clear_way(dest, path)
            if mode == "120000":
                os.symlink(blobs[sha].decode("utf-8", "surrogateescape"), str(target))
                continue
            with open(str(target), "xb") as out:
                out.write(blobs[sha])
            os.chmod(str(target), 0o755 if mode == "100755" else 0o644)

    def explain(self, reason, done):
        output = done.out + b"\n" + done.err
        if self.logs and output.strip():
            path = self.logs / ("%s.log" % uuid.uuid4().hex[:12])
            store.write_atomic(path, output)
            reason += " Full output: %s." % path
        last = tail(done.out, done.err)
        return reason + (" Last lines:\n" + last if last else "")

    def _work(self):
        work = self.base / "tree"
        if work.exists():
            _remove(work)
        return work

    def prepare(self, base_commit):
        if self.prepared:
            return self.prepared
        dest = self._work()
        dest.mkdir()
        self._write_files(base_commit, dest)
        if self.cfg.get("setup"):
            done = self.run(["/bin/sh", "-c", self.cfg["setup"]], dest, self.cfg["minutes"], writable_tree=True, network=True)
            guard.require_no_secret(done.out + b"\n" + done.err, "the output of the setup command")
            if done.timed_out or done.code != 0:
                reason = "The setup command failed on the base (exit %s), so nothing was checked." % done.code
                raise Unchecked(self.explain(reason, done))
        snapshot = self.base / "prepared"
        dest.rename(snapshot)
        self.prepared = (base_commit, snapshot)
        return self.prepared

    def tree(self, base_commit, commit, only=None):
        base_commit, prepared = self.prepare(base_commit)
        dest = self._work()
        shutil.copytree(str(prepared), str(dest), symlinks=True)
        if only is not None:
            for path in only:
                content = self.repo.blob(commit, path)
                _clear_way(dest, path).write_bytes(content)
        elif commit != base_commit:
            kept = {e[3] for e in self.repo.files(commit)}
            for entry in self.repo.files(base_commit):
                if entry[3] not in kept:
                    _clear_way(dest, entry[3])
            for entry in self.repo.files(commit):
                _clear_way(dest, entry[3])
            self._write_files(commit, dest)
        return dest

    def run(self, argv, tree, minutes, stdin=None, writable_tree=False, network=False, out=None):
        out = out or self.fresh("out")
        home = self.fresh("home")
        (home / "tmp").mkdir()
        writable = [str(out), str(home)] + ([str(tree)] if writable_tree else [])
        hidden = [str(self.repo.common), str(self.repo.root)]
        folders = self.folders + [str(tree), str(self.tools)]
        rules = profile(folders, self.files, writable, hidden, network)
        env = {
            "PATH": os.pathsep.join(self.path + list(SYSTEM_PATH)),
            "HOME": str(home),
            "TMPDIR": str(home / "tmp"),
            "LANG": "en_US.UTF-8",
            "CI": "1",
            "SDLC_OUT": str(out),
            "SDLC_RUNNERS": str(self.tools),
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
            try:
                process = subprocess.Popen(
                    [SANDBOX, "-p", rules, *argv],
                    cwd=str(tree),
                    env=env,
                    stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                    stdout=out_file,
                    stderr=err_file,
                    close_fds=True,
                    start_new_session=True,
                )
            except OSError:
                return Outcome(None, b"", b"", False, started=False)
            timed_out = False
            try:
                if stdin is not None:
                    process.communicate(stdin, timeout=minutes * 60)
                else:
                    process.wait(timeout=minutes * 60)
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_group(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            _stop_group(process.pid, signal.SIGKILL)
            process.wait()
            code = process.returncode
            started = not (code == 71 and b"sandbox-exec:" in _read_back(err_file))
            return Outcome(code, _read_back(out_file), _read_back(err_file), timed_out, started)


def _clear_way(dest, path):
    parts = path.split("/")
    if path.startswith("/") or any(part in ("", ".", "..") or part.lower() == ".git" for part in parts):
        raise Unchecked("A path in the repo cannot be written safely: %r" % path)
    at = Path(dest)
    for part in parts[:-1]:
        at = at / part
        if at.is_symlink() or at.is_file():
            at.unlink()
        if not at.exists():
            at.mkdir()
    target = at / parts[-1]
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(str(target))
    return target
