"""BiteCheck week-one kill test: rebuild old projects and run their own tests on buggy and fixed pandas.

Run as root in a throwaway container. Usage: python3 killtest.py [case numbers]
Untrusted project code only ever runs through sandbox(): no network, no environment, not root.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from packaging.requirements import Requirement

HERE = Path(__file__).parent
ROOT = Path("/srv/kill")  # root-owned: clones, Pythons, environments
RUNS = Path("/home/sandbox/runs")  # the only place project code may write
FAILED = {"failed", "error"}


def caught(bug_before, fix_before, bug_after):
    """Tests that fail on buggy pandas, pass with the developer's workaround, and pass on fixed pandas."""
    return sorted(
        t for t, status in bug_before.items()
        if status in FAILED and bug_after.get(t) == "passed"
        and (fix_before is None or fix_before.get(t) == "passed")
    )


def usable(run):
    """A whole suite with no pass means the old code cannot start there, so the run says nothing."""
    return run if run and "passed" in run.values() else None


def sh(*argv, **kw):
    return subprocess.run([str(a) for a in argv], check=False, capture_output=True, text=True,
                          errors="replace", **kw)  # callers read returncode


def sandbox(argv, cwd, env, seconds):
    inner = ('mount -t tmpfs tmpfs /tmp && exec setpriv --reuid=sandbox --regid=sandbox '
             '--clear-groups --no-new-privs env -i "$@"')
    return sh("unshare", "--net", "--pid", "--fork", "--kill-child", "--mount-proc", "--mount",
              "sh", "-c", inner, "sh", *[f"{k}={v}" for k, v in env.items()],
              "prlimit", f"--as={12 << 30}", "timeout", "-k", "10", seconds, *argv, cwd=cwd)


def checkout(case):
    repo = ROOT / "repos" / f"{case['n']:02d}"
    if not repo.exists():
        sh("git", "clone", "-q", "--filter=blob:none", "--no-checkout",
           f"https://github.com/{case['repo']}.git", repo).check_returncode()
    sh("git", "-C", repo, "checkout", "-q", "-f", case["sha"] + "^").check_returncode()
    return repo


def build(case, side):
    venv = ROOT / "envs" / f"{case['n']:02d}-{side}"
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(ROOT / "python"), "UV_LINK_MODE": "copy"}
    python = case.get(f"python_{side}", case["python"])
    managed = [] if python.startswith("/") else ["--managed-python"]  # uv has no 3.7: pass a path
    r = sh("uv", "venv", "--clear", *managed, "--python", python, venv, env=env)
    if r.returncode:
        return venv, r.stderr[-600:]
    specs, built = list(case.get("from_source", [])), {}
    for _ in range(12):  # each round builds the source-only packages uv just asked for
        for spec in specs:
            name = Requirement(spec).name.lower()
            if name not in built:
                error, version = from_source(spec, case, python)
                if error:
                    return venv, error
                built[name] = version
        # a locally built wheel has no upload date, so it is pinned and let past the date cutoff
        newer = [f"{p}=2027-01-01" for p in ["pandas", *built, *case.get(f"newer_{side}", [])]]
        # pandas 0.23 has metadata uv rejects, so that wheel is unzipped into place instead
        pandas = [] if case.get("unpack_pandas") else [f"pandas=={case[side]}"]
        r = sh("uv", "pip", "install", "--python", venv / "bin/python", "--only-binary", ":all:",
               "--find-links", ROOT / "wheels", "--exclude-newer", case["date"] + "T23:59:59Z",
               *[x for p in newer for x in ("--exclude-newer-package", p)], *pandas,
               *[f"{n}=={v}" for n, v in built.items()], *case["requires"],
               *case.get(f"requires_{side}", []), env=env)
        wanted = [n for n in re.findall(r"Wheels are required for `([^`]+)`", r.stderr) if n not in built]
        if r.returncode == 0 or not wanted:
            break
        limits = {Requirement(r).name.lower(): r for r in [*case["requires"], *case.get(f"requires_{side}", [])]}
        specs += dict.fromkeys(limits.get(n, n) for n in wanted)
    if r.returncode:
        return venv, r.stderr[-900:]
    if not pandas:
        wheel = download("pandas", case[side], lambda f: f["filename"].endswith(case["unpack_pandas"]))
        site = next((venv / "lib").glob("python*/site-packages"))
        zipfile.ZipFile(wheel).extractall(site)
    return venv, None


def download(name, version, wanted):
    """Fetch one file of a PyPI release and check its hash. Downloading runs none of it."""
    info = json.loads(sh("curl", "-sSf", "-m", "90", f"https://pypi.org/pypi/{name}/json").stdout)
    file = next(f for f in info["releases"][version] if wanted(f))
    path = ROOT / "sdists" / file["filename"]
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        sh("curl", "-sSf", "-m", "600", "-o", path, file["url"]).check_returncode()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == file["digests"]["sha256"], path.name
    return path


