import contextlib
import subprocess
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

from bitecheck.cases import candidates, changed_lines, check, checkout, load, sealed

CASES = Path(__file__).resolve().parent.parent / "cases"


def test_sealed_split_is_stable():
    names = [f"org/repo{i}" for i in range(1000)]
    got = [sealed(name) for name in names]
    assert got == [sealed(name) for name in names] and 250 < sum(got) < 350


def test_week_one_cases_load():
    found = load(CASES)
    assert {"02", "03", "05", "08", "11", "13"} <= {case.id for case in found}
    assert all(case.proof.exists() and case.recipe.pandas == case.bug for case in found)


def commit(repo):
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", repo, *args], check=True)
    head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return head.stdout.strip()


def test_changed_lines_and_no_write_through_a_link(tmp_path):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    outside.write_text("untouched")
    subprocess.run(["git", "init", "-q", repo], check=True)
    (repo / "a.py").write_text("def f():\n    x = [\n        1]\n    return x\n")
    (repo / "link.py").symlink_to(outside)
    commit(repo)
    (repo / "a.py").write_text("def f():\n    x = [\n        2]\n    return x\n")
    (repo / "link.py").unlink()
    (repo / "link.py").write_text("changed")
    sha = commit(repo)
    assert changed_lines(repo, sha, "a.py") == {2}  # the statement's first line

    case = replace(load(CASES)[0], sha=sha, workaround_files=("link.py",))
    with pytest.raises(ValueError, match="leads out"):
        checkout(case, repo, with_workaround=True)
    assert outside.read_text() == "untouched"


@pytest.mark.docker
@pytest.mark.network
@pytest.mark.parametrize("case", load(CASES), ids=lambda case: case.id)
def test_case_is_sound(case, tmp_path):
    assert check(case, tmp_path) == []


def test_candidates_keep_one_commit_per_project_that_has_tests(tmp_path):
    def item(repo, sha="s", fork=False):
        return {"sha": sha, "repository": {"full_name": repo, "fork": fork}}

    def get(path, cache):
        if path.startswith("search"):
            return {"items": [item("a/a"), item("a/a", "t"), item("f/f", fork=True), item("b/b")]
                    if path.endswith("&page=1") else []}
        if "/git/trees/" in path:
            names = ["lib.py"] if path.startswith("repos/b/") else ["lib.py", "tests/test_lib.py"]
            return {"tree": [{"path": name} for name in names]}
        return {"parents": [{"sha": "p"}], "files": [{"filename": "lib.py", "status": "modified"}],
                "commit": {"message": "see https://github.com/pandas-dev/pandas/issues/7",
                           "committer": {"date": "2026-01-02T00:00:00Z"}}}

    [found] = candidates(9, tmp_path, get)
    assert (found["repo"], found["sha"], found["issue"], found["date"]) == ("a/a", "s", 7, "2026-01-02")


@pytest.mark.parametrize("headers, limited", [({"x-ratelimit-remaining": "0"}, True), ({}, False)])
def test_only_a_real_request_limit_is_taken_for_one(tmp_path, headers, limited):
    def get(path, cache):
        raise urllib.error.HTTPError(path, 403, "Forbidden", headers, None)

    with contextlib.nullcontext() if limited else pytest.raises(urllib.error.HTTPError):
        assert candidates(1, tmp_path, get) == []


def test_a_commit_github_no_longer_serves_is_skipped(tmp_path):
    def get(path, cache):
        if path.startswith("search"):
            return {"items": [{"sha": "s", "repository": {"full_name": name}} for name in ("gone/a", "b/b")]
                    if path.endswith("&page=1") else []}
        if path.startswith("repos/gone/"):
            raise urllib.error.HTTPError(path, 404, "Not Found", {}, None)
        if "/git/trees/" in path:
            return {"tree": [{"path": "tests/test_lib.py"}]}
        return {"parents": [{"sha": "p"}], "files": [{"filename": "lib.py", "status": "modified"}],
                "commit": {"message": "", "committer": {"date": "2026-01-02T00:00:00Z"}}}

    assert [found["repo"] for found in candidates(9, tmp_path, get)] == ["b/b"]
