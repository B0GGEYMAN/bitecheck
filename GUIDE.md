# How to run BiteCheck, step by step

Run these on macOS or Linux. On Windows, do everything inside WSL2 (the sandbox needs Linux file calls).
We ran it on Linux only; macOS and WSL2 are not tried.

## 1. Check what you have

```bash
python3 --version
```
```bash
docker info
```
```bash
git --version
```

You need Python 3.12 or newer, git, and Docker with its daemon running (`docker info` must not report an
error). Get Docker at https://docs.docker.com/get-docker/. On Ubuntu or Debian you may also need
`sudo apt install python3-venv`.

## 2. Install

```bash
git clone https://github.com/B0GGEYMAN/bitecheck.git && cd bitecheck
```
```bash
python3 -m venv .venv && source .venv/bin/activate
```
```bash
pip install -e ".[dev]"
```

Run `source .venv/bin/activate` again in every new terminal.

## 3. Check the install (uses no Claude usage)

```bash
pytest -m "not docker and not network"
```

Expect `402 passed, 47 deselected` in under a minute.

## 4. Log in to Claude Code

Install it if you do not have it (details: https://code.claude.com/docs/en/setup):

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

Then start it, type `/login`, pick your claude.ai subscription, and quit:

```bash
claude
```

If you already have it, run `claude update`.

**Money.** A scan uses your plan's daily and weekly limits, the same ones your other Claude use draws on.
To be sure nothing can be billed:

- keep extra usage turned off in your claude.ai settings;
- do not set `BITECHECK_BACKEND=api` (that uses an API key and bills every token).

BiteCheck also pauses on its own when a limit is 90% used, or if Claude Code reports that billed extra
usage would be used. To stop earlier: `export BITECHECK_USAGE_LIMIT=0.8`.

## 5. Run the example

```bash
bitecheck scan examples/bands
```

The first run builds Docker images, so it takes a few minutes and needs internet. Expect a line with
`1 proven` and, below it, the failing test. Our last run used about 95,000 tokens.

## 6. Scan your own project

```bash
bitecheck scan path/to/project
```

BiteCheck reads your pandas version from a `pandas==X` line in `requirements*.txt` or `pyproject.toml`.
If there is none, say which you use:

```bash
bitecheck scan path/to/project --pandas 3.0.1
```

| Option | What it does |
|---|---|
| `--passes 3` | searches three times; finds more and costs about three times the search tokens (1 to 5) |
| `--budget 300000` | most tokens to spend (default 600,000 for each pass) |
| `--date 2026-01-31` | installs nothing uploaded after that day |

To keep the report in a file (the list of files the model looked at still prints on screen):

```bash
bitecheck scan path/to/project > report.txt
```

Do not scan a project you believe is hostile on a machine you care about. Your code is sent to the model,
as with any Claude request.

## 7. Read the report

| Status | Meaning | Treat as a bug? |
|---|---|---|
| `proven` | the test runs your code, fails on your pandas and passes on the fixed one | yes, after reading the test |
| `reproduced` | it fails on your pandas; it could not be run on the fixed one | yes, after reading the test |
| `likely` | a suspicion the run did not confirm | no |
| `unknown` | the test did not run, or gave no usable result | no |

A proven test can still be built on unrealistic input, so read it before you change your code.
**An empty report does not mean your code is safe.** BiteCheck can miss bugs.

The command ends with exit code 0 when the scan finished (even if it found bugs) and 2 when it stopped
early or could not start.

## 8. Run all the tests (Docker and internet, no Claude usage)

```bash
pytest --ignore=tests/test_cases.py
```
```bash
pytest tests/test_cases.py
```

The first covers the sandbox, image builds and a whole scan with stand-in models. The second rebuilds the
six real bugs. Together they are 449 tests and took about 13 minutes here.

## 9. Measure it on the six real bugs (optional)

Each file `cases/NN.json` is one real project that worked around a pandas bug. Read it and its test
`cases/NN_test.py`; if you agree it is a real case, change `"checked": false` to `"checked": true`.
Only checked cases are scored.

```bash
python -m bitecheck.evaluate --method own_tests --model-date 2026-01-01
```
```bash
python -m bitecheck.evaluate --method mentions --model-date 2026-01-01
```

Those two use no Claude usage. These two do:

```bash
python -m bitecheck.evaluate --method one_call --model-date 2026-01-01
```
```bash
python -m bitecheck.evaluate --method first_version --model-date 2026-01-01
```

About 30% of projects are held out until the method is settled: these commands skip them, and adding
`--sealed` scores only them. If you see `no ... case is checked`, check a case in that group.

`--model-date` only splits the table into cases older and newer than the model, which may remember the
older ones. Use the release day of the model you run. One-search scans of all six cases took about
1.1 million tokens in our last run. Results so far are in `experiments/scores.md`.

## 10. Find more cases (optional)

```bash
python -m bitecheck.cases --limit 30
```

This asks GitHub for commits that look like workarounds. It uses no model. It has been tested with
stand-in answers only, never against the real GitHub. Setting `GITHUB_TOKEN` in your own shell raises
GitHub's request limit; never paste a token into a chat.

## 11. Settings

| Variable | Default |
|---|---|
| `BITECHECK_USAGE_LIMIT` | `0.9` (a share from 0 to 1) |
| `BITECHECK_EFFORT` | `high` for the search, `medium` for the test writer |
| `BITECHECK_FINDER_MODEL` | `claude-sonnet-5-6` |
| `BITECHECK_WRITER_MODEL` | `claude-opus-5-6` (needs 30-day data retention on the account) |
| `BITECHECK_CA_BUNDLE` | none; a certificate file for Docker builds behind a proxy |
| `BITECHECK_BACKEND` | `claude-code` (`api` bills an API key) |

## 12. If something goes wrong

| You see | Do this |
|---|---|
| ``no `claude` command`` | install Claude Code (step 4) |
| `claude code failed` | run `claude`, type `/login`; then `claude update` |
| `paused: your ... limit is ...% used; it resets ...` | wait for the reset shown |
| `paused: this would use extra usage, which is billed` | wait for your limit to reset; nothing to change |
| `no pandas==X pin` | add `--pandas X` |
| `could not build` | check `docker info` and your internet; no tokens were spent |
| build fails on an Apple Silicon Mac | `export DOCKER_DEFAULT_PLATFORM=linux/amd64` (not tried by us) |
| certificate errors during a build | set `BITECHECK_CA_BUNDLE` to your proxy's certificate file |
| `token limit reached` | raise `--budget`, or scan a smaller folder |

To fetch newer pandas release notes, delete `~/.cache/bitecheck`.
