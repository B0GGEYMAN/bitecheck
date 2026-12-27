"""Four ways to find a pandas bug, scored on the history cases."""
import argparse
import ast
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from packaging.version import Version

from .cases import Case, checkout, load, sealed
from .cli import cache_dir
from .envs import fixed_image, image
from .finder import _files, _text
from .llm import Budget, chat_model
from .notes import Entry, fetch, index
from .runner import run_tests
from .scan import WARNINGS, _source, scan
from .verdict import FAILING, prove
from .writer import write_test

METHODS = ("own_tests", "mentions", "one_call", "first_version")
BUDGET = 600_000  # tokens for one case
# a scan that stopped for one of these measured nothing; a step or token limit is the method's own miss
BROKEN = ("paused", "claude code failed", "could not build", "could not copy")


@dataclass
class Result:
    case: str
    method: str
    warned: bool
    green: bool | None  # the warning's test passes with the project's own workaround
    warnings: int  # `likely` is never counted
    tokens: int
    seconds: float


def named(entry_text: str, called: set[str]) -> bool:
    return not called.isdisjoint(re.findall(r"\w+", entry_text))


def own_tests(case: Case, cache: Path) -> Result:
    """Upgrade pandas and run the project's own tests."""
    start = time.monotonic()
    old = checkout(case, cache / case.id)
    yours = image(case.recipe)

    def tests(tag: str) -> dict[str, str]:
        found = run_tests(old, tag, case.recipe, select=case.own_tests, seconds=1800).tests
        if not found:
            print(f"case {case.id}: no tests ran", file=sys.stderr)
        return found

    before = tests(yours)
    after = tests(fixed_image(case.recipe, yours, case.fix))
    caught = [name for name, state in before.items() if state in FAILING and _passed(after, name)]
    green = False
    if caught:
        checkout(case, old, with_workaround=True)
        worked_around = tests(yours)
        green = any(_passed(worked_around, name) for name in caught)
    return Result(case.id, "own_tests", bool(caught), green, len(caught), 0, time.monotonic() - start)


def _passed(tests: dict[str, str], name: str) -> bool:
    if not name.startswith("::"):
        return tests.get(name) == "passed"
    module = name.removeprefix("::")  # it could not be imported before: now its tests have their own names
    states = {state for key, state in tests.items()
              if key.partition("::")[0] == module or key.startswith(f"{module}.")}
    return "passed" in states and states.isdisjoint(FAILING)


def mentions(case: Case, entries: list[Entry], cache: Path) -> Result:
    """Warn about every entry that names something the project calls."""
    start = time.monotonic()
    called = _called(checkout(case, cache / case.id))
    hits = [entry for entry in entries if named(entry.text, called)]
    warned = any(case.issue in entry.issues for entry in hits)
    return Result(case.id, "mentions", warned, None, len(hits), 0, time.monotonic() - start)


def _called(project: Path) -> set[str]:
    """The names of everything the project's Python files call."""
    names = set()
    for file in _files(project):
        if file.suffix != ".py":
            continue
        try:
            tree = ast.parse(_text(file) or "")
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                names.add(getattr(node.func, "attr", getattr(node.func, "id", "")))
    return names - {""}


def one_call(case: Case, entries: list[Entry], writer, cache: Path) -> Result:
    """One model call that is told the right entry and the right files: finding costs it nothing."""
    start = time.monotonic()
    old = checkout(case, cache / case.id)
    budget = Budget(BUDGET)
    cited = [entry for entry in entries if case.issue in entry.issues]
    warned = green = False
    if cited:
        entry = max(cited, key=lambda e: Version(e.version))
        files = {name: _source(old, name) or "" for name in case.workaround_files}
        code = write_test(writer, budget, note=entry.text, bug=case.bug, fix=entry.version,
                          python=case.recipe.python, files=files)
        if code:
            warned = any(prove(old, case.recipe, code, entry.version, name, case.function).status in WARNINGS
                         for name in case.workaround_files)
            green = warned and _passes_with_workaround(case, old, code)
    return Result(case.id, "one_call", warned, green, int(warned), budget.used, time.monotonic() - start)


