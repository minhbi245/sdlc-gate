# Guide: sdlc plugin, v0.1.0-preview.2

You type one sentence about a small bug. The plugin writes a proposal, waits for your `/ok`, writes a failing test and the fix, has a second model review it, runs your program, and stops with a reviewed branch on your machine. You push and merge.

## Does it fit your repo?

| Your repo | What you get |
|---|---|
| A command-line program | The whole path, ending in a reviewed local branch |
| A web, mobile or desktop app | Tests, checks and review run. The last step, verify, is **BLOCKED**, and the PR text is a **draft** that lists what you must try by hand |
| Anything else than a small, clear bug | A proposal or a short reason, then it stops |

Two limits in short: **it does not check apps yet**, and **features stop after the proposal**. It runs on macOS only.

**These layers prevent accidents and are not a lock.** Files in `never_read`, dotenv files and key files are kept out of what the plugin sends to Codex, and closed to your tests and your program. Claude's own reading is held back by Read rules in `.claude/settings.json`, which the setup adds after your yes. A search over the whole repo or a script can still read such a file, so keep real secrets outside the repo folder. For push, the lock is GitHub branch protection. Section 8 has the details.

## 1. What you need

| Need | Check | Good result |
|---|---|---|
| macOS | `sw_vers -productName` | `macOS` |
| Claude Code 2.1.295 or later, signed in | `claude --version` | `2.1.295` or a higher number |
| git, with your name and email set. Your repo needs a remote named `origin` that you can reach | `git --version` | A version number |
| Python 3.9 or later | `python3 --version` | `Python 3.9` or higher |
| Codex, signed in with your own account | `codex login status` | `Logged in ...` |
| GitHub CLI, signed in. Needed for issue numbers and for the push command at the end, not for the sample in step 5 | `gh auth status` | `Logged in to github.com` |
| The AgentKit skills `ak-test` and `ak-fix`. They come with AgentKit, a separate product that this plugin does not install (https://docs.agentkit.best). Without them the plugin does not start a ticket | `ls ~/.claude/skills` | Both names are in the list. If they are installed elsewhere, the line `AgentKit skills` of `/sdlc:doctor` tells |
| Node 22 or later, only for the sample in step 5 | `node --version` | `v22` or higher |

## 2. Install

Do this in a terminal. Local sessions of the Desktop app use the same installation.

```sh
claude plugin marketplace add https://github.com/minhbi245/sdlc-gate.git#v0.1.0-preview.2
claude plugin install sdlc@sdlc-gate
claude plugin list
```

The list shows `sdlc@sdlc-gate` with version `0.1.0-preview.2`. The part after `#` pins this version, so nothing changes until you decide.

**Terminal, recommended for this preview:** go to the root folder of your repo and run `claude`. Always start in the root: in a subfolder, Claude Code does not read the rules in the `.claude/settings.json` of the repo. To try the sample first, do step 5 up to the command `claude`.

**Desktop app:** open the Code tab and start a new local session on the root folder of your repo. `/ok` may be refused there, because the app must tell the plugin that a person is present, and this has not been confirmed yet. The refusal shows how to go on in a terminal.

## 3. Check the setup

If you want to try the sample, make it first with the commands in step 5, then come back here. In a Claude Code session, inside the sample or your own repo, type:

```
/sdlc:doctor
```

Each line says `ok`, `missing` or `unknown`, with a fix. These must be `ok` before you start: Claude Code, git, Python, Codex, AgentKit skills, sandbox-exec, Codex isolation, Claude Code rules, `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`, `CLAUDE_CODE_SESSION_ATTENDED`.

These may stay open:
- `gh` and `branch protection`: you can still work from a sentence, and you get no push command at the end.
- `config on the base`: until you have done step 4. Until then the line `Claude Code rules` says `unknown`, because the rules come from your config. Run the doctor again after step 4.
- `never_read`, `risky_paths` and `frozen_paths`: one line for each entry in your config, with the number of files it covers. `covers no file now` is fine if such files may come later. If you expected files there, check how the entry is written, see step 4.
- `other commands called sdlc or ok`: rename them, or type `/sdlc:sdlc` and `/sdlc:ok`.

**The line `Claude Code rules`** lists rules that are missing in `.claude/settings.json`: one Read rule for each protected path, and two rules that make Claude Code ask you before `git push` and `gh pr create`. Claude shows them and adds them after your yes. The values of your other settings stay as they are.

If you remove the line for `secrets/**` from `never_read`, or keep real secrets in a `secrets` folder below another folder, those files are open to Claude and to Codex.

Claude then asks whether to save the choice of AgentKit and Codex. Say yes.

After both answers, **commit and push** `.claude/settings.json` to the default branch (`git add -f .claude/settings.json` if git ignores that folder), then start Claude Code again. A ticket starts from the pushed default branch, so without the push the rules are missing while it runs, and your team does not get them. A ticket does not start while git shows the file as changed or new. If git ignores the `.claude` folder, nothing warns you: check with `git ls-tree HEAD -- .claude/settings.json` that the file is committed. No output means that it is not.

## 4. Set up a repo

To try the sample first, skip to step 5; it brings its own config.

Add `.sdlc/config.json` to your repo and **push it to the default branch**. The plugin reads it from there, never from your working files, so a ticket cannot change its own rules.

```json
{
  "schema": 1,
  "commands": {
    "test": "node --test --test-reporter=junit --test-reporter-destination=\"$SDLC_OUT/junit.xml\" 'test/**/*.test.js'",
    "junit": "junit.xml",
    "minutes": 5
  },
  "test_paths": ["test/**"],
  "frozen_paths": [],
  "verify": {
    "program": ["node", "report.js"],
    "usage": "node report.js --name TEXT prints one line: Name: TEXT",
    "examples": ["node report.js --name Red prints Name: Red"],
    "minutes": 2,
    "skip_paths": ["docs/**", "*.md"]
  },
  "risky_paths": ["src/auth/**", "db/migrations/**"],
  "never_read": [".env*", "secrets/**"],
  "allowed_tools": ["claude", "codex"],
  "codex": {"model": "gpt-6.3-astra", "effort": "high", "minutes": 20}
}
```

| Field | Meaning |
|---|---|
| `commands.setup` | Optional. Installs packages, for example `npm ci --ignore-scripts`. It is the only command with network access, and it runs on the default branch, before any new code |
| `commands.test` | Runs the whole suite and writes a JUnit report into the folder `$SDLC_OUT` |
| `commands.junit` | Name of that report inside `$SDLC_OUT` |
| `test_paths` | Where new test files may go. Existing files under these paths cannot be changed. Tests elsewhere are not protected: add their folders here or to `frozen_paths` |
| `frozen_paths` | More files a ticket may not touch. The common package files, lock files and test configs are always frozen; the names are in the list `FROZEN` in [core/guard.py](https://github.com/minhbi245/sdlc-gate/blob/v0.1.0-preview.2/core/guard.py) |
| `verify.program` | How to run your program. Leave it out for an app: verify is then BLOCKED and you get a draft |
| `verify.usage`, `verify.examples` | Tell Codex the options and the exact output, so it can write the expected lines |
| `verify.skip_paths` | If a ticket changes only these files, a verify without a failure or an open point says SKIPPED in place of PASS |
| `risky_paths` | A change here stops the ticket for a person |
| `never_read` | The content of these files is never sent to Codex. The fields `verify.usage` and `verify.examples` of this config are always sent. The files are also closed to the tests and the program while they run. Dotenv and key files are always on this list. See section 8 for their names and for what Claude itself reads |
| `allowed_tools` | The tools that may work on this repo. This preview needs both `claude` and `codex`. If one is missing, a ticket does not start |
| `codex` | Model and effort for the review. Use a model your account has |

How to write a path in `never_read`, `risky_paths` and `frozen_paths`:

| You write | It covers |
|---|---|
| `private` | Every file or folder with this name, at any depth, with everything in it |
| `./private` | The same, only at the root of the repo |
| `private/` | Only folders with this name, at any depth, with everything in them |
| `db/migrations` | This path from the root of the repo, with everything in it |
| `private/**` | Everything in the folder `private` at the root of the repo, however deep. A `private` folder below another folder is not covered. `private/*` means the same |
| `config/*.json` | Names that end in `.json` directly in the folder `config` at the root, not in its subfolders |
| `*.pem` | Every name that ends in `.pem`, at any depth. `*` stands for any part of one name |

Upper and lower case count as the same. A line with a leading `/`, `..`, `~`, a backslash, `?`, `!`, brackets or braces is refused. So is `**` anywhere but at the end, and `*` as a whole folder in the middle. The message says what to write.

`test_paths` and `verify.skip_paths` are read in another way. There, write `test/**` for everything in a folder at the root and `*.md` for a file name at any depth. A folder name alone, such as `test`, covers nothing in it.

For Python there is [examples/config.python.json](https://github.com/minhbi245/sdlc-gate/blob/v0.1.0-preview.2/examples/config.python.json). It uses a small runner that comes with the plugin, so you need no extra package. As with `unittest` itself, tests in a subfolder run only if the folder has an `__init__.py`. The runner names the files it leaves out.

## 5. First run

This makes a small sample repo with one bug, and a second local folder that plays the part of GitHub. Nothing leaves your machine except what section 8 lists.

```sh
mkdir -p ~/sdlc-try && cd ~/sdlc-try
git clone --depth 1 --branch v0.1.0-preview.2 https://github.com/minhbi245/sdlc-gate.git plugin
cp -R plugin/examples/first-run sample
git init --bare -b main origin.git
cd sample
git init -b main
git add -A
git commit -m "chore: sample"
git remote add origin ../origin.git
git push -u origin main
node report.js --name "Ann Lee"
```

The program prints `Name: Ann`. The bug: the second word is lost. Now start Claude Code in the same folder. If you have not done step 3 here, run `/sdlc:doctor` first and finish that step, with the commit, the push and the restart:

```sh
claude
```

| You type | You see |
|---|---|
| `/sdlc report.js drops the part of a name after a space` | A proposal: Tier 1 bug, criteria, assumptions. Maybe a question first |
| `/ok` | `1 of 8 steps done`. Codex writes the expected results, and you see each one |
| Nothing | A new test fails on the old code. Then the fix, the checks, the review by Codex and the run of the program |
| Nothing | `8 of 8 steps done`, the name of the branch, and the path of the PR text |

Claude Code may ask for permission to run commands. Allow `sdlc-gate`, `git add` and `git commit`.

Look at the result:

```sh
git log --oneline main..HEAD
node report.js --name "Ann Lee"
```

You see two commits, the fix on top and the test below it, and the program prints `Name: Ann Lee`. The sample has no GitHub remote, so the last message says that branch protection could not be read and gives no push command. That is expected.

In a repo on GitHub with complete branch protection, the last message ends with two commands, `git push` and `gh pr create`. **Run both in a terminal, not through Claude.** The plugin refuses the second one inside Claude Code, because the PR text lies in the state folder that the plugin guards.

Expect a few minutes, most of it Claude writing the test and the fix. Codex is called twice. If a step has to be repeated, there are more commits and calls.

## 6. Commands

| You want to | Type |
|---|---|
| Start | `/sdlc <sentence>` or `/sdlc <issue number>` |
| Accept the proposal | `/ok`, with nothing after it |
| Change the proposal or ask | Write it as a normal message |
| See where it is | `/sdlc:status` |
| Go on after a break | Open Claude Code on the ticket branch and type `/sdlc` with the same sentence or number |
| Go back to the proposal | Write "go back to the proposal". Claude runs `sdlc-gate back intake` |
| Go back to the code | Write "go back to the code". Claude runs `sdlc-gate back build`. This works only after the failing test exists, and not on a stopped ticket or when the review rounds or verify runs are used up |
| Make it a higher tier | Write "make this Tier 2". This preview then stops. A tier never goes down |
| Check the setup | `/sdlc:doctor`, or `/sdlc:doctor --live` to include one tiny Codex call |

Going back never erases a failed run or a used review round.

## 7. When it stops

| Message | What to do |
|---|---|
| The working tree is not clean | Commit, move or ignore the files it names, then start again |
| There is no `.sdlc/config.json` on the base branch | Step 4. It must be pushed |
| This session is not marked as attended, so `/ok` is not accepted | Follow the terminal steps in the message |
| The whole proposal has not been shown | Ask Claude to show the proposal again, read it, type `/ok` |
| Codex is not signed in | `codex login`, then ask Claude to run the step again. If it says so again, Codex keeps your sign-in in the keychain: set `cli_auth_credentials_store = "file"` in `~/.codex/config.toml` and run `codex login` once more |
| Codex runs only inside the macOS sandbox | The sandbox does not work here, so Codex was not started. `/sdlc:doctor` shows it in the line `Codex isolation`. There is no way to go on without it |
| Codex could not start in its sandbox | This kind of Codex install is not supported by the preview, for example one behind a version manager. Use the standalone install |
| Codex is out of quota | Wait until the time it names, if it names one, then ask Claude to run the step again. No review round is used up, also when a Codex call is cut off. After six failed or cut off calls on one ticket, the next try stops it and a person takes over |
| The test must fail on a comparison | Claude writes a better test. If it repeats, describe the wrong output more exactly |
| verify FAIL | The ticket goes back to the code once. After two failures, or two review rounds, it stops for you. Read `verify/` in the state folder |
| verify BLOCKED | Something could not be checked. The PR text is a draft: it starts with the criteria that were not verified, and "Checks a person must do" says what to try by hand |
| It touches a risky, frozen or existing test file | A person takes over. This preview does not do it |
| A Codex launch is still running | Wait until it ends, or until the time the message names. Then ask Claude to go on |
| A person must check these test files | The ticket goes on, but these files were not run, because their folder or a folder above it has no `__init__.py`. Add that file, or run them by hand |
| The base moved | Ask Claude to go back to the proposal. It starts from the new base and needs a new `/ok` |
| Branch protection is missing or could not be read | You get no push command. Your branch and the PR text are still good. Ask an admin to turn on what the message names. Only classic branch protection is read, not rulesets |

**When a person takes over:** the ticket is stopped and your branch stays as it is, with its commits. You can finish it by hand, start a new ticket, or write "go back to the proposal". Nothing was pushed. If the ticket stopped because a commit touches a never-read file, take that commit out of the branch before you push: a later commit that deletes the file leaves the content in the history.

The state of a ticket is in `.git/sdlc/<ticket>/`: the PR text, the verify output and a log of each step.

## 8. What it reads and what it sends

- **Claude** (Anthropic): your request, and the code Claude Code reads to do the work, as in any Claude Code session.
- **Codex** (OpenAI, your own account): your sentence or the issue text, the criteria, how to run the program with its examples, the names of the tests, the reason if a test was put off, the findings of an earlier review round, the diff, and `REVIEW.md` from the default branch if there is one and `never_read` does not cover it. Your own Codex settings, plugins and global instructions are not used and not sent.
- **GitHub**, read only and only with a GitHub remote: the issue, the open pull requests and the branch protection. `/sdlc:doctor` also asks `gh` whether you are signed in. With any remote, git reads the default branch and the branch names from `origin`.
- Nothing else, apart from what your `commands.setup` downloads. The plugin has no server and sends no usage data. It never pushes, opens a pull request or merges.

When Codex works on a ticket, it runs in its own macOS sandbox. It cannot read or change your repo, your home folder or temporary folders, with these exceptions: it can read the folder it is installed in, and if that Codex is a script, such as the one from npm, also the folder of the program that runs it, such as Node; it can read and write its sign-in files (names that start with `auth` or `.auth-` in your Codex folder), and it has a temporary folder of its own. If Codex is installed in a shared folder such as `~/.local/bin`, it can read all of `~/.local`. If the sandbox does not work, for example on another system, nothing is sent to Codex. Only `/sdlc:doctor` starts Codex outside the sandbox, to ask `codex login status`. This was tested on macOS with Codex 0.177.4.

**Names that are always protected**, at any depth: `.env*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.keystore`, `*.jks`, `*.kdbx`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `.npmrc`, `.pypirc`, `.netrc`, `credentials.json`, and everything in folders named `.aws` or `.ssh`. The example config adds `secrets/**`. Your `never_read` adds to this list.

What holds Claude's own reading back: the Read rules refuse Claude's file tools and commands such as `cat .env` or `grep KEY .env`. They do not stop:

- a search over the whole repo, such as `rg KEY`,
- a script that opens the file itself, such as one in Python,
- a command inside another shell, such as `sh -c -- 'cat .env'`,
- `git show` of a protected file that is committed,
- anything at all when Claude Code was started in a subfolder of the repo.

Claude Code asks you before `git push` and `gh pr create`, with or without anything after them. In a session started in a subfolder it does not ask, because these two rules are in the same file. It also does not ask for other forms, such as `git -C . push`, and not before `gh pr merge` or a `gh api` call that writes. Turn on branch protection: it is the real lock.

If you or Claude copy a protected file or a part of it into an issue, a criterion or another file, the plugin does not find it, and it can go to Codex.

These are scanned for strings that look like keys: your request or the issue, the proposal, the commits, everything sent to Codex, the output of your setup, tests and program, and the PR text. Not scanned are the notes the plugin keeps for itself, such as session names, file paths and the command it ran, and what Claude Code itself reads. The scan works on patterns, so it can miss one: do not put secrets in issues or code.

Your tests and your program run in a macOS sandbox: no network, no writes outside a temporary folder, and no reading of your home folder apart from the folders of the tools they run, such as a Node installed there. `commands.setup` runs in the same sandbox, but with network. The protected files of the repo are not there for any of the three. The commands Claude types itself while it works follow your normal Claude Code permissions.

## 9. Update and remove

```sh
claude plugin marketplace remove sdlc-gate
claude plugin marketplace add https://github.com/minhbi245/sdlc-gate.git#<new tag>
claude plugin install sdlc@sdlc-gate
```

Replace all of `<new tag>`, with the brackets, by the name of the tag.

To remove it:

```sh
claude plugin uninstall sdlc@sdlc-gate
claude plugin marketplace remove sdlc-gate
```

What stays: `.git/sdlc/` in each repo and `~/.config/sdlc-gate/adapters.json`. Delete them if you do not need the records. `.sdlc/config.json` and the rules in `.claude/settings.json` stay in your repo too. The rules go on working without the plugin; take out the lines you do not want. Folders named `sdlc-inbox-*` also stay in the temporary folder (`$TMPDIR`). The sample is in `~/sdlc-try`.

## 10. What is missing

- Features, and work of Tier 2 to 4.
- Checking web, mobile and desktop apps.
- Push, pull request and CI. A person does these.
- macOS only. Claude Code only. Codex is the only reviewer, and AgentKit the only set of work skills.
- In a session that runs as a named agent (`--agent` or the `agent` setting), `built` can still refuse because a transcript of one of Claude Code's own background agents is missing. A ticket that already holds such a record, also one from an earlier preview, stays refused: start a new one with a new sentence, in a session without a named agent.
- A source file that your test command names, such as `node --check report.js`, is frozen: a bug in that file stops for a person.
- `pretest` and `posttest` scripts in `package.json` are not followed, so the files they name are not frozen.
- A Codex sign-in that is kept in the keychain, and Codex installed with npm or Homebrew, are not tested.
- The Read rules are tested in the terminal with Claude Code 2.1.358, with scripted answers in place of a signed-in Claude. Claude's Grep and Glob tools are not tested; on macOS Claude Code leaves them out by default.
- Files stored through git-crypt or Git LFS: a copy of one is not found.
- A protected folder that is a symlink to a place outside the repo is not checked.
- The Read rules are copied from `never_read`, with a `/` in front of a path that starts at the root of the repo. Special characters such as parentheses are not adapted.
- The doctor reads only `.claude/settings.json`, not `.claude/settings.local.json` or your own Claude Code settings.
- Adding the rules writes `.claude/settings.json` anew: the indentation changes, and only your user account can read the file on your machine. If a key is there twice, only the last one is kept. A number too large for JSON tools, such as `1e400`, makes the file invalid.
- If the `.claude` folder is read-only, or the settings file is nested extremely deep, the doctor says only "Internal error".
- "Codex could not start in its sandbox" can also have another cause, such as a network error. The original error is not shown.
- The plugin refuses Claude's edits and most shell commands on `.git/sdlc`, where the results of a ticket are kept. It does so only while a ticket is open in this checkout or its branch is checked out. This prevents accidents only: `rm -rf .git`, a wildcard or a script gets past it.
- It also refuses some commands that only read or mention that folder, such as `cp`, `sed -n`, `find`, `open`, or `cat` with `2>/dev/null`. Use a plain `cat`, `ls` or `grep`, or your own terminal.
- The `gh pr create` command that the plugin prints at the end is refused in the same way when Claude runs it. It works in a terminal.
- `/ok` means "the person at this session agreed". It is not proof that a human typed it.
- Someone with your GitHub sign-in can still merge by hand. Only branch protection can stop that.

The preview covers part of the planned checks. The score is in the release notes.
