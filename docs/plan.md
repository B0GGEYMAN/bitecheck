> Update 2026-12-27: the models are Claude only. The open-model choices and the BITECHECK_BASE_URL, BITECHECK_API_KEY and BITECHECK_THINKING settings below are superseded.

# BiteCheck First Version Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bitecheck scan PATH --pandas X` reports which known pandas bugs a project's code hits, proven by a test where possible, with baseline scores and a measured false-alarm count (design weeks 2 to 5).

**Architecture:** A plain chain: release notes, then one Finder agent (at most 5 suspects), then one model call per suspect that writes a test, then code runs the test in locked-down containers on your pandas and on the fixed one and sets the status. Retrieval and the other agents get their own plan once these numbers exist.

**Tech Stack:** Python 3.12, `langchain>=1.7,<2` (its agent runs on LangGraph), `langchain-openai>=1.8,<2`, `packaging`, Docker, `uv==0.11.32` inside build images, `pytest`, `coverage.py`.

**Spec:** `/home/user/reports/BiteCheck design.md` (Task 1 copies it to `docs/design.md`)

**Order differs from the design's table in one way:** the code is built on the six week-one cases first, and the other cases are collected at the end, so hand-checking them never blocks building.

## What needs you

- A GitHub repository for BiteCheck. The build container is temporary; work is committed locally until you name one.
- A model endpoint and key, from Task 9's smoke run on. In the cloud environment its host must also be allowed.
- Reading each new case and every false-alarm warning (Task 11).
- To build in a new session: attach `BiteCheck handoff.zip` and have it unzipped into `/home/user/`, so the paths in this plan exist.

**Before building, read `bitecheck-killtest/RESULTS-weeks-2-14.md`.** The kill tests for the later weeks found two faults in Tasks 4 and 5 (fixed above), and a token cost that needs a limit from Task 8 on.

## Global Constraints

- Python projects only; pandas is the one library.
- Output never says "safe". Statuses are `proven`, `reproduced`, `likely`, `unknown`; `proven` and `reproduced` are warnings. `likely` is listed apart as not confirmed and is never counted. (`not reached` arrives with the Investigator.)
- `proven` means: runs through your code (`coverage.py`), **and** fails on your pandas, **and** passes on the fixed pandas with your code unchanged. Code decides, never a model.
- A test that defines stand-ins or patches anything is at most `likely`.
- At most 5 suspects per scan.
- Test runs have no network, no secrets, a non-root user, and time and memory limits.
- Installing happens in a throwaway build container, from prebuilt wheels where possible. Source-only packages are built offline.
- The agent gets no shell and no network, reads only a copy of the project and the change list, and every file it opens is logged.
- Every agent has a step limit and every scan a token limit.
- Nothing is posted upstream.
- No test needs a model key: tests use a fake chat model.
- Code lives in `/home/user/bitecheck/`; paths below are relative to it. Commit after each task. Push only to a repository the user named.

## Review Focus

1. A test that fails on your pandas only because that version lacks something it uses (a newer method or argument): `likely`, never `proven`. (Task 5)
2. A test that imports your module and then only calls pandas: `likely`, not "runs through your code". (Task 5)
3. The project's own pytest or coverage settings (`addopts`, `filterwarnings = error`, `.coveragerc` `omit`): they must neither blank the coverage nor create a failure. (Task 4)
4. A requirements file with pip options or URLs (`--index-url`, `git+https://`, `pkg @ http://`, `-e .`): none of it reaches a shell line or an address you did not choose. (Task 3)
5. A symlink or `..` path in the scanned project: the agent's tools never read outside the copy. (Task 8)

## Files

```
src/bitecheck/notes.py      release notes -> entries after your version
src/bitecheck/sandbox.py    one locked-down docker run
src/bitecheck/envs.py       recipe -> docker image
src/bitecheck/runner.py     pytest and coverage in the sandbox
src/bitecheck/verdict.py    the rules that set a status
src/bitecheck/cases.py      history cases: load, check, find more
src/bitecheck/llm.py        model client and token budget
src/bitecheck/writer.py     one call: suspect -> test
src/bitecheck/finder.py     one agent: project + entries -> suspects
src/bitecheck/scan.py       the chain and the report
src/bitecheck/cli.py        command line
src/bitecheck/evaluate.py   baselines and scores
cases/                      one JSON file and one proof test per case
experiments/                week1/, false_alarms/, scores.md
tests/
```

Pytest markers: `docker` (needs a daemon) and `network`. The fast suite is `pytest -m "not docker and not network"`. In the cloud container Docker is installed but stopped: start `dockerd` in the background, set `BITECHECK_CA_BUNDLE=/root/.ccr/ca-bundle.crt` (Task 3), and stop it afterwards.

---

### Task 1: Project and release-note index

**Files:**
- Create: `pyproject.toml`, `src/bitecheck/__init__.py`, `src/bitecheck/notes.py`, `docs/design.md`, `docs/plan.md`, `experiments/week1/`
- Test: `tests/test_notes.py`

**Interfaces:**
- Produces:
  - `Entry(issues: frozenset[int], version: str, text: str)` (frozen dataclass)
  - `releases(notes: Path, after: str, through: str | None = None) -> list[str]`
  - `index(notes: Path, after: str, through: str | None = None) -> list[Entry]`
  - `fetch(cache: Path) -> Path` (the folder holding `v*.rst`)

