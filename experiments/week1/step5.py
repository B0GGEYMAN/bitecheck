"""Kill tests for the later weeks that need no model. Rules: RULES-weeks-2-14.md.

T2 function-matching baseline, T5 retrieval, T9 upgrade safety, T10 today's pylife.
T1 case supply.
Usage (as root, after week one): python3 step5.py rank NOTES_DIR | upgrade | pylife | pool
"""
import ast
import json
import math
import re
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from packaging.version import Version

import killtest as k
import step4

HERE = Path(__file__).parent
CASES = step4.CASES
OUT = HERE / "step5"
UNRELEASED = Version("3.2.0")
API = """
import pandas as pd
objects = [pd, pd.DataFrame, pd.Series, pd.Index, pd.DatetimeIndex, pd.Timestamp,
           pd.core.groupby.DataFrameGroupBy, pd.core.strings.accessor.StringMethods]
print(" ".join(sorted({n for o in objects for n in dir(o) if not n.startswith("_")})))
"""


def used_names(root, api):
    """pandas API names the project's own (non-test) code mentions as a call or attribute."""
    names = set()
    for path in root.rglob("*.py"):
        parts = path.relative_to(root).parts
        if path.is_symlink() or not path.is_file() or {"test", "tests"} & set(parts) or parts[-1].startswith("test_"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                names.add(node.func.id)
    return names & api


def raw_entries(notes, version):
    """Like step4.entries, but keeping the markup, which marks what is code."""
    blocks, block = [], []
    for line in (notes / f"v{version}.rst").read_text(encoding="utf-8").split("\n") + [""]:
        if block and (not line.strip() or line.startswith("- ")):
            blocks.append(" ".join(block))
            block = []
        if line.strip():
            block.append(line.strip())
    for text in blocks:
        issues = {int(n) for cited in re.findall(r":issue:`([^`]+)`", text) for n in re.findall(r"\d+", cited)}
        if issues:
            yield issues, text


def code_names(text):
    """Last dotted part of every backticked span: `DataFrame.sum()` gives sum."""
    spans = re.findall(r"`+~?([^`<]+?)`+", text)
    return {s.split("(")[0].strip().split(".")[-1] for s in spans}


def tokens(text):
    return re.findall(r"[a-z_][a-z0-9_]*", text.lower())


def bm25(docs, query, k1=1.5, b=0.75):
    """One score per document for a set of query words."""
    counts = [Counter(d) for d in docs]
    average = sum(map(len, docs)) / len(docs)
    found = {q: sum(q in c for c in counts) for q in query}
    weight = {q: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for q, n in found.items()}
    return [sum(weight[q] * c[q] * (k1 + 1) / (c[q] + k1 * (1 - b + b * len(d) / average)) for q in query if c[q])
            for c, d in zip(counts, docs, strict=True)]


def api_names():
    work = Path(tempfile.mkdtemp(dir=k.RUNS))
    k.sh("chown", "-R", "sandbox:sandbox", work).check_returncode()
    env = {"HOME": work, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    r = k.sandbox([k.ROOT / "envs" / "02-bug" / "bin/python", "-I", "-c", API], work, env, 120)
    r.check_returncode()
    return set(r.stdout.split())


def rank(cases, notes):
    api, result = api_names(), {}
    released = sorted(Version(m[1]) for m in (re.fullmatch(r"v(\d+\.\d+\.\d+)\.rst", p.name)
                      for p in notes.glob("v*.rst")) if m)
    for n in CASES:
        case = cases[n]
        names = used_names(k.ROOT / "repos" / f"{n:02d}", api)
        right = step4.pool(case, notes)[2]

        window = [e for v in step4.releases(notes, case["bug"], case["fix"]) for e in raw_entries(notes, v)]
        hits = [issues for issues, text in window if code_names(text) & names]

        later = [str(v) for v in released if Version(case["bug"]) < v < UNRELEASED]
        everything = [e for v in later for e in raw_entries(notes, v)]
        scores = bm25([tokens(text) for _, text in everything], {x.lower() for x in names})
        best = max((s for s, (issues, _) in zip(scores, everything, strict=True) if issues & right), default=0)
        # ties counted against us; a score of 0 means keyword search never surfaces it
        place = sum(s >= best for s in scores) if best > 0 else None

        result[n] = {"repo": case["repo"], "pandas_names_used": len(names),
                     "T2": {"window_entries": len(window), "matched": len(hits),
                            "has_developers_bug": any(issues & right for issues in hits)},
                     "T5": {"entries_after_version": len(everything), "rank_of_developers_bug": place}}
    return result


def passed(case, side):
    env = k.ROOT / "envs" / f"{case['n']:02d}-{side}"
    return {t for t, s in k.run_tests(case, env, False)[0].items() if s == "passed"}


def upgrade(cases):
    result = {}
    for n in CASES:
        case = cases[n]
        before, after = passed(case, "bug"), passed(case, "fix")
        broke = before - after
        if broke:  # rerun to drop flaky tests
            broke &= passed(case, "bug") - passed(case, "fix")
        result[n] = {"repo": case["repo"], "passed_on_old": len(before), "broken_by_upgrade": sorted(broke)}
        print(n, len(before), "passed;", len(broke), "broken", flush=True)
    return result


def pylife(cases):
    repo = k.ROOT / "repos" / "22"
    if not repo.exists():
        url = "https://github.com/boschresearch/pylife.git"
        k.sh("git", "clone", "-q", "--depth", "1", url, repo).check_returncode()
    head = k.sh("git", "-C", repo, "log", "-1", "--format=%H %cs").stdout.strip()
    name = "test_bitecheck_pylife.py"
    test = str(HERE / "step4" / "02_other_bite_test.py")
    case = {**cases[2], "n": 22, "tests": [name], "extra_files": {name: test}}
    result = {"head": head}
    for side in ("bug", "fix"):
        results, tail = k.run_tests(case, k.ROOT / "envs" / f"02-{side}", False)
        result[f"pandas_{cases[2][side]}"] = {"counts": k.count(results), "tail": tail[-600:]}
    return result


QUERIES = ("pandas workaround", "workaround pandas bug", "workaround pandas issue", '"pandas-dev/pandas" workaround')
ISSUE = re.compile(r"(pandas-dev/pandas(#|/issues/)|pandas[^\n]{0,40}?(#|\bGH[- #]*|issues?/))\d{4,6}", re.IGNORECASE)
DEPENDENCIES = re.compile(r"(requirements[^/]*\.txt|pyproject\.toml|setup\.py|setup\.cfg|environment\.yml|Pipfile)")


def wanted(message, author_type, login):
    """A human commit whose message says it works around something in pandas."""
    bot = author_type == "Bot" or login.endswith("[bot]") or re.match(r"(bump|build\(deps)", message, re.IGNORECASE)
    return not bot and bool(re.search("pandas", message, re.IGNORECASE)
                            and re.search(r"work(ed|ing|s)?[- ]?around", message, re.IGNORECASE))


def is_test(path):
    parts = path.lower().split("/")
    return bool({"test", "tests", "testing"} & set(parts[:-1])) or parts[-1].startswith("test_") or parts[-1] == "conftest.py"


def library_code(path):
    skip = {"docs", "doc", "examples", "notebooks", "benchmarks", "scripts"}
    return (path.endswith(".py") and not is_test(path) and not skip & set(path.split("/")[:-1])
            and path.rsplit("/", 1)[-1] != "setup.py")


def search():
    """One qualifying commit per project: repo -> (sha, message names a pandas issue)."""
    found = {}
    for query in QUERIES:
        for page in range(1, 11):
            r = k.sh("gh", "api", "-X", "GET", "search/commits", "-f", f"q={query}", "-f", "per_page=100",
                     "-f", f"page={page}")
            time.sleep(2.5)  # search allows 30 calls a minute
            if r.returncode:
                print("search stopped:", r.stderr[-200:], file=sys.stderr)
                break
            for item in json.loads(r.stdout)["items"]:
                repo, author = item["repository"], item.get("author") or {}
                name, message = repo["full_name"], item["commit"]["message"]
                if repo["fork"] or name == "pandas-dev/pandas" or len(item["parents"]) != 1:
                    continue
                if wanted(message, author.get("type", ""), author.get("login", "")):
                    cites = bool(ISSUE.search(message))
                    if name not in found or cites and not found[name][1]:
                        found[name] = (item["sha"], cites)
    return found


def passes(repo, sha):
    """Why the commit cannot be a case, or None. Fetches history and trees; runs nothing from it."""
    with tempfile.TemporaryDirectory() as d:
        def git(*argv):
            return k.sh("timeout", "90", "git", "-C", d, *argv)

        git("init", "-q")
        git("remote", "add", "origin", f"https://github.com/{repo}.git")
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        if git("fetch", "-q", "--depth", "2", "--filter=blob:none", "origin", sha).returncode:
            return "fetch failed"
        changed = git("diff", "--name-only", "--no-renames", "--diff-filter=M", f"{sha}^", sha).stdout.split("\n")
        if not any(map(library_code, changed)):
            return "no library file changed"
        files = git("ls-tree", "-r", "--name-only", f"{sha}^").stdout.split("\n")
        if not any(f.endswith(".py") and is_test(f) for f in files):
            return "no tests"
        listed = [f for f in files if f.count("/") <= 1 and DEPENDENCIES.fullmatch(f.rsplit("/", 1)[-1])]
        if not any("pandas" in git("cat-file", "-p", f"{sha}^:{f}").stdout.lower() for f in listed[:8]):
            return "pandas is not a dependency"
    return None


def pool(cases):
    found = search()
    order = sorted(found, key=lambda name: (not found[name][1], name))  # issue-citing commits first
    order = order[:400]
    with ThreadPoolExecutor(8) as workers:
        reasons = dict(zip(order, workers.map(lambda name: passes(name, found[name][0]), order), strict=True))
    good = [name for name in order if reasons[name] is None]
    return {"projects_found": len(found), "projects_citing_an_issue": sum(c for _, c in found.values()),
            "checked": len(order), "passed_filter": len(good),
            "passed_and_citing_an_issue": sum(found[name][1] for name in good),
            "rejected": dict(Counter(r for r in reasons.values() if r)),
            "cases": {name: {"sha": found[name][0], "cites_issue": found[name][1]} for name in good}}


def main(command, *args):
    cases = {c["n"]: c for c in json.loads((HERE / "cases.json").read_text())}
    if command == "rank":
        result = rank(cases, Path(args[0]))
    else:
        result = {"upgrade": upgrade, "pylife": pylife, "pool": pool}[command](cases)
    OUT.mkdir(exist_ok=True)
    (OUT / f"{command}.json").write_text(json.dumps(result, indent=1))
    short = {key: value for key, value in result.items() if key != "cases"}
    print("written" if command == "upgrade" else json.dumps(short, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
