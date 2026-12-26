---
name: sdlc
description: Take one small bug, given as a sentence or an issue number, to a tested and reviewed local branch.
argument-hint: "[sentence or issue number]"
---

The person asked for: $ARGUMENTS

Start with the request on stdin, so that quotes and apostrophes stay as typed:

```sh
sdlc-gate start - <<'SDLC_REQUEST'
<their request, unchanged>
SDLC_REQUEST
```

Every command prints JSON with `ok`, `progress`, `say` and `do`. The script decides every step. You only carry out `do`.

1. Tell the person `say` and `progress`. Speak their language.
2. Do what `do` says, then read the next result the same way.
3. A proposal is different: put its whole `say` in your reply word for word. A translation may follow it, never replace it. Then end your turn. Only the person types `/ok`.
4. Ask questions with the question picker, the recommended choice first. Every answer comes back in the proposal.
5. Run `sdlc-gate expected`, `sdlc-gate gates` and `sdlc-gate review` in the background and wait for them to finish.
6. Exit code 1 means refused and 2 means it could not be checked. Say why and follow `do`. Never edit the state folder, never skip a step, never call a refused step a pass.

Never push, open a pull request or merge. This preview does not check apps: verify runs command-line programs only. Features stop after the proposal.

To go back: `sdlc-gate back intake` or `sdlc-gate back build`. To raise the tier: `sdlc-gate raise --tier 2`. A tier is never lowered.
