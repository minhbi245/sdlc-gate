# sdlc-gate

A Claude Code plugin that takes a GitHub issue to a tested, reviewed pull request, then stops. A person approves and merges.

> Status: in design. There is no code to install yet.

## Idea

A script holds the state and decides the next step. The model can only ask to move on. When evidence is missing, the script refuses.

- Evidence is tied to one commit. A new commit makes it invalid.
- Every acceptance criterion in the issue points to a test, or to a written reason for leaving it out.
- What the issue does not say is written down as an assumption before anyone approves the plan.
- A person approves risky work. An unattended session does not count as a person.
- Branch protection and CI are the final check. Local hooks only help.

## Planned layout

| Folder | Content |
|---|---|
| `core/` | State, gates and evidence checks, with no tie to one coding tool |
| `harness/claude/` | The thin layer for Claude Code |
| `tests/` | Tests, including attempts to get around each gate |
| `docs/` | Setup, configuration and known limits |

## Not included

Merging, deploying, and running several issues at once.

## Credits

The split between a neutral core and a thin layer per tool, the traceability check and the rule on unattended sessions are inspired by [AI-DLC Workflows](https://github.com/awslabs/aidlc-workflows) (MIT-0). No code is copied from it.
