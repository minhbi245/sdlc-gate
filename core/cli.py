import json
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.dont_write_bytecode = True

from core import store
from core.gitio import Repo
from core.result import Refused, Stop, progress, with_way_out

REQUEST_LIMIT = 100_000
USAGE = (
    "start <sentence|number|-> | intake --file F | answers --file F | raise --tier N | expected | red --file F | "
    "built --file F | gates | review | verify | finish | next | status | back <intake|build> | doctor [--live] [--accept] [--rules]"
)


def _option(rest, name):
    if len(rest) == 2 and rest[0] == name:
        return rest[1]
    raise Refused("This command needs %s <value>." % name)


def _none(rest):
    if rest:
        raise Refused("This command takes no arguments.")


def _request_from_stdin():
    raw = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
    if len(raw) > REQUEST_LIMIT:
        raise Refused("The request is too long.")
    return raw.decode("utf-8", "replace")


def dispatch(command, rest, cwd):
    if command == "doctor":
        from core import doctor

        if set(rest) - {"--live", "--accept", "--rules"}:
            raise Refused("doctor takes --live, --accept and --rules only.")
        return doctor.run(cwd, live="--live" in rest, accept="--accept" in rest, rules="--rules" in rest)
    repo = Repo(cwd)
    if command == "start":
        from core import intake

        return intake.start(repo, [_request_from_stdin()] if rest == ["-"] else rest)
    if command == "intake":
        from core import intake

        return intake.intake(repo, _option(rest, "--file"))
    if command == "answers":
        from core import intake

        return intake.answers(repo, _option(rest, "--file"))
    if command == "raise":
        from core import intake

        value = _option(rest, "--tier")
        return intake.raise_tier(repo, int(value) if value.isdigit() else 0)
    if command == "expected":
        from core import expected

        _none(rest)
        return expected.run(repo)
    if command == "red":
        from core import build

        return build.red(repo, _option(rest, "--file"))
    if command == "built":
        from core import build

        return build.built(repo, _option(rest, "--file"))
    if command == "gates":
        from core import build

        _none(rest)
        return build.gates(repo)
    if command == "review":
        from core import review

        _none(rest)
        return review.run(repo)
    if command == "verify":
        from core import verify

        _none(rest)
        return verify.run(repo)
    if command == "finish":
        from core import finish

        _none(rest)
        return finish.run(repo)
    from core import flow

    if command == "next":
        _none(rest)
        return flow.next_step(repo)
    if command == "status":
        _none(rest)
        return flow.status(repo)
    if command == "back":
        if len(rest) != 1:
            raise Refused("back takes one step: intake or build.")
        return flow.back(repo, rest[0])
    raise Refused("Unknown command. Use: " + USAGE)


def _failure(command, stop, cwd):
    state = None
    try:
        state = store.current(Repo(cwd)).state
    except Exception:
        state = None
    return {
        "ok": False,
        "step": command,
        "progress": progress(state),
        "say": with_way_out(state, stop.say or stop.reason),
        "do": stop.do or "Read out `say` and stop. Do not work around this.",
        "reason": stop.reason,
    }


def main(argv=None, cwd=None):
    argv = sys.argv[1:] if argv is None else argv
    cwd = cwd or os.getcwd()
    command = argv[0] if argv else ""
    try:
        body = dispatch(command, argv[1:], cwd)
        code = 0
    except Stop as stop:
        body, code = _failure(command, stop, cwd), stop.code
    except Exception as error:
        reason = "Internal error (%s), so nothing was checked." % type(error).__name__
        body = {
            "ok": False,
            "step": command,
            "progress": progress(None),
            "say": reason,
            "do": "Read out `say` and stop.",
            "reason": reason,
        }
        code = 2
        if os.environ.get("SDLC_GATE_DEBUG") == "1":
            import traceback

            traceback.print_exc()
    print(json.dumps(body, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
