"""Kill test T4: the whole chain on projects with no known bug. Rules: RULES-weeks-2-14.md.

Usage (as root): python3 step7.py pick                          choose and build 5 projects
                 python3 step7.py finder NOTES_DIR TASK_DIR     one Finder task per project
                 python3 step7.py suspects NOTES_DIR TRANSCRIPT_DIR TASK_DIR WRITER_DIR
Then step6.py grade step7/suspects_clean.json ... grades the writers' tests.
"""
import json
import re
import shutil
import sys
from pathlib import Path

import tomllib
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

import killtest as k
import step3
import step4
import step6

HERE = Path(__file__).parent
OUT = HERE / "step7"
PANDAS = "2.1.4"
HEAVY = {"torch", "tensorflow", "pyspark"}
FIRST = 31  # repo numbers, clear of week one's


def requirements(root):
    """Name -> requirement text from requirements.txt and pyproject. Options and URLs are dropped."""
    lines = []
    listed = root / "requirements.txt"
    if listed.is_file() and not listed.is_symlink():
        lines += listed.read_text(encoding="utf-8", errors="replace").split("\n")
    project = root / "pyproject.toml"
    python = ""
    if project.is_file() and not project.is_symlink():
        try:
            table = tomllib.loads(project.read_text(encoding="utf-8", errors="replace")).get("project", {})
        except tomllib.TOMLDecodeError:
            table = {}
        lines += table.get("dependencies", [])
        python = table.get("requires-python", "")
    found = {}
    for line in lines:
        try:
            parsed = Requirement(line.split("#")[0].strip())
        except InvalidRequirement:
            continue
        if not parsed.url and (not parsed.marker or parsed.marker.evaluate({"python_version": "3.11"})):
            found.setdefault(parsed.name.lower(), parsed)
    return found, python


def pandas_modules(root):
    """Non-test source files that import pandas."""
    found = []
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).parts
        if path.is_symlink() or not path.is_file() or {"test", "tests", "docs", "examples"} & set(parts[:-1]):
            continue
        if re.search(r"^\s*(import pandas|from pandas)", path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE):
            found.append(path.relative_to(root))
    return found


def recipe(root):
    """(case settings, None) for a project that fits the rule, or (None, why not)."""
    deps, python = requirements(root)
    if "pandas" not in deps:
        return None, "no pandas in requirements"
    if HEAVY & set(deps) or len(deps) > 30:
        return None, "too heavy"
    pinned = [s.version for s in deps["pandas"].specifier if s.operator == "=="]
    version = pinned[0] if pinned else PANDAS
    if not re.fullmatch(r"[12]\.\d+\.\d+", version) or Version(version) < Version("1.5.0"):
        return None, f"pandas {version} is outside what this test builds"
    if not pinned and version not in deps["pandas"].specifier:
        return None, f"does not allow pandas {PANDAS}"
    if python and "3.11" not in SpecifierSet(python):
        return None, "does not allow Python 3.11"
    if not any(p.name.startswith("test_") and not p.is_symlink() for p in root.rglob("test_*.py")):
        return None, "no tests"
    if len(pandas_modules(root)) < 5:
        return None, "fewer than 5 files use pandas"
    requires = [str(r) for name, r in deps.items() if name != "pandas"] + ["numpy<2", "pytest", "coverage"]
    path = ["src", "."] if (root / "src").is_dir() else ["."]
    return {"python": "3.11", "bug": version, "requires": requires, "path": path, "date": "2026-12-20"}, None


def imports(case, venv):
    """Can at least one of the pandas modules be imported? A test could not call the project otherwise."""
    work = k.workspace(case, False)
    env = k.environment(case, venv, work)
    for module in pandas_modules(k.ROOT / "repos" / f"{case['n']:02d}")[:12]:
        parts = module.with_suffix("").parts
        name = ".".join(parts[1:] if parts[0] == "src" else parts).removesuffix(".__init__")
        if (all(p.isidentifier() for p in name.split("."))
                and k.sandbox(["python", "-c", f"import {name}"], work / "src", env, 120).returncode == 0):
            return True
    return False