- [ ] **Step 1: Set up.** `git init`; `pyproject.toml` with project `bitecheck`, script `bitecheck = "bitecheck.cli:main"` and the two markers. Copy from `/home/user/bitecheck-killtest/` into `experiments/week1/`: the `.py` files, `cases.json`, `README.md`, `results/`, `step4/`, and from `step3/` only the `_test.py` files and `results.json`. The `*.input.md` files hold other people's source and stay out.

- [ ] **Step 2: Write the failing test**

```python
NOTE = """
Bug fixes
~~~~~~~~~
- Fixed bug in :meth:`DataFrame.sum` with ``skipna`` (:issue:`111`)
- Fixed two things (:issue:`222`, :issue:`333`)
  on two lines.

A plain paragraph about :func:`merge` (:issue:`444`).

- Not about any issue.
"""

@pytest.fixture
def notes(tmp_path):
    for v in ["3.0.0", "3.0.1", "3.0.2", "3.1.0", "3.1.1"]:
        (tmp_path / f"v{v}.rst").write_text(NOTE if v == "3.1.0" else "- x (:issue:`9`)\n")
    return tmp_path

def test_releases_after_installed(notes):
    assert releases(notes, "3.0.1") == ["3.0.2", "3.1.0", "3.1.1"]
    # `through`: up to the next x.y.0, and to `through` if that is later
    assert releases(notes, "3.0.1", through="3.0.2") == ["3.0.2", "3.1.0"]

def test_one_entry_per_bullet_or_paragraph(notes):
    got = [e for e in index(notes, "3.0.2", through="3.1.0") if e.version == "3.1.0"]
    assert [e.issues for e in got] == [{111}, {222, 333}, {444}]
    assert got[0].text == "Fixed bug in DataFrame.sum with `skipna` (GH 111)"
    assert got[1].text.endswith("on two lines.")

@pytest.mark.network
def test_fetch_gets_real_notes(tmp_path):
    assert any(26893 in e.issues for e in index(fetch(tmp_path), "3.0.1", through="3.0.1"))
```

- [ ] **Step 3: Run** `pytest tests/test_notes.py`. Expected: FAIL (import error).
- [ ] **Step 4: Implement** `notes.py`, porting `releases` and `entries` from `experiments/week1/step4.py` and `plain` from `step3.py`. `fetch` clones `pandas-dev/pandas` with `--depth 1 --filter=blob:none --sparse`, checks out `doc/source/whatsnew`, and reuses an existing clone.
- [ ] **Step 5: Run** `pytest tests/test_notes.py`. Expected: PASS. **Commit** `add release-note index`.

### Task 2: Sandbox

**Files:**
- Create: `src/bitecheck/sandbox.py`
- Test: `tests/test_sandbox.py`

**Interfaces:**
- Produces:
  - `Result(code: int, log: str)`; `log` is the last 64 KiB of stdout and stderr
  - `run(image: str, argv: list[str], *, src: Path, out: Path, seconds: int, memory: str = "2g", env: dict[str, str] | None = None) -> Result`
  - `read_output(out: Path, name: str, limit: int = 20_000_000) -> bytes | None`

- [ ] **Step 1: Write the failing test**

```python
pytestmark = pytest.mark.docker

def py(tmp_path, code, seconds=30, **kw):
    for name in ("src", "out"):
        (tmp_path / name).mkdir(exist_ok=True)
    return run("python:3.12-slim", ["python", "-c", code], src=tmp_path / "src",
               out=tmp_path / "out", seconds=seconds, **kw)

def test_locked_down(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SECRET", "s3cret")
    r = py(tmp_path, "import os, socket\nprint(os.getuid(), os.environ.get('FAKE_SECRET'))\n"
                     "try:\n    socket.create_connection(('pypi.org', 443), 3); print('NET')\n"
                     "except OSError:\n    print('nonet')\n"
                     "try:\n    open('/src/x', 'w'); print('WROTE')\n"
                     "except OSError:\n    print('readonly')\n")
    assert r.log.split() == ["65534", "None", "nonet", "readonly"]

def test_time_limit_leaves_no_container(tmp_path):
    assert py(tmp_path, "import time; time.sleep(60)", seconds=2).code == 124
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=bitecheck-"], capture_output=True, text=True)
    assert left.stdout == ""

def test_memory_limit(tmp_path):
    assert py(tmp_path, "x = b'x' * 10**9", memory="100m").code != 0

def test_output_symlink_is_ignored(tmp_path):
    py(tmp_path, "import os; os.symlink('/etc/passwd', '/out/junit.xml')")
    assert read_output(tmp_path / "out", "junit.xml") is None
```

