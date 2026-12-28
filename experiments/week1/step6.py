"""Kill tests T3 and T4: the whole chain, suspect to verdict. Rules: RULES-weeks-2-14.md.

The verdict rules are the build plan's (its Task 5). A writer, a fresh agent, gets one suspect and
the file it points to; the test then runs on the project's pandas and on the release listing the fix.

Usage (as root): python3 step6.py prepare PANDAS_WHATSNEW_DIR TASK_DIR
                 python3 step6.py grade SUSPECTS_JSON TRANSCRIPT_DIR TASK_DIR
"""
import ast
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import killtest as k
import step3
import step4

HERE = Path(__file__).parent
OUT = HERE / "step6"
EXTRA = """
Also: write exactly one test function. Use no mocks, patches, monkeypatching or stand-in classes.
Never read a library's version number. Assert only on what this project's code returns or raises.
"""


@dataclass
class Run:
    tests: dict
    failures: dict
    executed: dict
    log: str


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str


def stand_ins(code):
    """Ways the test replaces something real with something of its own."""
    tree, found = ast.parse(code), []
    modules = {a.asname or a.name.split(".")[0] for node in ast.walk(tree)
               if isinstance(node, (ast.Import, ast.ImportFrom)) for a in node.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            found.append(f"class {node.name}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
            if any("mock" in n.lower() or n in ("patch", "create_autospec") for n in names):
                found.append("mock")
        elif isinstance(node, ast.arg) and node.arg in ("monkeypatch", "mocker"):
            found.append(node.arg)
        elif isinstance(node, ast.Name) and node.id == "setattr":
            found.append("setattr")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                base = target
                while isinstance(base, (ast.Attribute, ast.Subscript)):
                    base = base.value
                if base is not target and isinstance(base, ast.Name) and base.id in modules:
                    found.append(f"assigns into {base.id}")
    return found


def reads_version(code):
    return bool(re.search(r"__version__|importlib\.metadata|from importlib import metadata|pkg_resources|minversion",
                          code))


def counting_lines(source, function=""):
    """Lines whose running means the project's own code ran, not just its import."""
    tree = ast.parse(source)
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    chosen = [d for d in defs if d.name == function.split(".")[-1]]
    lines = set()
    for d in chosen or defs:
        first = d.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
        for statement in d.body[1:] if docstring else d.body:
            lines |= {n.lineno for n in ast.walk(statement) if isinstance(n, ast.stmt)}
    if not chosen:  # a script: module-level statements that use pandas
        aliases = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                aliases |= {a.asname or "pandas" for a in node.names if a.name.split(".")[0] == "pandas"}
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pandas":
                aliases |= {a.asname or a.name for a in node.names}
        skip = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)
        lines |= {s.lineno for s in tree.body if not isinstance(s, skip)
                  and any(isinstance(n, ast.Name) and n.id in aliases for n in ast.walk(s))}
    return lines


def same_file(file, executed):
    """Is the measured path this project file, in the source tree or as an installed copy?"""
    if executed == file or executed.endswith("/" + file):
        return True
    _, installed, tail = executed.rpartition("/site/")
    return bool(installed) and (file == tail or file.endswith("/" + tail))


def new_api_failure(traceback):
    """The test failed only because this version lacks something the test itself uses."""
    frames = re.findall(r"^(\S+\.pyx?):\d+:(?: in \S+| (\w+))?\s*$", traceback, re.MULTILINE)
    outside = [path for path, _ in frames if "site-packages" not in path]
    return (bool(outside) and frames[-1][1] in ("AttributeError", "TypeError", "ImportError", "ModuleNotFoundError")
            and Path(outside[-1]).name.startswith("test_bitecheck"))


def decide(code, project, file, function, buggy, alone, fixed):
    if reads_version(code):
        return Verdict("unknown", "it reads the version")
    if not any(key.startswith("test_bitecheck::") for key in buggy.tests):
        return Verdict("unknown", "the test did not run")
    failing = [t for t, status in buggy.tests.items() if status in k.FAILED]
    if not failing:
        return Verdict("likely", "no failing test")
    test = failing[0]
    if not alone or alone.tests.get(test) not in k.FAILED:
        return Verdict("unknown", "it fails only sometimes")
    ran = set().union(*[lines for path, lines in alone.executed.items() if same_file(file, path)], set())
    if not ran & counting_lines((project / file).read_text(encoding="utf-8", errors="replace"), function):
        return Verdict("likely", "it does not run your code")
    if new_api_failure(alone.failures.get(test, "")):
        return Verdict("likely", "your version lacks what it uses")
    if stand_ins(code):
        return Verdict("likely", f"stand-ins: {stand_ins(code)}")
    if fixed is None or test not in fixed.tests:
        return Verdict("reproduced", "no run on a fixed version")
    if fixed.tests[test] == "passed":
        return Verdict("proven", "fails here, passes on the fix")
    return Verdict("likely", "it fails on the fixed version too")


def run(case, venv, test, workaround=False):
    """The one test under coverage, in the week-one sandbox."""
    case = {**case, "extra_files": {**case.get("extra_files", {}), "test_bitecheck.py": str(test)}}
    work = k.workspace(case, workaround)
    env = k.environment(case, venv, work) | {"COVERAGE_FILE": str(work / "cov")}
    for step in case.get("prepare", []):
        r = k.sandbox(step, work / "src", env, 600)
        if r.returncode:
            return Run({}, {}, {}, "prepare failed: " + (r.stdout + r.stderr)[-500:])
    source = ",".join([".", *(p for p in case["path"] if p.startswith(".."))])  # and installed copies
    r = k.sandbox(["python", "-m", "coverage", "run", "--rcfile=/dev/null", f"--source={source}", "-m", "pytest",
                   "test_bitecheck.py", "-q", "-p", "no:cacheprovider", "-o", "addopts=",
                   "-o", "junit_family=xunit1", "-W", "default", f"--junitxml={work}/junit.xml"],
                  work / "src", env, 900)
    k.sandbox(["python", "-m", "coverage", "json", "--rcfile=/dev/null", "-o", f"{work}/cov.json"],
              work / "src", env, 300)
    found = Run({}, {}, {}, (r.stdout + r.stderr)[-1500:])
    report, coverage = work / "junit.xml", work / "cov.json"
    if report.is_file() and not report.is_symlink():
        for test_case in ET.parse(report).iter("testcase"):
            key = f"{test_case.get('classname')}::{test_case.get('name')}"
            kinds = {child.tag: child.text or "" for child in test_case}
            status = next((s for s, tag in (("failed", "failure"), ("error", "error"), ("skipped", "skipped"))
                           if tag in kinds), "passed")
            found.tests[key] = status
            if status in k.FAILED:
                found.failures[key] = kinds.get("failure", kinds.get("error", ""))
    if coverage.is_file() and not coverage.is_symlink():
        for path, data in json.loads(coverage.read_text())["files"].items():
            found.executed[path] = set(data["executed_lines"])
    return found


def environment_for(case, version):
    """The case's environment on another pandas release, or None if it cannot be built."""
    n = case["n"]
    side = next((s for s in ("bug", "fix") if case.get(s) == version), f"v{version}")
    venv = k.ROOT / "envs" / f"{n:02d}-{side}"
    if side.startswith("v") and not list(venv.glob("lib/python*/site-packages/pandas/__init__.py")):
        extra = {side: version} | {f"{key}_{side}": case[f"{key}_fix"]
                                   for key in ("python", "requires", "newer") if f"{key}_fix" in case}
        venv, error = k.build({**case, **extra}, side)
        if error:
            print(n, version, "did not build:", error[-300:], file=sys.stderr)
            return None
    r = k.sh("uv", "pip", "install", "--python", venv / "bin/python", "--only-binary", ":all:", "coverage")
    return venv if r.returncode == 0 else None


def note_for(case, gh, notes):
    """(release, text) of the first entry after the project's version that cites the issue."""
    for version in step4.releases(notes, case["bug"], case.get("fix", case["bug"])):
        for issues, text in step4.entries(notes, version):
            if gh in issues:
                return version, text
    return None


def task(case, suspect, source):
    python = "3.7" if case["python"].startswith("/") else case["python"]
    text = step3.TEMPLATE.format(
        bug=case["bug"], fix=suspect["version"], python=python, issue=suspect["gh"], note=suspect["note"],
        repo=case["repo"], files=f"## File `{suspect['file']}`\n```python\n{source}```\n\n")
    return text + EXTRA


def write_tasks(cases, suspects, tasks):
    for s in suspects:
        case = cases[s["case"]]
        home = tasks / f"{s['case']:02d}_{s['gh']}"
        home.mkdir(parents=True, exist_ok=True)
        path = k.ROOT / "repos" / f"{s['case']:02d}" / s["file"]
        assert path.resolve().is_relative_to(k.ROOT / "repos") and not path.is_symlink(), path
        (home / "task.md").write_text(task(case, s, path.read_text(encoding="utf-8", errors="replace")))
        print(s["case"], s["gh"], s["version"], (home / "task.md").stat().st_size, "bytes")


def prepare(notes, tasks):
    cases = {c["n"]: c for c in json.loads((HERE / "cases.json").read_text())}
    suspects = []
    for n, result in json.loads((HERE / "step4" / "results.json").read_text()).items():
        for answer in result["answers"]:
            where = answer["where"].split("/project/")[-1].removeprefix("project/")
            file, _, function = where.partition(":")
            function = next(iter(re.findall(r"[A-Za-z_][\w.]*", function)), "")
            found = note_for(cases[int(n)], int(answer["gh"]), notes)
            if found:
                suspects.append({"case": int(n), "gh": int(answer["gh"]), "file": file.strip(),
                                 "function": function, "version": found[0], "note": found[1]})
    OUT.mkdir(exist_ok=True)
    (OUT / "suspects.json").write_text(json.dumps(suspects, indent=1))
    write_tasks(cases, suspects, tasks)


def answers(transcripts, tasks, suspects):
    """(suspect, code, calls outside its folder) for each writer agent."""
    for calls, said, ids in step3.transcripts(transcripts):
        for s in suspects:
            home = (tasks / f"{s['case']:02d}_{s['gh']}").resolve()
            if any(name == "Read" and args.get("file_path") == str(home / "task.md") for name, args in calls):
                blocks = re.findall(r"```python\n(.*?)```", "\n".join(said), re.DOTALL)
                yield s, blocks[-1] if blocks else None, step4.outside(calls, home, ids)


def judge(case, suspect, test):
    code = test.read_text()
    bug_env = k.ROOT / "envs" / f"{case['n']:02d}-bug"
    if not bug_env.exists() or environment_for(case, case["bug"]) is None:
        return {"status": "unknown", "reason": "the project's environment did not build"}
    buggy, alone = run(case, bug_env, test), run(case, bug_env, test)
    fix_env = environment_for(case, suspect["version"])
    fixed = run(case, fix_env, test) if fix_env else None
    repo = k.ROOT / "repos" / f"{case['n']:02d}"
    verdict = decide(code, repo, suspect["file"], suspect["function"], buggy, alone, fixed)
    result = {"status": verdict.status, "reason": verdict.reason,
              "buggy": buggy.tests, "fixed": fixed.tests if fixed else None,
              "failure": next(iter(buggy.failures.values()), "")[-900:]}
    if not buggy.tests:
        result["log"] = buggy.log
    if case.get("workaround_files") and verdict.status in ("proven", "reproduced"):
        after = run(case, bug_env, test, workaround=True)
        result["green_with_developers_fix"] = any(after.tests.get(t) == "passed" for t in buggy.failures)
    return result


def grade(suspects_file, transcripts, tasks):
    cases = {c["n"]: c for c in json.loads((HERE / "cases.json").read_text())}
    clean = OUT / "clean.json"
    if clean.exists():
        cases |= {c["n"]: c for c in json.loads(clean.read_text())}
    suspects = json.loads(Path(suspects_file).read_text())
    path = OUT / f"results_{Path(suspects_file).stem}.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    for s, code, outside in answers(Path(transcripts), Path(tasks), suspects):
        key = f"{s['case']:02d}_{s['gh']}"
        if key in results:
            continue
        test = OUT / f"{key}_test.py"
        result = {"repo": cases[s["case"]]["repo"], "case": s["case"], "gh": s["gh"], "outside": outside}
        if code is None:
            result |= {"status": "likely", "reason": "no test written"}
        else:
            test.write_text(code)
            result |= judge(cases[s["case"]], s, test)
        results[key] = result
        path.write_text(json.dumps(results, indent=1))
        print(key, result["status"], "|", result["reason"], "| green:", result.get("green_with_developers_fix"),
              "| outside:", outside, flush=True)


def main(command, *args):
    if command == "prepare":
        return prepare(Path(args[0]), Path(args[1]))
    return grade(*args)


if __name__ == "__main__":
    main(*sys.argv[1:])
