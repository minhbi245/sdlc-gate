# Contributing

This repository is public. One command must pass before anything is pushed.

## Run the gate

```sh
SDLC_GATE_BANNED_NAMES=/path/to/banned-names.txt bash tools/gates.sh
```

The gate needs `git`, `bash`, Python 3.9 or later and a fetched `origin/main`.

It runs the tests, then scans every file git would publish and every commit in `origin/main..HEAD`. Every step runs even when an earlier one fails.

| Exit code | Last line | Meaning |
|---|---|---|
| 0 | `gates: pass <short sha>` | The commit may be pushed |
| 1 | `gates: fail` | A test or the scan failed, no test was found, `origin/main` is missing, or the tree has uncommitted changes |

The lines above the last one give the reason.

## Banned names

The list lives outside the repository. It has one name per line and ignores case. A line that starts with `re:` is a regular expression. Blank lines and lines that start with `#` are skipped.

## Run the scan alone

```sh
python3 -I tools/scan.py --tree
python3 -I tools/scan.py --commits origin/main..HEAD
python3 -I tools/scan.py --text body.txt
```

The modes can be combined. Use `--text` on a pull request body, an issue or a release note before you post it.

| Exit code | Meaning |
|---|---|
| 0 | Clean |
| 1 | At least one hit |
| 2 | The scan could not check: the variable is unset, a list is missing or empty, a regular expression is bad, git failed, a file cannot be read, the range is bad or no mode was given. It wins over 1 |

## Read a hit

A hit names a place and a rule. It never prints the matched text.

| Place | Meaning |
|---|---|
| `<path>:<line>` | A line in a file |
| `commit <sha> <path>:<line>` | A line in a file as that commit added it |
| `commit <sha> message:<line>` | A line in a commit message |
| `commit <sha> author` or `committer` | The name or address on a commit |
| `text:<line>` | A line in the `--text` file |
| `path #<n>` | The path itself has a hit, so it is not printed |

To find `path #<n>`, take line `n` of the sorted paths. For a file in the tree:

```sh
git ls-files --cached --others --exclude-standard | LC_ALL=C sort -u
```

For a path in a commit, sort the paths that commit added or changed.

| Rule | Hit |
|---|---|
| `banned-name` | A name from the list |
| `machine-path` | A home folder path with a real user name |
| `secret` | A private key, a token, a password in a connection string or a real-looking value assigned to a key, secret, token or password |
| `kit-name` | A third-party agent kit or one of its skills, named outside its adapter, the adapter test, `README.md` and `docs/` |
| `not-listed` | A file that is not in `tools/package-files.txt`, or a listed file that does not exist |
| `file-kind` | A symlink, a submodule, a binary file or a file that is not UTF-8 |
| `commit-author` | An address that is not a GitHub noreply address |
| `attribution` | An AI attribution line in a commit message or a text |

A new file must be added to `tools/package-files.txt`, one path per line, sorted.