- [ ] **Step 2: Run** `pytest tests/test_sandbox.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** with these flags: `--rm --init --name bitecheck-<random> --network none --user 65534:65534 --read-only --tmpfs /tmp:size=1g --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --memory M --memory-swap M --cpus 1 -v SRC:/src:ro -v OUT:/out`. Wrap `argv` in `timeout -k 10 SECONDS` inside the container, and `docker kill` the name if the client is still running 60 s later. `chmod 0o777` on `out` only, never on `src`. Send output to a file and read its tail, since a test can print gigabytes.
- [ ] **Step 4: Run** `pytest tests/test_sandbox.py`. Expected: PASS. **Commit** `add locked-down sandbox`.

### Task 3: Environment builder

**Files:**
- Create: `src/bitecheck/envs.py`
- Test: `tests/test_envs.py`

**Interfaces:**
- Consumes: `sandbox.run`, `sandbox.read_output`
- Produces:
  - `Recipe` (frozen dataclass): `python: str, pandas: str, requires: tuple[str, ...], date: str` (newest upload allowed), then with defaults `from_source: tuple[str, ...] = (), build_requires: tuple[str, ...] = (), prepare: tuple[tuple[str, ...], ...] = (), path: tuple[str, ...] = (".",), env: tuple[tuple[str, str], ...] = ()`
  - `Unbuildable(Exception)`
  - `python_for(requires_python: str | None, date: str) -> str`
  - `recipe_for(project: Path, date: str, pandas: str | None = None) -> Recipe`
  - `dockerfile(recipe: Recipe) -> tuple[str, str]` (Dockerfile text, requirements.txt text)
  - `image(recipe: Recipe) -> str` (builds once; tag `bitecheck:<hash of recipe>`)
  - `swap(freeze: list[str], pandas: str) -> list[str]`
  - `fixed_image(recipe: Recipe, buggy: str, pandas: str) -> str`

- [ ] **Step 1: Write the failing test**

```python
def project(tmp_path, reqs):
    (tmp_path / "requirements.txt").write_text(reqs)
    return tmp_path

def test_version_from_pin_or_flag(tmp_path):
    p = project(tmp_path, "pandas==2.1.1\n")
    assert recipe_for(p, "2024-01-01").pandas == "2.1.1"
    assert recipe_for(p, "2024-01-01", pandas="2.2.0").pandas == "2.2.0"
    assert python_for(None, "2021-03-01") == "3.9"
    assert python_for(">=3.7,<3.9", "2026-01-01") == "3.8"

def test_unknown_version_says_what_to_do(tmp_path):
    with pytest.raises(Unbuildable, match="--pandas"):
        recipe_for(project(tmp_path, "pandas>=2\n"), "2024-01-01")

def test_requirement_lines_cannot_smuggle_anything(tmp_path):    # Review Focus 4
    p = project(tmp_path, "pandas==2.1.1\n--index-url http://evil\n-e .\ngit+https://x/y\n"
                          "six @ http://evil/six.whl\nrich; echo owned\n")
    recipe = recipe_for(p, "2024-01-01")
    assert recipe.requires == ()
    text, reqs = dockerfile(replace(recipe, requires=("numpy<2",)))
    assert "numpy<2" in reqs and "numpy<2" not in text

def test_old_pandas_uses_pip():
    text, _ = dockerfile(Recipe("3.7", "0.23.4", ("numpy<1.17",), "2019-01-01"))
    assert "uv pip" not in text.split("FROM python:3.7-slim")[1]

def test_swap_changes_only_pandas():
    assert swap(["numpy==2.0.1", "pandas==3.0.1"], "3.1.0") == ["numpy==2.0.1", "pandas==3.1.0"]

@pytest.mark.docker
@pytest.mark.network
def test_fixed_image_is_newer_than_the_date(tmp_path):
    recipe = Recipe("3.12", "3.0.1", (), "2026-03-24")
    fixed = fixed_image(recipe, image(recipe), "3.1.0")
    r = run(fixed, ["python", "-c", "import pandas; print(pandas.__version__)"],
            src=tmp_path, out=tmp_path, seconds=60)
    assert r.log.strip() == "3.1.0"
```

- [ ] **Step 2: Run** `pytest tests/test_envs.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** The Dockerfile:

```dockerfile
FROM python:3.12-slim AS uv
RUN pip install --no-cache-dir uv==0.11.32
FROM python:{python}-slim
COPY --from=uv /usr/local/bin/uv /usr/local/bin/uv
COPY wheels/ /wheels/
COPY requirements.txt /reqs.txt
RUN uv pip install --system --only-binary :all: --find-links /wheels --exclude-newer {date}T23:59:59Z --exclude-newer-package pandas=2100-01-01 -r /reqs.txt
```

  - `requirements.txt` holds `pandas==X`, `pytest`, `coverage` and `requires`. Every line from a project goes through `packaging.requirements.Requirement`; drop, with a warning, anything that fails or has a URL. Nothing from a project is written into the Dockerfile. Check `python` against `^3\.\d{1,2}$` and `date` against `^\d{4}-\d\d-\d\d$`.
  - With `prepare` or `from_source`, use `python:{python}` (not `-slim`): it carries a compiler, so no `apt` step is needed.
  - pandas below 1.0: `RUN pip install --no-cache-dir --only-binary :all: --find-links /wheels -r /reqs.txt` instead, because `uv` rejects 0.23's metadata. pip applies no date cutoff, so such a recipe pins what matters.
  - Source-only packages (those in `from_source`, or that `uv` reports as needing wheels): download the sdist on the host and check PyPI's hash, build it with `pip wheel --no-deps --no-build-isolation` through `sandbox.run` (no network), and copy the one regular `.whl` into `wheels/`, exempt from the date cutoff. Port `build` and `from_source` from `experiments/week1/killtest.py`.
  - When `BITECHECK_CA_BUNDLE` is set (a proxied machine): copy it into both stages, set `PIP_CERT` and `SSL_CERT_FILE`, and add `--network host --build-arg HTTPS_PROXY`. Do not declare `ARG HTTPS_PROXY`; it is predefined, and declaring it writes the proxy address into image history. Never turn TLS checks off.
  - `fixed_image`: freeze the buggy image, `swap`, build. If that fails, retry with `numpy` unpinned, then raise `Unbuildable`.
  - `recipe_for` reads `requirements*.txt` and `[project].dependencies`. `# shortcut: pins and --pandas only; read lock files when a user needs it`
  - `python_for` picks the newest release by `date` that satisfies `requires_python`, from: 3.8 2019-10-14, 3.9 2020-10-05, 3.10 2021-10-04, 3.11 2022-10-24, 3.12 2023-10-02, 3.13 2024-10-07, 3.14 2025-10-07; else `3.7`.

