"""pytest and coverage in the sandbox."""
import json
import posixpath
import shlex
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from .envs import Recipe, _scratch
from .finder import _copy
from .sandbox import read_output, run

TEST_FILE = "test_bitecheck.py"
WORK = "/tmp/work"  # the project is copied here, so that it can be written to
# shortcut: links and larger files are left out of the copy; raise when a project's tests need them
LARGEST = 50_000_000
PYTEST = ["-q", "-p", "no:cacheprovider", "-o", "addopts=", "-o", "junit_family=xunit1",
          "--continue-on-collection-errors", "--junitxml=/out/junit.xml"]
STATES = (("failure", "failed"), ("error", "error"), ("skipped", "skipped"))
WORST = ("passed", "skipped", "error", "failed")  # a test can have two entries; the worse one counts


@dataclass
class Run:
    tests: dict[str, str]  # "classname::name" -> passed | failed | error | skipped
    failures: dict[str, str]  # same keys -> traceback text
    executed: dict[str, set[int]]  # project-relative path -> line numbers
    log: str


def run_tests(project: Path, image: str, recipe: Recipe, *, test_code: str | None = None,
              select: tuple[str, ...] = (), coverage: bool = False, seconds: int = 600) -> Run:
    """Run `test_code`, or without it the project's own tests in `select`, on a copy of `project`."""
    paths = [posixpath.normpath(posixpath.join(WORK, path)) for path in recipe.path]
    # where `prepare` may install the project: outside the copy, or in the user's site-packages
    installs = [path for path in paths if path != WORK and not path.startswith(f"{WORK}/")] + ["/tmp/.local"]
    pytest = ["-m", "pytest", *(select or ([TEST_FILE] if test_code is not None else [])), *PYTEST]
    if test_code is not None:
        pytest += ["-W", "default"]  # the project's own tests keep their warning rules
    script = [f"mkdir -p {shlex.join([WORK, *installs])}", f"cp -R /src/. {WORK}/", f"cd {WORK}",
              *map(shlex.join, recipe.prepare)]
    script = " && ".join(script) + " || exit 1; "
    if coverage:
        source = ",".join([WORK, *installs])
        script += (f"COVERAGE_FILE=/tmp/cov {shlex.join(['python', '-m', 'coverage', 'run', '--rcfile=/dev/null'])} "
                   f"{shlex.join([f'--source={source}', *pytest])}; "
                   "COVERAGE_FILE=/tmp/cov python -m coverage json --rcfile=/dev/null -o /out/cov.json")
    else:
        script += shlex.join(["python", *pytest])
    # the image is read-only, so what `prepare` installs goes to the user site; pip refuses that with --target
    user = "0" if any("--target" in step for step in recipe.prepare) else "1"
    env = {"HOME": "/tmp", "PIP_USER": user, "MPLBACKEND": "Agg", "SETUPTOOLS_SCM_PRETEND_VERSION": "99.0",
           "PYTHONPATH": ":".join(paths)} | dict(recipe.env)
    with _scratch() as folder:
        src, out = folder / "src", folder / "out"
        out.mkdir()
        _copy(project, src, LARGEST)
        if test_code is not None:
            (src / TEST_FILE).write_text(test_code, encoding="utf-8")
        files = set()
        for path in (src, *src.rglob("*")):  # the sandbox's user has to read these
            path.chmod(0o755 if path.is_dir() else 0o644)
            if path.is_file():
                files.add(path.relative_to(src).as_posix())
        if test_code is not None:
            files.discard(TEST_FILE)
        result = run(image, ["sh", "-c", script], src=src, out=out, seconds=seconds, env=env)
        tests, failures = _junit(read_output(out, "junit.xml"))
        return Run(tests, failures, _executed(read_output(out, "cov.json"), files, installs), result.log)


def _junit(report: bytes | None) -> tuple[dict[str, str], dict[str, str]]:
    """Each test's state and traceback. The test could have written this file itself."""
    tests, failures = {}, {}
    try:
        cases = ElementTree.fromstring(report or b"").iter("testcase")
        for case in cases:
            key = f"{case.get('classname', '')}::{case.get('name', '')}"
            found = next(((case.find(tag), state) for tag, state in STATES if case.find(tag) is not None), None)
            element, state = found or (None, "passed")
            if key in tests and WORST.index(tests[key]) >= WORST.index(state):
                continue
            tests[key] = state
            if state in ("failed", "error"):
                failures[key] = element.text or element.get("message", "")
    except ElementTree.ParseError:
        return {}, {}
    return tests, failures


def _executed(report: bytes | None, files: set[str], installs: list[str]) -> dict[str, set[int]]:
    executed = {}
    try:
        for path, data in json.loads(report or b"")["files"].items():
            name = path if path in files else _installed(path, files, installs)
            if name:
                executed.setdefault(name, set()).update(map(int, data["executed_lines"]))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}
    return executed


def _installed(path: str, files: set[str], installs: list[str]) -> str | None:
    """The project file that the installed `path` is a copy of, going by the end of its path."""
    _, found, rest = path.rpartition("site-packages/")
    if not found:
        rest = next((path.removeprefix(f"{root}/") for root in installs if path.startswith(f"{root}/")), "")
    matches = [name for name in files if rest and (name == rest or name.endswith(f"/{rest}"))]
    return matches[0] if len(matches) == 1 else None
