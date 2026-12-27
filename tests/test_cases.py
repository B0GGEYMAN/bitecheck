import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from bitecheck.cases import changed_lines, check, checkout, load, sealed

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
