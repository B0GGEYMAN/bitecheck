"""One scan: find suspects, write a test for each, and let the code judge it."""
from dataclasses import dataclass, field
from pathlib import Path

from packaging.version import Version

from .envs import Recipe, Unbuildable, image
from .finder import Suspect, Unfinished, _text, find
from .llm import Budget, ModelFailed, OverBudget
from .notes import Entry
from .verdict import Verdict, prove
from .writer import write_test

STATUSES = ("proven", "reproduced", "likely", "unknown")
WARNINGS = ("proven", "reproduced")


@dataclass
class Finding:
    suspect: Suspect
    verdict: Verdict
    test: str | None


@dataclass
class Report:
    pandas: str
    findings: list[Finding]
    entries: int
    tokens: int
    stopped: str | None
    newest: str = ""  # the newest release whose notes were searched
    opened: list[str] = field(default_factory=list)  # every file the finder looked at


def scan(project: Path, recipe: Recipe, entries: list[Entry], *, finder, writer, budget: Budget,
         passes: int = 1) -> Report:
    findings, opened, stopped = [], [], None
    try:
        if entries:
            image(recipe)  # an environment that cannot be built should cost no tokens
        suspects = []  # one search can miss what another names; the proof step weeds out the extra ones
        for number in range(passes if entries else 0):
            try:
                new = find(finder, budget, project, entries, recipe.pandas, opened=opened,
                           internal=number % 2 == 0)  # the two wordings miss different bugs
            except (OverBudget, Unfinished, ModelFailed) as error:
                if not suspects:
                    raise
                stopped = f"a search pass did not finish: {error}"
                break
            suspects += [one for one in new if not any(_same(one, earlier) for earlier in suspects)]
        for number, suspect in enumerate(suspects):
            try:
                source = _source(project, suspect.file)
                code = None if source is None else write_test(
                    writer, budget, note=suspect.note, bug=recipe.pandas, fix=suspect.version,
                    python=recipe.python, files={suspect.file: source})
            except (OverBudget, ModelFailed) as error:
                over = isinstance(error, OverBudget)
                stopped = "token limit reached" if over else str(error)
                why = "token limit" if over else "not tested: the scan stopped"
                findings += [Finding(left, Verdict("unknown", why), None) for left in suspects[number:]]
                break
            verdict = Verdict("likely", "no test written") if code is None else prove(
                project, recipe, code, suspect.version, suspect.file, suspect.function)
            findings.append(Finding(suspect, verdict, code))
    except OverBudget:
        stopped = "token limit reached while searching"
    except Unbuildable as error:
        stopped = f"could not build: {error}"
    except (Unfinished, ModelFailed) as error:
        stopped = str(error)
    newest = max((entry.version for entry in entries), key=Version, default="")
    return Report(recipe.pandas, findings, len(entries), budget.used, stopped, newest, opened)


def _same(a: Suspect, b: Suspect) -> bool:
    """One place, though two searches may write its function as `f` or as `Class.f()`."""
    x, y = (f".{suspect.function.strip('` ').split('(')[0]}" for suspect in (a, b))
    return (a.issue, a.file) == (b.issue, b.file) and (x.endswith(y) or y.endswith(x))


def _source(project: Path, file: str) -> str | None:
    """The text of a project file, read only if no link leads to it."""
    path = project.resolve() / file
    return _text(path) if path.resolve() == path and path.is_file() else None


def render(report: Report) -> str:
    counts = ", ".join(f"{sum(f.verdict.status == s for f in report.findings)} {s}" for s in STATUSES)
    up_to = f", up to pandas {report.newest}" if report.newest else ""
    lines = [f"pandas {report.pandas}: {counts}",
             f"Searched {report.entries} release-note entries{up_to}. Tokens used: {report.tokens:,}."]
    if report.stopped:
        lines.append(f"Stopped early: {report.stopped}")
    for finding in (f for f in report.findings if f.verdict.status in WARNINGS):
        lines += ["", f"{finding.verdict.status.upper()}  {_where(finding.suspect)}", f"  {finding.suspect.note}",
                  f"  {finding.verdict.reason}", "", finding.test or ""]
    others = [f for f in report.findings if f.verdict.status not in WARNINGS]
    if others:
        lines += ["", "Not confirmed (not warnings)"]
        lines += [f"- {f.verdict.status}: {_where(f.suspect)}: {f.verdict.reason}" for f in others]
    lines += ["", "Entries not named here are not cleared: BiteCheck can miss bugs."]
    # model and project text reaches the terminal here: no escape sequences
    return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in "\n".join(lines))


def _where(suspect: Suspect) -> str:
    function = f": {suspect.function}" if suspect.function else ""
    return f"{suspect.file}{function}  (GH {suspect.issue}, fixed in {suspect.version})"
