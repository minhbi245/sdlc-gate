# sdlc-gate

A Claude Code plugin for macOS that takes one small bug, given as a sentence or a GitHub issue number, to a reviewed local branch and the text for its pull request. A script decides every step from evidence: you accept a proposal with `/ok`, a new test must fail before the fix, and Codex reviews the diff before your program is run. It never pushes, opens a pull request or merges.

Two limits:

- It does not check apps yet. Only command-line programs can be verified.
- Features stop after the proposal.

**These layers prevent accidents and are not a lock.** Files in `never_read`, dotenv files and key files are kept out of what the plugin sends to Codex, and closed to your tests and your program. Claude's own reading is held back by Read rules in `.claude/settings.json`, which the setup adds after your yes. A search over the whole repo or a script can still read such a file, so keep real secrets outside the repo folder. For push, the lock is GitHub branch protection.

## Install

```sh
claude plugin marketplace add https://github.com/minhbi245/sdlc-gate.git#v0.1.0-preview.1
claude plugin install sdlc@sdlc-gate
```

The [guide](docs/guide.md) says what you need, how to set up a repo and how to try it on a sample.

## Credits

The split between a neutral core and a thin layer per tool, the traceability check and the rule on unattended sessions are inspired by [AI-DLC Workflows](https://github.com/awslabs/aidlc-workflows) (MIT-0). No code is copied from it.

## License

[MIT](LICENSE)
