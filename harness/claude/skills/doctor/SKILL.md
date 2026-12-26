---
name: doctor
description: Check that this machine and repository are ready for the sdlc plugin.
argument-hint: "[--live]"
---

Run `sdlc-gate doctor $ARGUMENTS` and read out `say`, keeping each line. `--live` makes one tiny Codex call.

If the Claude Code rules are missing, show each `permissions` line and the sentence under them word for word, and ask whether to add them to `.claude/settings.json`. Only after a yes, run `sdlc-gate doctor --rules` and read out what it wrote. The person commits the file.

If the adapter choice is not saved, ask whether to save it. Only after the person agrees, run `sdlc-gate doctor --accept`. Change nothing else.