- [ ] **Step 4: Run** `pytest tests/test_envs.py`. Expected: PASS. **Commit** `add environment builder`.

### Task 4: Test runner

**Files:**
- Create: `src/bitecheck/runner.py`
- Test: `tests/test_runner.py`

**Interfaces:**
- Consumes: `sandbox.run`, `sandbox.read_output`, `envs.Recipe`, `envs.image`
- Produces:
  - `Run(tests: dict[str, str], failures: dict[str, str], executed: dict[str, set[int]], log: str)`. `tests` maps `classname::name` to `passed`, `failed`, `error` or `skipped`; `executed` maps project-relative paths to line numbers.
  - `run_tests(project: Path, image: str, recipe: Recipe, *, test_code: str | None = None, select: tuple[str, ...] = (), coverage: bool = False, seconds: int = 600) -> Run`

With `test_code`, the file is `test_bitecheck.py` in the copy and only it runs (`select` narrows it). Without, the project's own tests in `select` run.

- [ ] **Step 1: Write the failing test**

```python
pytestmark = [pytest.mark.docker, pytest.mark.network]
RECIPE = Recipe("3.12", "3.0.1", (), "2026-03-24")

def test_project_settings_do_not_interfere(tmp_path):    # Review Focus 3
    (tmp_path / "proj.py").write_text(
        "import warnings\ndef f():\n    warnings.warn('old', FutureWarning)\n    return 1\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\nfilterwarnings = error\naddopts = --no-such-flag\n")
    (tmp_path / ".coveragerc").write_text("[run]\nomit = proj.py\n")
    code = "import proj\ndef test_f():\n    assert proj.f() == 1\n"
    got = run_tests(tmp_path, image(RECIPE), RECIPE, test_code=code, coverage=True)
    assert got.tests == {"test_bitecheck::test_f": "passed"}
    assert {3, 4} <= got.executed["proj.py"]
    assert "test_bitecheck.py" not in got.executed
    assert not (tmp_path / "test_bitecheck.py").exists()
```

- [ ] **Step 2: Run** `pytest tests/test_runner.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** In the container: `cp -a /src/. /tmp/work/`, copy the test file in from `/out`, run `recipe.prepare`, then:

```bash
COVERAGE_FILE=/tmp/cov python -m coverage run --rcfile=/dev/null --source=. -m pytest $SELECT -q -p no:cacheprovider -o addopts= -o junit_family=xunit1 -W default --continue-on-collection-errors --junitxml=/out/junit.xml
```

  then `coverage json --rcfile=/dev/null -o /out/cov.json`. `--source=.` does not see a copy of the project that `prepare` installs: also pass the directory it installs into, and map an installed file back to its source file by the end of its path. Test it: a fixture whose `prepare` installs the package, with a test that imports the installed copy, must show its lines in `executed`. Pass `-W default` only for `test_code`, so a project's own tests keep their warning rules. Set `HOME=/tmp`, `PIP_USER=1` (the image is read-only, so a `prepare` that installs goes to the user site), `MPLBACKEND=Agg`, `SETUPTOOLS_SCM_PRETEND_VERSION=99.0`, `PYTHONPATH` from `recipe.path`, then `recipe.env`. Read both reports with `read_output`; `failures` is the text of each `failure` or `error` element.
- [ ] **Step 4: Run** `pytest tests/test_runner.py`. Expected: PASS. **Commit** `run tests and coverage in the sandbox`.

### Task 5: Verdict rules

**Files:**
- Create: `src/bitecheck/verdict.py`
- Test: `tests/test_verdict.py`

**Interfaces:**
- Consumes: `runner.Run`
- Produces:
  - `Verdict(status: str, reason: str)` (frozen dataclass)
  - `stand_ins(code: str) -> list[str]`
  - `reads_version(code: str) -> bool`
  - `counting_lines(source: str, function: str = "") -> set[int]`
  - `new_api_failure(traceback: str) -> bool`
  - `decide(code: str, project: Path, file: str, function: str, buggy: Run, alone: Run | None, fixed: Run | None) -> Verdict`

`buggy` is the test on your pandas. `alone` is its first failing test run again by itself with coverage. `fixed` is that test on the fixed pandas, or `None` when it could not be built or collected there.

The first matching row wins:

| Condition | Status | Reason says |
|---|---|---|
| the code reads a library version | `unknown` | it reads the version |
| no test was collected on your pandas | `unknown` | the test did not run |
| no test failed | `likely` | no failing test |
| it did not fail again alone | `unknown` | it fails only sometimes |
| `alone` ran no counting line of `file` / `function` | `likely` | it does not run your code |
| `new_api_failure` | `likely` | your version lacks what it uses |
| `stand_ins` is not empty | `likely` | which stand-ins |
| `fixed` is `None` | `reproduced` | no run on a fixed version |
| the test passes on `fixed` | `proven` | |
| otherwise | `likely` | it fails on the fixed version too |

- [ ] **Step 1: Write the failing test**

```python
PROJECT = "import pandas as pd\n\ndef total(df):\n    return df.sum()\n\ndef other():\n    return 1\n"
CODE = "import proj\ndef test_x():\n    assert proj.total([1]) == 1\n"
FAIL = "test_bitecheck.py:3: AssertionError"
KEY = "test_bitecheck::test_x"