def first_version(case: Case, entries: list[Entry], finder, writer, cache: Path) -> Result:
    """A whole scan, as `bitecheck scan` runs it."""
    start = time.monotonic()
    old = checkout(case, cache / case.id)
    report = scan(old, case.recipe, entries, finder=finder, writer=writer, budget=Budget(BUDGET))
    if report.stopped and report.stopped.startswith(BROKEN):
        raise RuntimeError(report.stopped)
    found = [finding for finding in report.findings if finding.verdict.status in WARNINGS]
    green = any(_passes_with_workaround(case, old, finding.test) for finding in found)
    return Result(case.id, "first_version", bool(found), green, len(found), report.tokens,
                  time.monotonic() - start)


def _passes_with_workaround(case: Case, old: Path, code: str) -> bool:
    checkout(case, old, with_workaround=True)
    run = run_tests(old, image(case.recipe), case.recipe, test_code=code)
    checkout(case, old)  # back to the old code for what runs next
    return set(run.tests.values()) == {"passed"}


def score(results: list[Result], cases: list[Case], model_date: str) -> str:
    """A table with the cases older and newer than the model apart: it may remember the older ones."""
    dates = {case.id: case.date for case in cases}
    lines = ["| method | cases | n | warned | green | warnings | tokens | seconds |",
             "|---|---|---|---|---|---|---|---|"]
    for method in METHODS:
        for side in ("before", "after"):
            rows = [r for r in results if r.method == method and (dates[r.case] < model_date) == (side == "before")]
            if rows:
                lines.append(f"| {method} | {side} | {len(rows)} | {_percent([r.warned for r in rows])} "
                             f"| {_percent([r.green for r in rows if r.green is not None])} "
                             f"| {sum(r.warnings for r in rows) / len(rows):.1f} "
                             f"| {sum(r.tokens for r in rows) / len(rows):,.0f} "
                             f"| {sum(r.seconds for r in rows) / len(rows):.0f} |")
    return "\n".join(lines)


def _percent(values: list[bool]) -> str:
    return f"{100 * sum(values) / len(values):.0f}%" if values else "-"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bitecheck.evaluate", description="Score one method on the checked history cases. "
        "one_call and first_version call a model and spend your plan.")
    parser.add_argument("--method", required=True, choices=METHODS)
    parser.add_argument("--model-date", required=True, type=date.fromisoformat,
                        help="the model's release day; cases before and after it are scored apart")
    parser.add_argument("--sealed", action="store_true", help="score the held-out cases instead of the others")
    parser.add_argument("--cases", type=Path, default=Path("cases"))
    args = parser.parse_args(argv)
    cases = [case for case in load(args.cases) if case.checked and sealed(case.repo) == args.sealed]
    if not cases:
        kind = "held-out" if args.sealed else "not held-out"
        print(f'no {kind} case is checked: read a case in {args.cases} and set "checked" to true', file=sys.stderr)
        return 2
    cache = cache_dir()
    notes, checkouts = fetch(cache), cache / "cases"
    checkouts.mkdir(parents=True, exist_ok=True)
    results = []
    for case in cases:
        entries = index(notes, case.bug, through=case.fix)
        if args.method == "own_tests":
            result = own_tests(case, checkouts)
        elif args.method == "mentions":
            result = mentions(case, entries, checkouts)
        elif args.method == "one_call":
            result = one_call(case, entries, chat_model("writer"), checkouts)
        else:
            result = first_version(case, entries, chat_model("finder"), chat_model("writer"), checkouts)
        results.append(result)
        print(json.dumps(asdict(result)), file=sys.stderr, flush=True)  # paid for: keep it if a later one fails
    print(score(results, cases, args.model_date.isoformat()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
