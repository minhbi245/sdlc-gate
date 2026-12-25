---
name: doctor
description: Check that this machine and repository are ready for the sdlc plugin.
argument-hint: "[--live]"
---

Run `sdlc-gate doctor $ARGUMENTS` and read out `say`, keeping each line. `--live` makes one tiny Codex call.

If the adapter choice is not saved, ask whether to save it. Only after the person agrees, run `sdlc-gate doctor --accept`. Change nothing else.