def ran(status, executed=(), trace=""):
    return Run({KEY: status}, {KEY: trace} if status == "failed" else {}, {"proj.py": set(executed)}, "")

@pytest.fixture
def project(tmp_path):
    (tmp_path / "proj.py").write_text(PROJECT)
    return tmp_path

def status(project, code=CODE, executed=(1, 3, 4), trace=FAIL, fixed="passed"):
    bad = ran("failed", executed, trace)
    fix = ran(fixed) if fixed else None
    return decide(code, project, "proj.py", "total", bad, bad, fix).status

def test_three_checks(project):
    assert status(project) == "proven"
    assert status(project, fixed=None) == "reproduced"
    assert status(project, fixed="failed") == "likely"

def test_only_the_suspected_function_counts(project):     # Review Focus 2
    assert status(project, executed=(1, 3, 6)) == "likely"      # import only
    assert status(project, executed=(1, 3, 6, 7)) == "likely"   # another function
    assert counting_lines(PROJECT) == {4, 7}
    assert counting_lines(PROJECT, "total") == {4}
    assert counting_lines("import pandas as pd\ndf = pd.DataFrame()\n") == {2}

def test_missing_api_is_not_a_bug(project):               # Review Focus 1
    trace = ("test_bitecheck.py:3: \n_ _ _\n"
             "/usr/local/lib/python3.12/site-packages/pandas/core/generic.py:6318: AttributeError")
    assert status(project, trace=trace) == "likely"
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\nproj.py:4: TypeError")
    # pytest prints middle frames as "path:line: in name": the project's frame must still be seen
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\npkg/core.py:5: in parse\n    x()\n"
                               "/env/site-packages/pandas/core/interchange/column.py:147: AttributeError")

@pytest.mark.parametrize("cheat", [
    "class Fake:\n    pass\n",
    "from unittest.mock import MagicMock\n",
    "def test_y(monkeypatch):\n    pass\n",
    "import proj\nproj.total = None\n",
    "import sys\nsys.modules['db'] = None\n",
])
def test_stand_ins_are_at_most_likely(project, cheat):
    assert stand_ins(cheat)
    assert status(project, code=cheat + CODE) == "likely"

def test_version_reading_test_is_rejected(project):
    code = "import pandas as pd\n" + CODE + "    assert pd.__version__ != '3.0.1'\n"
    assert status(project, code=code) == "unknown"
```

- [ ] **Step 2: Run** `pytest tests/test_verdict.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement**, using `ast`:
  - `counting_lines`: statements inside function bodies (not docstrings), plus module-level statements that use a name imported from pandas. With `function` (last dotted part), only that function; if no such function exists, the whole-file rule.
  - `new_api_failure`: the final exception is `AttributeError`, `TypeError`, `ImportError` or `ModuleNotFoundError`, and the last frame outside `site-packages` is `test_bitecheck.py`. Frames come in two forms, `path:line: ` and `path:line: in name`; read both.
  - `stand_ins`: class definitions, `unittest.mock`, `mocker`, `monkeypatch`, `setattr`, assignment to an attribute of an imported module or into `sys.modules`.
  - `reads_version`: `__version__`, `importlib.metadata`, `pkg_resources`, `importorskip(..., minversion=)`.
  - Add the comment `# shortcut: coverage shows your function ran, not that the asserted value came from it; the Skeptic closes this later`.
- [ ] **Step 4: Run** `pytest tests/test_verdict.py`. Expected: PASS. **Commit** `add verdict rules`.

### Task 6: History cases and the full proof

**Files:**
- Create: `src/bitecheck/cases.py`, `cases/{02,03,05,08,11,13}.json`, `cases/{02,03,05,08,11,13}_test.py`
- Modify: `src/bitecheck/verdict.py` (add `prove`)
- Test: `tests/test_cases.py`

**Interfaces:**
- Consumes: `envs.image`, `envs.fixed_image`, `runner.run_tests`, `verdict.decide`
- Produces:
  - `prove(project: Path, recipe: Recipe, code: str, fix: str, file: str, function: str = "") -> Verdict` in `verdict.py`
  - `Case` (frozen dataclass): `id, repo, sha, date: str; issue: int; bug, fix: str; workaround_files, own_tests: tuple[str, ...]; recipe: Recipe; proof: Path; checked: bool`
  - `load(folder: Path) -> list[Case]`
  - `checkout(case: Case, into: Path, *, with_workaround: bool = False) -> Path`
  - `check(case: Case, cache: Path) -> list[str]` (problems; empty means sound)
  - `sealed(repo: str) -> bool` (first byte of `sha256(repo)` below 77, about 30%)
  - `candidates(limit: int) -> list[dict]`

