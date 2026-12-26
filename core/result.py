class Stop(Exception):
    code = 1

    def __init__(self, reason, do=None, say=None):
        super().__init__(reason)
        self.reason = reason
        self.do = do
        self.say = say


class Refused(Stop):
    code = 1


class Unchecked(Stop):
    code = 2


STEP_NAMES = [
    "proposal",
    "expected results",
    "red test",
    "code",
    "checks",
    "review",
    "verify",
    "finish",
]

DONE_BY_PHASE = {
    "intake": 0,
    "answers": 0,
    "proposal": 0,
    "expected": 1,
    "red": 2,
    "build": 3,
    "gates": 4,
    "review": 5,
    "verify": 6,
    "finish": 7,
    "finished": 8,
}


def progress(state):
    total = len(STEP_NAMES)
    if not state:
        return "0 of %d steps done, next: %s" % (total, STEP_NAMES[0])
    phase = state.get("phase")
    if phase == "stopped":
        return "%d of %d steps done, stopped for a person" % (state.get("done", 0), total)
    done = DONE_BY_PHASE.get(phase, 0)
    if done >= total:
        return "%d of %d steps done" % (total, total)
    return "%d of %d steps done, next: %s" % (done, total, STEP_NAMES[done])


def with_way_out(state, say):
    if state and state.get("phase") == "stopped" and AFTER_STOP not in say:
        return say + "\n" + AFTER_STOP
    return say


def reply(state, step, say, do, ok=True, reason=None):
    say = with_way_out(state, say)
    body = {"ok": ok, "step": step, "progress": progress(state), "say": say, "do": do}
    if reason:
        body["reason"] = reason
    return body


LIMIT_APPS = "This preview does not check apps: verify runs command-line programs only."
LIMIT_FEATURES = "Features stop after the proposal."
LIMITS = LIMIT_APPS + "\n" + LIMIT_FEATURES
AFTER_STOP = (
    "A person can take over the branch or start a new ticket. Only sdlc-gate back intake goes on from here, "
    "and the tier, the used review rounds and the failed verify runs stay."
)