def pick():
    used = {c["repo"].lower() for c in json.loads((HERE / "cases.json").read_text())}
    names = []
    for page in (1, 2, 3):
        r = k.sh("gh", "api", "-X", "GET", "search/repositories", "-f",
                 "q=pandas language:python stars:30..1000 pushed:>2025-01-01", "-f", "sort=stars",
                 "-f", "per_page=100", "-f", f"page={page}")
        r.check_returncode()
        names += [i["full_name"] for i in json.loads(r.stdout)["items"] if not i["fork"]]
    chosen, skipped, n = [], {}, FIRST
    for name in names:
        if len(chosen) == 5:
            break
        if name.lower() in used:
            continue
        repo = k.ROOT / "repos" / f"{n:02d}"
        shutil.rmtree(repo, ignore_errors=True)
        r = k.sh("timeout", "120", "git", "clone", "-q", "--depth", "1", f"https://github.com/{name}.git", repo)
        if r.returncode:
            skipped[name] = "clone failed"
            continue
        settings, why = recipe(repo)
        if settings is None:
            skipped[name] = why
            continue
        sha = k.sh("git", "-C", repo, "rev-parse", "HEAD").stdout.strip()
        case = {"n": n, "repo": name, "sha": sha, **settings}
        venv, error = k.build(case, "bug")
        if error:
            skipped[name] = "did not build: " + error[-300:]
        elif not imports(case, venv):
            skipped[name] = "pandas modules do not import"
        else:
            chosen.append(case)
            print("chosen", n, name, case["bug"], flush=True)
            n += 1
            continue
        shutil.rmtree(k.ROOT / "envs" / f"{n:02d}-bug", ignore_errors=True)
    OUT.mkdir(exist_ok=True)
    step6.OUT.mkdir(exist_ok=True)
    (step6.OUT / "clean.json").write_text(json.dumps(chosen, indent=1))
    (OUT / "skipped.json").write_text(json.dumps(skipped, indent=1))
    print(len(chosen), "chosen,", len(skipped), "skipped")


def clean_cases():
    return json.loads((step6.OUT / "clean.json").read_text())


def window(notes, version):
    named = (re.fullmatch(r"v(\d+\.\d+\.\d+)\.rst", p.name) for p in notes.glob("v*.rst"))
    later = sorted(v for v in (Version(m[1]) for m in named if m) if v > Version(version))
    last = next(v for v in later if v.micro == 0)
    return [str(v) for v in later if v <= last]


def finder(notes, tasks):
    for case in clean_cases():
        home = (tasks / f"{case['n']:02d}").resolve()
        project = home / "project"
        shutil.copytree(k.ROOT / "repos" / f"{case['n']:02d}", project, symlinks=True,
                        ignore=shutil.ignore_patterns(".git"))
        for path in project.rglob("*"):
            if path.is_symlink():  # a link in a downloaded project could point anywhere
                path.unlink()
        versions = window(notes, case["bug"])
        lines = [f"[{v}] {text}" for v in versions for _, text in step4.entries(notes, v)]
        (home / "changes.txt").write_text("".join(line + "\n" for line in lines))
        (home / "task.md").write_text(step4.TASK.format(home=home, bug=case["bug"], first=versions[0],
                                                        last=versions[-1]))
        print(case["n"], case["repo"], f"pandas {case['bug']} -> {versions[-1]}: {len(lines)} entries")


def suspects(notes, transcripts, tasks, writers):
    found, finders = [], {}
    cases = {c["n"]: c for c in clean_cases()}
    for calls, said, ids in step3.transcripts(transcripts):
        for n, case in cases.items():
            home = (tasks / f"{n:02d}").resolve()
            if not any(name == "Read" and args.get("file_path") == str(home / "task.md") for name, args in calls):
                continue
            blocks = re.findall(r"```json\n(.*?)```", "\n".join(said), re.DOTALL)
            answers = json.loads(blocks[-1])[:5] if blocks else None
            finders[n] = {"repo": case["repo"], "answered": answers is not None, "answers": answers,
                          "outside": step4.outside(calls, home, ids), "tool_calls": len(calls)}
    for n, result in sorted(finders.items()):
        case = cases[n]
        for answer in result["answers"] or []:
            where = str(answer.get("where", "")).split("/project/")[-1].removeprefix("project/")
            file, _, function = where.partition(":")
            number = re.search(r"\d+", str(answer.get("gh")))
            path = k.ROOT / "repos" / f"{n:02d}" / file.strip()
            entry = next(((v, text) for v in window(notes, case["bug"])
                          for issues, text in step4.entries(notes, v) if number and int(number[0]) in issues), None)
            if entry and path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(k.ROOT / "repos"):
                function = next(iter(re.findall(r"[A-Za-z_][\w.]*", function)), "")
                found.append({"case": n, "gh": int(number[0]), "file": file.strip(), "function": function,
                              "version": entry[0], "note": entry[1], "why": answer.get("why", "")})
    OUT.mkdir(exist_ok=True)
    (OUT / "finder.json").write_text(json.dumps(finders, indent=1))
    (OUT / "suspects_clean.json").write_text(json.dumps(found, indent=1))
    step6.write_tasks(cases, found, writers)
    print(len(found), "suspects from", len(finders), "finders")


def main(command, *args):
    if command == "pick":
        return pick()
    if command == "finder":
        return finder(Path(args[0]), Path(args[1]))
    return suspects(*map(Path, args))


if __name__ == "__main__":
    main(*sys.argv[1:])
