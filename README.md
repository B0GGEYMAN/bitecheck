# BiteCheck

BiteCheck finds the known pandas bugs that your own code hits, and proves each with a failing test.

It reads the release notes of every pandas release after yours, has a model pick the entries your code
runs into, has a second model write a test for each, and runs that test in a locked-down Docker
container on your pandas and on the fixed one. Code, not the model, decides what the result means.

New here? [GUIDE.md](GUIDE.md) walks through setup, running and testing step by step.

## Requirements

- Python 3.12 or newer
- Docker, with its daemon running
- git
- One of:
  - Claude Code, logged in (the default; no API key)
  - an Anthropic API credential, with `BITECHECK_BACKEND=api`:
    `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`

## Run it

On macOS or Linux (on Windows use WSL2: the sandbox needs Linux file calls). Start Docker first.

```bash
git clone https://github.com/B0GGEYMAN/bitecheck.git && cd bitecheck
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

```bash
claude
```

Type `/login` in Claude Code once, with your claude.ai subscription, then leave it. BiteCheck needs a
recent version (`claude update`).

```bash
bitecheck scan examples/bands
```

The example has a real bug (pandas GH 64825). You should see `1 proven`; our run on 2026-12-27 used
about 95,000 tokens. Then scan your own project:

```bash
bitecheck scan path/to/project
```

Your pandas version is read from a `pandas==X` pin in `requirements*.txt` or `pyproject.toml`; pass
`--pandas X` if there is none. `--budget N` caps the tokens (default 600,000 for each pass). `--date YYYY-MM-DD`
installs nothing uploaded after that day. The exit code is 2 when a scan stopped early.

On an Apple Silicon Mac, old pandas versions may have no package for your chip. If a build fails that
way, `export DOCKER_DEFAULT_PLATFORM=linux/amd64` and run again (not tried by us).

**One search can miss a bug that another finds.** In our runs at the current settings one case was named by
7 of 8 searches and another by 5 of 8. `bitecheck scan --passes 3 path/to/project` searches three times and tests whatever any
search names; it costs about three times the search tokens. Searches alternate between two
wordings that miss different bugs, so `--passes 2` or more is worth it on a project you care about. A name still has to pass the proof step
before it is a warning.

## Test it

None of these uses any model tokens: the tests stand in for the models.

| Command | Needs | Checks |
|---|---|---|
| `pytest -m "not docker and not network"` | nothing | the rules, the readers, the command line |
| `pytest --ignore=tests/test_cases.py` | Docker, internet | also the sandbox, the image builds and a whole scan |
| `pytest tests/test_cases.py` | Docker, internet | the six real bugs; several minutes |

## What it costs

`scan` uses your Claude plan limit. It **pauses** when a limit is 90% used
(`BITECHECK_USAGE_LIMIT=0.8` to stop sooner) and at once if Claude Code reports that extra, billed usage
would be used. To be sure nothing can ever be billed, keep extra usage turned off in your claude.ai
settings, and do not set `BITECHECK_BACKEND=api`: that uses an API key and bills every token.

## More history cases

`python -m bitecheck.cases --limit 30` lists commits that could become cases (GitHub only, no model).
Each needs a `cases/NN.json`, a proof test, a passing `check`, and a person to read it.

## Reading the report

| Status | Meaning | Warning? |
|---|---|---|
| `proven` | The test runs your code, fails on your pandas and passes on the fixed one | yes |
| `reproduced` | It fails on your pandas; it could not be run on the fixed one | yes |
| `likely` | A suspicion the run did not confirm | no |
| `unknown` | The test did not run, or gave no usable result | no |

An entry that is not named is **not** cleared. BiteCheck can miss bugs.

## What it does not do

- Libraries other than pandas.
- Build your project: C extensions and other build steps are not run.
- Read lock files. Only plain requirements from `requirements*.txt` and `pyproject.toml` are installed.
- Copy links, or files over 50 MB, into the test run (2 MB for the finder).
- Refresh the release notes: delete `~/.cache/bitecheck` to fetch newer ones.

## History cases

`cases/` holds six real projects that worked around a pandas bug, each with a test that proves it.
`pytest tests/test_cases.py` rebuilds and checks them (Docker and internet; several minutes). No model
is used. `"checked": false` means that no person has read the case yet.

## Scores

`python -m bitecheck.evaluate --method NAME --model-date YYYY-MM-DD` scores one method on the checked
cases, with the cases older and newer than the model apart (it may remember the older ones).

| Method | What it does | Uses a model |
|---|---|---|
| `own_tests` | upgrade pandas and run the project's own tests | no |
| `mentions` | warn about every release-note entry naming something you call | no |
| `one_call` | one call, told the right entry and file | yes |
| `first_version` | a whole scan | yes |

Set `"checked": true` in a case's file after reading it; other cases are skipped. About 30% of projects
are held out: `--sealed` scores those instead. **The last two methods spend your plan limit.**

Unofficial first results (cases not yet read by a person): BiteCheck found 5 of 6 with one search per scan at the current
settings (one run) and all 5 finished cases with three (the sixth stopped at a usage limit), running the projects' own tests found 2 of 6. They are easier than real use: see `experiments/scores.md`.

## Settings

| Variable | Default |
|---|---|
| `BITECHECK_BACKEND` | `claude-code` (or `api`) |
| `BITECHECK_FINDER_MODEL` | `claude-sonnet-5-6` |
| `BITECHECK_WRITER_MODEL` | `claude-opus-5-6` (needs 30-day data retention on the account) |
| `BITECHECK_EFFORT` | `high` for the search, `medium` for the test writer (`low`, `medium`, `high`, `xhigh`, `max`) |
| `BITECHECK_USAGE_LIMIT` | `0.9` of any plan limit |
| `BITECHECK_CA_BUNDLE` | none; a certificate file for Docker builds behind a proxy |

With the `api` backend the test writer asks for a server-side fallback model if a request is refused.

## Safety

Tests run with no network, no secrets, a non-root user, and limits on time, memory and disk. The finder
reads a copy of the project without `.env` files, keys and the like, and every file it opens is printed.
Your code and these entries are sent to the model, as with any Claude request. Docker is not a perfect
wall: do not scan a project you believe is hostile on a machine you care about.