def from_source(spec, case, python):
    """Some old packages ship only source. Building runs their code, so build in the sandbox, offline."""
    limit = Requirement(spec)
    name = limit.name
    info = json.loads(sh("curl", "-sSf", "-m", "90", f"https://pypi.org/pypi/{name}/json").stdout)
    released = [(f["upload_time"], version) for version, files in info["releases"].items() for f in files
                if f["packagetype"] == "sdist" and not f["yanked"] and f["upload_time"][:10] <= case["date"]
                and re.fullmatch(r"[\d.]+(\.post\d+)?", version) and limit.specifier.contains(version)]
    if not released:
        return f"no source release of {spec} before {case['date']}", None
    version = max(released)[1]
    sdist = download(name, version, lambda f: f["packagetype"] == "sdist")

    builder = ROOT / "envs" / f"{case['n']:02d}-builder-{Path(python).parts[-1]}"  # one per Python
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(ROOT / "python"), "UV_LINK_MODE": "copy"}
    managed = [] if python.startswith("/") else ["--managed-python"]
    if not builder.exists():
        sh("uv", "venv", *managed, "--python", python, builder, env=env).check_returncode()
        r = sh("uv", "pip", "install", "--python", builder / "bin/python", "--only-binary", ":all:",
               "--exclude-newer", case["date"] + "T23:59:59Z", "pip", "setuptools<70", "wheel",
               "cython<3", *case.get("build_requires", []), env=env)
        if r.returncode:
            return "build tools: " + r.stderr[-600:], None
    work = Path(tempfile.mkdtemp(dir=RUNS))
    shutil.copy(sdist, work / sdist.name)
    sh("chown", "-R", "sandbox:sandbox", work).check_returncode()
    r = sandbox([builder / "bin/python", "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                 "--no-cache-dir", "-w", "out", "./" + sdist.name], work,
                {"HOME": work, "PATH": f"{builder}/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}, 1200)
    wheels = [w for w in (work / "out").glob("*.whl") if w.is_file() and not w.is_symlink()]
    if not wheels:
        return f"building {spec} failed: " + (r.stdout + r.stderr)[-700:], None
    (ROOT / "wheels").mkdir(exist_ok=True)
    shutil.copy(wheels[0], ROOT / "wheels" / wheels[0].name)
    return None, version


def workspace(case, workaround):
    """A fresh copy of the project before the workaround, optionally with the workaround's library files."""
    work = Path(tempfile.mkdtemp(dir=RUNS))
    repo = ROOT / "repos" / f"{case['n']:02d}"
    shutil.copytree(repo, work / "src", symlinks=True, ignore=shutil.ignore_patterns(".git"))
    for name, source in case.get("extra_files", {}).items():
        shutil.copy(source, work / "src" / name)
    if workaround:
        for name in case["workaround_files"]:
            target = work / "src" / name
            # Written as root, so never follow a symlink out of the copy.
            assert target.resolve().is_relative_to((work / "src").resolve()) and not target.is_symlink(), name
            blob = subprocess.run(["git", "-C", str(repo), "show", f"{case['sha']}:{name}"],
                                  capture_output=True, check=True)
            target.write_bytes(blob.stdout)
    sh("chown", "-R", "-h", "sandbox:sandbox", work).check_returncode()
    return work


def environment(case, venv, work):
    return {"HOME": work, "PATH": f"{venv}/bin:/usr/bin:/bin", "MPLBACKEND": "Agg", "LANG": "C.UTF-8",
            "PYTHONPATH": ":".join(str(work / "src" / p) for p in case["path"]),
            "SETUPTOOLS_SCM_PRETEND_VERSION": "99.0", **case.get("env", {})}


def reproduces(case, venv):
    """Does the pandas bug itself show in this environment? Without this the test results mean nothing."""
    work = Path(tempfile.mkdtemp(dir=RUNS))
    sh("chown", "-R", "sandbox:sandbox", work)
    env = {"HOME": work, "PATH": f"{venv}/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    probe = "import pandas as pd, numpy as np\nprint('pandas', pd.__version__)\n" + case["repro"]
    r = sandbox(["python", "-c", probe], work, env, 120)
    return {"bug": r.returncode != 0, "said": (r.stdout + r.stderr).strip().splitlines()[-1][:200]}


def changed_lines(case):
    """First lines of the old statements that the workaround replaced or inserted after."""
    repo = ROOT / "repos" / f"{case['n']:02d}"
    lines = {}
    for name in case["workaround_files"]:
        diff = sh("git", "-C", repo, "diff", "-U0", case["sha"] + "^", case["sha"], "--", name).stdout
        touched = {int(start) + i for start, size in re.findall(r"^@@ -(\d+)(?:,(\d+))?", diff, re.MULTILINE)
                   for i in range(max(int(size or 1), 1))}
        source = sh("git", "-C", repo, "show", f"{case['sha']}^:{name}").stdout
        spans = [(node.lineno, node.end_lineno) for node in ast.walk(ast.parse(source))
                 if isinstance(node, (ast.stmt, ast.excepthandler))]
        text = source.split("\n")
        lines[name] = {min((end - start, start) for start, end in spans if start <= line <= end)[1]
                       for line in touched
                       if line <= len(text) and text[line - 1].strip() and not text[line - 1].lstrip().startswith("#")
                       and any(start <= line <= end for start, end in spans)}
    return lines


def covered(case, venv):
    """Run the old tests on buggy pandas under coverage: how many of the changed lines ran?"""
    r = sh("uv", "pip", "install", "--python", venv / "bin/python", "--only-binary", ":all:", "coverage")
    if r.returncode:
        return "coverage did not install"
    work = workspace(case, False)
    env = environment(case, venv, work) | {"COVERAGE_FILE": str(work / "cov")}
    for step in case.get("prepare", []):
        sandbox(step, work / "src", env, 600)
    include = ",".join("*/" + "/".join(Path(n).parts[-2:]) for n in case["workaround_files"])
    sandbox(["python", "-m", "coverage", "run", f"--include={include}", "-m", "pytest", *case["tests"],
             "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors", *case.get("coverage_args", [])],
            work / "src", env, 1500)
    sandbox(["python", "-m", "coverage", "json", "-o", f"{work}/cov.json"], work / "src", env, 120)
    report = work / "cov.json"
    if not report.is_file() or report.is_symlink():
        return "no coverage report"
    files = json.loads(report.read_text())["files"]
    ran = total = 0
    for name, lines in changed_lines(case).items():
        suffix = "/".join(Path(name).parts[-2:])
        hit, missed = set(), set()
        for path, data in files.items():
            if path.endswith(suffix):
                hit |= set(data["executed_lines"])
                missed |= set(data["missing_lines"])
        if not hit | missed:
            return f"none: no test ever imported {name}"
        executable = lines & (hit | missed)  # comments and blank lines cannot run
        ran, total = ran + len(executable & hit), total + len(executable)
    return f"{ran} of {total}"


def run_tests(case, venv, workaround):
    work = workspace(case, workaround)
    env = environment(case, venv, work)
    for step in case.get("prepare", []):
        r = sandbox(step, work / "src", env, 600)
        if r.returncode:
            return {}, "prepare failed: " + (r.stdout + r.stderr)[-500:]
    r = sandbox(["python", "-m", "pytest", *case["tests"], "-q", "-p", "no:cacheprovider",
                 "--continue-on-collection-errors", "-o", "junit_family=xunit1",
                 f"--junitxml={work}/junit.xml", *case.get("pytest_args", [])], work / "src", env, 1200)
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-12:])
    if not (work / "junit.xml").is_file() or (work / "junit.xml").is_symlink():
        return {}, f"no test report (exit {r.returncode}): {tail}"
    results = {}
    for test in ET.parse(work / "junit.xml").iter("testcase"):
        kinds = {child.tag for child in test}
        status = ("failed" if "failure" in kinds else "error" if "error" in kinds
                  else "skipped" if "skipped" in kinds else "passed")
        key = f"{test.get('classname')}::{test.get('name')}"
        if results.get(key) not in FAILED:
            results[key] = status
    return results, tail


def count(results):
    return {s: list(results.values()).count(s) for s in ("passed", "failed", "error", "skipped")}


def evaluate(case):
    out = {"repo": case["repo"], "issue": case["issue"], "date": case["date"]}
    if case.get("not_attempted"):
        return {**out, "not_attempted": case["not_attempted"]}
    checkout(case)
    venvs = {}
    for side in ("bug", "fix"):
        venvs[side], error = build(case, side)
        if error:
            out[f"{side}_build_error"] = error
        else:
            out[f"{side}_repro"] = reproduces(case, venvs[side])
    if "bug_build_error" in out:
        return out
    fixed_ok = "fix_build_error" not in out
    runs = {"bug_before": run_tests(case, venvs["bug"], False),
            "bug_after": run_tests(case, venvs["bug"], True)}
    if fixed_ok:
        runs["fix_before"] = run_tests(case, venvs["fix"], False)
    for name, (results, tail) in runs.items():
        out[name] = count(results) | {"tail": tail}
    found = caught(runs["bug_before"][0], usable(runs["fix_before"][0]) if fixed_ok else None,
                   runs["bug_after"][0])
    if found:  # rerun to drop flaky tests
        again = caught(run_tests(case, venvs["bug"], False)[0],
                       usable(run_tests(case, venvs["fix"], False)[0]) if fixed_ok else None,
                       run_tests(case, venvs["bug"], True)[0])
        found = sorted(set(found) & set(again))
    out["caught"] = found
    out["changed_lines_run"] = covered(case, venvs["bug"])
    return out


if __name__ == "__main__":
    RUNS.mkdir(exist_ok=True)
    (ROOT / "wheels").mkdir(parents=True, exist_ok=True)
    cases = json.loads((HERE / "cases.json").read_text())
    (HERE / "results").mkdir(exist_ok=True)  # one file per case, so cases can run side by side
    for case in cases:
        if sys.argv[1:] and str(case["n"]) not in sys.argv[1:]:
            continue
        result = evaluate(case)
        (HERE / "results" / f"{case['n']:02d}.json").write_text(json.dumps(result, indent=1))
        short = {k: ({x: y for x, y in v.items() if x != "tail"} if isinstance(v, dict) else v)
                 for k, v in result.items()}
        print(case["n"], json.dumps(short)[:900], flush=True)
