"""History cases: commits that worked around a pandas bug, each with a test that proves it."""
import ast
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .envs import Recipe, image
from .runner import run_tests
from .verdict import prove


@dataclass(frozen=True)
class Case:
    id: str
    repo: str  # "owner/name" on github.com
    sha: str  # the commit that worked around the bug
    date: str
    issue: int
    bug: str  # the pandas the project had
    fix: str  # the first pandas without the bug
    workaround_files: tuple[str, ...]
    own_tests: tuple[str, ...]
    recipe: Recipe
    proof: Path
    checked: bool = False  # a person has read it
    function: str = ""  # the function in the workaround files that the proof is about


def load(folder: Path) -> list[Case]:
    cases = []
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        spec = data.pop("recipe")
        recipe = Recipe(spec["python"], data["bug"], tuple(spec["requires"]), data["date"],
                        from_source=tuple(spec.get("from_source", ())),
                        build_requires=tuple(spec.get("build_requires", ())),
                        prepare=tuple(map(tuple, spec.get("prepare", ()))),
                        path=tuple(spec.get("path", ["."])), env=tuple(spec.get("env", {}).items()))
        data |= {name: tuple(data[name]) for name in ("workaround_files", "own_tests")}
        cases.append(Case(id=path.stem, recipe=recipe, proof=folder / f"{path.stem}_test.py", **data))
    return cases


def sealed(repo: str) -> bool:
    """About 30% of projects, the same ones every time, are held out until the method is settled."""
    return hashlib.sha256(repo.encode()).digest()[0] < 77


def checkout(case: Case, into: Path, *, with_workaround: bool = False) -> Path:
    """The project before the workaround, in `into`; optionally with the workaround's own files."""
    if not (into / ".git").is_dir():
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout",
                        f"https://github.com/{case.repo}.git", str(into)], check=True)
    _git(into, "checkout", "-q", "-f", f"{case.sha}^")
    if with_workaround:
        for name in case.workaround_files:
            target = into / name
            # the repository is untrusted: a link could make this write outside it
            if target.is_symlink() or not target.resolve().is_relative_to(into.resolve()):
                raise ValueError(f"{name} leads out of the project")
            target.write_bytes(_git(into, "show", f"{case.sha}:{name}"))
    return into


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def changed_lines(repo: Path, sha: str, name: str) -> set[int]:
    """First lines of the old statements that the workaround replaced or inserted after."""
    diff = _git(repo, "diff", "-U0", f"{sha}^", sha, "--", name).decode(errors="replace")
    touched = {int(start) + i for start, size in re.findall(r"^@@ -(\d+)(?:,(\d+))?", diff, re.MULTILINE)
               for i in range(max(int(size or 1), 1))}
    source = _git(repo, "show", f"{sha}^:{name}").decode("utf-8-sig", errors="replace")
    spans = [(node.lineno, node.end_lineno) for node in ast.walk(ast.parse(source))
             if isinstance(node, (ast.stmt, ast.excepthandler))]
    text = source.split("\n")
    return {min((end - start, start) for start, end in spans if start <= line <= end)[1]
            for line in touched
            if line <= len(text) and text[line - 1].strip() and not text[line - 1].lstrip().startswith("#")
            and any(start <= line <= end for start, end in spans)}


def check(case: Case, cache: Path) -> list[str]:
    """What is wrong with a case; empty means it is sound. Needs Docker and the internet."""
    project = checkout(case, cache / case.id)
    code = case.proof.read_text(encoding="utf-8")
    problems = []
    verdicts = [prove(project, case.recipe, code, case.fix, file, case.function)
                for file in case.workaround_files]
    if not any(verdict.status in ("proven", "reproduced") for verdict in verdicts):
        problems.append("not proven: " + "; ".join(f"{v.status}, {v.reason}" for v in verdicts))
    buggy = run_tests(project, image(case.recipe), case.recipe, test_code=code, coverage=True)
    if not any(changed_lines(project, case.sha, file) & buggy.executed.get(file, set())
               for file in case.workaround_files):
        problems.append("it runs no line that the workaround changed")
    checkout(case, project, with_workaround=True)
    worked_around = run_tests(project, image(case.recipe), case.recipe, test_code=code)
    if set(worked_around.tests.values()) != {"passed"}:
        problems.append(f"it does not pass with the workaround: {worked_around.tests or worked_around.log[-500:]}")
    return problems