A case is sound when `prove` on the commit's parent gives `proven` (or `reproduced` where the fixed pandas cannot run the old code), the same test passes with the workaround files on the buggy pandas, and it runs a line the workaround changed. `checked` is set by a person who has read it.

- [ ] **Step 1: Write the failing test**

```python
def test_sealed_split_is_stable():
    names = [f"org/repo{i}" for i in range(1000)]
    got = [sealed(n) for n in names]
    assert got == [sealed(n) for n in names] and 250 < sum(got) < 350

def test_week_one_cases_load():
    found = load(Path("cases"))
    assert {"02", "03", "05", "08", "11", "13"} <= {c.id for c in found}
    assert all(c.proof.exists() for c in found)

@pytest.mark.docker
@pytest.mark.network
@pytest.mark.parametrize("case", load(Path("cases")), ids=lambda c: c.id)
def test_case_is_sound(case, tmp_path):
    assert check(case, tmp_path) == []
```

- [ ] **Step 2: Run** `pytest tests/test_cases.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** `prove` runs the test on `image(recipe)`, reruns the first failing test alone with coverage, runs it on `fixed_image(recipe, ..., fix)` (`None` on `Unbuildable` or if not collected), and calls `decide`. Convert the six cases from `experiments/week1/cases.json`; five proofs come from `week1/step3/`, and case 05 (vega-altair, pandas issue 55069) needs one written by hand. Port `checkout`, `workspace` and `changed_lines` from `killtest.py`, keeping the symlink refusal. `candidates` uses `gh api search/commits`, keeps one commit per project that changes a library `.py` file and has tests at its parent, and caches the answers.
- [ ] **Step 4: Run** `pytest tests/test_cases.py`. Expected: PASS. If a week-one proof now comes out `likely`, read why, fix the proof test (not the rule), and note it in the commit. **Commit** `add history cases`.

### Task 7: Model client and test writer

**Files:**
- Create: `src/bitecheck/llm.py`, `src/bitecheck/writer.py`, `tests/fakes.py`
- Test: `tests/test_llm.py`, `tests/test_writer.py`

**Interfaces:**
- Produces:
  - `OverBudget(Exception)`; `Budget(limit: int)` with `used: int` and `add(reply: AIMessage) -> None`, which raises `OverBudget`
  - `chat_model(role: str) -> BaseChatModel` for `"finder"` and `"writer"`
  - `prompt(*, note: str, bug: str, fix: str | None, python: str, files: dict[str, str]) -> str`
  - `write_test(model, budget: Budget, *, note, bug, fix, python, files) -> str | None`
  - `tests/fakes.py`: `Fake`, `reply(text, tokens=10)`, `json_reply(obj)`

- [ ] **Step 1: Write the fake, then the failing tests**

```python
# tests/fakes.py
class Fake(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

def reply(text, tokens=10):
    usage = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return AIMessage(content=text, usage_metadata=usage)

def json_reply(obj):
    return reply(f"```json\n{json.dumps(obj)}\n```")
```

```python
def test_budget():
    budget = Budget(100)
    budget.add(reply("a", 60))
    with pytest.raises(OverBudget):
        budget.add(reply("b", 60))
    with pytest.raises(OverBudget):          # no usage reported: still counted
        Budget(10).add(AIMessage(content="x" * 400))

def test_prompt_without_a_fixed_version():
    text = prompt(note="GH 5: wrong sum", bug="3.0.1", fix=None, python="3.12", files={"a.py": "X = 1"})
    for part in ("GH 5: wrong sum", "3.0.1", "a.py", "exactly one test function", "no mocks"):
        assert part in text
    assert "PASS" not in text

def test_writer_returns_the_code_block():
    args = dict(note="n", bug="3.0.1", fix="3.1.0", python="3.12", files={})
    good = Fake(responses=[reply("```python\ndef test_x():\n    pass\n```")])
    assert write_test(good, Budget(1000), **args) == "def test_x():\n    pass\n"
    assert write_test(Fake(responses=[reply("no idea")]), Budget(1000), **args) is None
```

- [ ] **Step 2: Run** `pytest tests/test_llm.py tests/test_writer.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** `chat_model` returns `ChatOpenAI(model=BITECHECK_<ROLE>_MODEL, base_url=BITECHECK_BASE_URL, api_key=BITECHECK_API_KEY, max_completion_tokens=8000)`, all from the environment, with no default; a missing variable exits naming it. The prompt is `TEMPLATE` from `week1/step3.py` plus: exactly one test function; no mocks, patches or stand-in classes; never read a version number; assert only on what the project's code returns or raises.

  Model note: the design starts single calls on `Qwen/Qwen3.5-4B`, and Hugging Face listed **no hosted provider** for it on 27 December 2026. `Qwen/Qwen3.5-27B` was served by DeepInfra through `https://router.huggingface.co/v1`. Either serve the 4B yourself or use a hosted model for both roles.
- [ ] **Step 4: Run** the two test files. Expected: PASS. **Commit** `add model client and test writer`.

### Task 8: Finder agent

**Files:**
- Create: `src/bitecheck/finder.py`
- Test: `tests/test_finder.py`

**Interfaces:**
- Consumes: `notes.Entry`, `llm.Budget`
- Produces:
  - `Suspect(issue: int, file: str, function: str, why: str, version: str, note: str)` (frozen dataclass)
  - `Unfinished(Exception)`
  - `tools(root: Path, opened: list[str]) -> list[BaseTool]` named `list_files`, `read_file`, `search`
  - `find(model, budget: Budget, project: Path, entries: list[Entry], bug: str, *, steps: int = 40, opened: list[str] | None = None) -> list[Suspect]`

- [ ] **Step 1: Write the failing test**

```python
def test_tools_stay_inside(tmp_path):                      # Review Focus 5
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    (tmp_path / "secret").write_text("s3cret")
    (root / "link").symlink_to(tmp_path / "secret")
    opened = []
    read = {t.name: t for t in tools(root, opened)}["read_file"]
    for path in ("../secret", str(tmp_path / "secret"), "link"):
        assert "s3cret" not in read.invoke({"path": path})
    assert "x = 1" in read.invoke({"path": "a.py"})
    assert opened == ["a.py"]

def test_only_real_suspects_and_at_most_five(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    entries = [Entry(frozenset({i}), "3.1.0", f"wrong sum (GH {i})") for i in range(7)]
    hit = {"file": "a.py", "function": "f", "why": "w"}

    def ask(answer):
        return find(Fake(responses=[json_reply(answer)]), Budget(10_000), tmp_path, entries, "3.0.1")

    [s] = ask([{"gh": 1, **hit}, {"gh": 999, **hit}, {"gh": 2, **hit, "file": "nope.py"}])
    assert (s.issue, s.version, s.note) == (1, "3.1.0", "wrong sum (GH 1)")
    assert len(ask([{"gh": i, **hit} for i in range(7)])) == 5
    assert ask([]) == []

def test_running_out_of_steps_is_not_an_empty_answer(tmp_path):
    call = AIMessage(content="", tool_calls=[{"name": "list_files", "args": {}, "id": "1"}])
    with pytest.raises(Unfinished):
        find(Fake(responses=[call]), Budget(10_000), tmp_path, [], "3.0.1", steps=3)
```

- [ ] **Step 2: Run** `pytest tests/test_finder.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** `find` copies the project without symlinks and writes `changes.txt` (`[version] text`, one entry per line) into a temporary folder that the tools are rooted in. Use `create_agent(model, tools, system_prompt=..., middleware=[...])` with `ModelCallLimitMiddleware(run_limit=steps, exit_behavior="end")` and a middleware whose `after_model` calls `budget.add` on the latest reply. The prompt is `TASK` from `week1/step4.py`, asking for `gh`, `file`, `function`, `why`. Drop answers whose issue is not in `entries` or whose file is not in the project. No JSON block at the end raises `Unfinished`.
- [ ] **Step 4: Run** `pytest tests/test_finder.py`. Expected: PASS. **Commit** `add finder agent`.

### Task 9: Scan, report and command line

**Files:**
- Create: `src/bitecheck/scan.py`, `src/bitecheck/cli.py`, `README.md`
- Test: `tests/test_scan.py`

**Interfaces:**
- Consumes: `notes.fetch`, `notes.index`, `envs.recipe_for`, `verdict.prove`, `finder.find`, `writer.write_test`, `llm.*`
- Produces:
  - `Finding(suspect: Suspect, verdict: Verdict, test: str | None)`
  - `Report(pandas: str, findings: list[Finding], entries: int, tokens: int, stopped: str | None)`
  - `scan(project: Path, recipe: Recipe, entries: list[Entry], *, finder, writer, budget: Budget) -> Report`
  - `render(report: Report) -> str`
  - `cli.main(argv: list[str] | None = None) -> int` for `bitecheck scan PATH [--pandas X] [--date YYYY-MM-DD] [--budget N]`

- [ ] **Step 1: Write the failing test**

```python
def finding(status):
    s = Suspect(111, "a.py", "f", "w", "3.1.0", "wrong sum (GH 111)")
    return Finding(s, Verdict(status, "because"), "def test_x():\n    pass\n")

def test_report():
    text = render(Report("3.0.1", [finding("proven"), finding("likely")], entries=819, tokens=1234, stopped=None))
    assert "pandas 3.0.1: 1 proven, 0 reproduced, 1 likely, 0 unknown" in text
    assert "def test_x" in text and "fixed in 3.1.0" in text and "819" in text
    assert "Not confirmed (not warnings)" in text
    assert "safe" not in text.lower()

def test_stopped_scan_says_why():
    text = render(Report("3.0.1", [], entries=0, tokens=0, stopped="could not build: no wheel"))
    assert "could not build" in text and "safe" not in text.lower()

@pytest.mark.docker
@pytest.mark.network
def test_end_to_end(tmp_path):
    case = next(c for c in load(Path("cases")) if c.id == "02")
    old = checkout(case, tmp_path / "old")
    entry = next(e for e in index(fetch(tmp_path / "notes"), case.bug, case.fix) if case.issue in e.issues)
    hit = {"gh": case.issue, "file": case.workaround_files[0], "function": "", "why": "w"}
    writer = Fake(responses=[reply(f"```python\n{case.proof.read_text()}```")])
    report = scan(old, case.recipe, [entry], finder=Fake(responses=[json_reply([hit])]),
                  writer=writer, budget=Budget(10_000))
    assert [f.verdict.status for f in report.findings] == ["proven"]
```

- [ ] **Step 2: Run** `pytest tests/test_scan.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** `scan`: `find`, then for each suspect `write_test` with that file's text and `prove`; no code means `likely`, "no test written". `likely` findings are printed last, under `Not confirmed (not warnings)`. `OverBudget` leaves the rest `unknown`, "token limit". `Unbuildable` or `Unfinished` sets `stopped`. The report prints each `proven` or `reproduced` test (it holds the input), the number of release-note entries searched, tokens used, and that entries it did not name are not cleared. `--budget` defaults to 600,000 and `--date` to today; the exit code is 2 when stopped. The README says what the statuses mean and what BiteCheck does not do.
- [ ] **Step 4: Run** `pytest` (everything). Expected: PASS.
- [ ] **Step 5: Smoke run with a real model** (needs the key): check out case 02's old code and run `bitecheck scan` on it with `--pandas`. Expected: a report with a token count, whatever it finds. Show the user the output. **Commit** `add scan command`.

### Task 10: Baselines and scores

**Files:**
- Create: `src/bitecheck/evaluate.py`
- Test: `tests/test_evaluate.py`

**Interfaces:**
- Consumes: `cases.*`, `scan.scan`, `verdict.prove`, `runner.run_tests`
- Produces:
  - `Result(case: str, method: str, warned: bool, green: bool | None, warnings: int, tokens: int, seconds: float)`
  - `named(entry_text: str, called: set[str]) -> bool`
  - `own_tests(case, cache) -> Result`, `mentions(case, entries) -> Result`, `one_call(case, entries, writer) -> Result`, `first_version(case, entries, finder, writer) -> Result`
  - `score(results: list[Result], cases: list[Case], model_date: str) -> str`
  - `python -m bitecheck.evaluate --method NAME [--sealed]`

| Method | Warned means | Green means |
|---|---|---|
| `own_tests` (upgrade and run your tests) | a test fails on the buggy pandas and passes on the fixed one | that test also passes with the workaround |
| `mentions` (every entry naming a function you call) | the case's issue is among them; also count them | not applicable |
| `one_call` (given the entry and the file) | `proven` or `reproduced` | its test passes with the workaround |
| `first_version` | any `proven` or `reproduced` | a `proven` or `reproduced` test passes with the workaround |

Each method sees only `index(notes, case.bug, through=case.fix)`. `warnings` never counts `likely` results.

- [ ] **Step 1: Write the failing test**

```python
def test_named_is_whole_word():
    assert named("Fixed bug in read_csv with dtype", {"read_csv"})
    assert not named("Fixed bug in read_csv_chunked", {"read_csv"})

def make(id, date):
    repo = next(f"o/{id}{i}" for i in range(99) if not sealed(f"o/{id}{i}"))
    return Case(id, repo, "s", date, 1, "3.0.1", "3.1.0", (), (), Recipe("3.12", "3.0.1", (), date), Path("t"), True)

def test_score_reports_newer_cases_apart():
    results = [Result("a", "one_call", True, True, 1, 100, 2.0),
               Result("b", "one_call", False, False, 0, 300, 4.0)]
    table = score(results, [make("a", "2026-01-01"), make("b", "2026-12-01")], model_date="2026-06-01")
    assert "| one_call | before | 1 | 100% | 100% |" in table
    assert "| one_call | after | 1 | 0% | 0% |" in table
```

- [ ] **Step 2: Run** `pytest tests/test_evaluate.py`. Expected: FAIL (import error).
- [ ] **Step 3: Implement.** Columns: method, cases before or after the model's release (`--model-date`), count, warned, green, mean warnings, mean tokens, mean seconds. The command runs only `checked` cases, and `sealed` ones only with `--sealed`.
- [ ] **Step 4: Run** `pytest tests/test_evaluate.py`. Expected: PASS. **Commit** `add baselines and scoring`.

### Task 11: Measure, then decide

**Files:**
- Create: more files in `cases/`, `experiments/scores.md`, `experiments/false_alarms/RULE.md`, `experiments/false_alarms/RESULTS.md`

No new code unless something breaks (then: failing test first).

- [ ] **Step 1: Collect cases.** Run `candidates`, newest first; for each, write a recipe and a proof test and run `check`, until 30 are sound or none are left. Report the count and how many were rejected, with reasons.
- [ ] **Step 2: Stop for the user** to read each new case and set `checked`.
- [ ] **Step 3: Score** all four methods on the checked, unsealed cases with real models; save the table to `experiments/scores.md`. Commit.
- [ ] **Step 4: Write `RULE.md` before looking for projects:** Python projects with a pinned pandas, tests, a push in the last 90 days and 50 to 500 stars, none from `cases/`, ordered by stars, the first 10 that build. One scan each, no reruns. And the decision rule, proposed here:
  - any false `proven`: fix the checks before adding any agent;
  - `likely` is not a warning (decided after the kill tests). Still check those results by hand and record them apart.
- [ ] **Step 5: Scan the 10**, then check **every** warning by hand: real or false, and why. Record them with tokens and minutes per scan in `RESULTS.md`.
- [ ] **Step 6: Apply the rule and commit.** The next plan (retrieval and the first extra agent) is written from these numbers.

---

## Not in this plan

Postgres and pgvector retrieval, the Trigger writer, Investigator, Reproducer, Skeptic and Fixer, the release-note reproduction cases that test the Reproducer, open bugs from GitHub issues, the GitHub Action, web view, MCP server, tracing with Langfuse and Inspect AI.
