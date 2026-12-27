"""Checks for the verdict logic. Run: python3 test_killtest.py (or pytest)."""
import tempfile
from pathlib import Path

from killtest import caught, usable
from step3 import release_note
from step4 import outside, releases
from step5 import ISSUE, bm25, code_names, library_code, used_names, wanted
from step6 import new_api_failure, same_file


def test_caught_needs_fail_then_pass_both_ways():
    bug_before = {"a": "failed", "b": "failed", "c": "failed", "d": "passed", "e": "error"}
    fix_before = {"a": "passed", "b": "passed", "c": "failed", "d": "passed", "e": "passed"}
    bug_after = {"a": "passed", "b": "failed", "c": "passed", "d": "passed", "e": "passed"}
    # a: fixed by both. b: the workaround does not fix it. c: still fails on fixed pandas.
    assert caught(bug_before, fix_before, bug_after) == ["a", "e"]


def test_without_a_fixed_environment_only_the_workaround_decides():
    assert caught({"a": "failed"}, None, {"a": "passed"}) == ["a"]


def test_a_fixed_environment_that_runs_nothing_does_not_veto():
    assert usable({"collection": "error"}) is None
    assert caught({"a": "failed"}, usable({"collection": "error"}), {"a": "passed"}) == ["a"]


def test_a_test_that_also_fails_on_fixed_pandas_proves_nothing():
    assert caught({"a": "failed"}, {"a": "failed"}, {"a": "passed"}) == []


def test_a_test_missing_from_a_run_is_not_caught():
    assert caught({"a": "failed"}, {"other": "passed"}, {"a": "passed"}) == []


def test_release_note_takes_only_its_own_bullet_or_paragraph():
    text = ("- Bug in :func:`a` (:issue:`1`)\n- Bug in ``b``\n  when empty (:issue:`2`)\n\n"
            "Heading\n^^^^^^^\n\nParsing now keeps\nthe offset (:issue:`3`)\n")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "v1.0.0.rst").write_text(text)
        assert release_note(Path(tmp), {"fix": "1.0.0", "issue": 2}) == "Bug in `b` when empty (GH 2)"
        assert release_note(Path(tmp), {"fix": "1.0.0", "issue": 3}) == "Parsing now keeps the offset (GH 3)"


def test_releases_run_through_the_next_feature_release_or_the_fix():
    with tempfile.TemporaryDirectory() as tmp:
        for version in ("2.1.1", "2.1.2", "2.2.0", "2.2.2", "3.0.0"):
            (Path(tmp) / f"v{version}.rst").touch()
        assert releases(Path(tmp), "2.1.1", "2.2.2") == ["2.1.2", "2.2.0", "2.2.2"]
        assert releases(Path(tmp), "2.1.1", "2.1.2") == ["2.1.2", "2.2.0"]


def test_any_look_outside_its_own_folder_is_reported():
    home = Path("/tmp/x/02")
    inside = [("Read", {"file_path": "/tmp/x/02/task.md"}), ("Grep", {"pattern": "a", "path": "/tmp/x/02"}),
              ("SubagentHandback", {"message": "done"})]
    wandering = [("Read", {"file_path": "/tmp/x/03/task.md"}), ("Read", {"file_path": "/tmp/x/02/../03/a"}),
                 ("Grep", {"pattern": "a"}), ("Glob", {"pattern": "/home/**", "path": "/tmp/x/02"}), ("Bash", {})]
    assert outside(inside, home) == []
    assert len(outside(wandering, home)) == len(wandering)
    saved = [("Read", {"file_path": "/root/p/tool-results/toolu_1.txt"})]
    assert outside(saved, home, {"toolu_1"}) == []  # its own oversized search, saved to disk
    assert len(outside(saved, home, {"toolu_2"})) == 1


def test_retrieval_helpers():
    assert code_names(":meth:`DataFrame.sum` and ``read_csv()`` but not sum") == {"sum", "read_csv"}
    scores = bm25([["merge", "bug"], ["groupby", "sum", "bug"], ["other"]], {"groupby", "sum"})
    assert scores[1] > 0 and scores[0] == 0 and scores[2] == 0
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.py").write_text("x.groupby('a').sum()\nread_csv('f')\n")
        (Path(d) / "tests").mkdir()
        (Path(d) / "tests" / "b.py").write_text("x.merge(y)\n")
        assert used_names(Path(d), {"groupby", "sum", "read_csv", "merge"}) == {"groupby", "sum", "read_csv"}


def test_case_filter():
    assert wanted("Work around pandas bug", "User", "a") and not wanted("Work around numpy bug", "User", "a")
    assert not wanted("Bump pandas, drop workaround", "User", "a") and not wanted("pandas workaround", "Bot", "x")
    assert ISSUE.search("workaround for pandas-dev/pandas#12345") and ISSUE.search("pandas GH 55069 workaround")
    assert not ISSUE.search("pandas workaround, closes #12")
    assert library_code("src/a/b.py") and not library_code("tests/test_a.py") and not library_code("setup.py")


def test_verdict_harness_faults_found_by_t3():
    trace = ("test_bitecheck.py:3: \n_ _ _ _\npkg/core.py:5: in parse\n    x()\n"
             "/env/lib/python3.11/site-packages/pandas/core/column.py:147: AttributeError")
    assert not new_api_failure(trace)  # the project's own frame is between the test and pandas
    assert same_file("lib_a/pkg/core.py", "lib_a/pkg/core.py")
    assert same_file("lib_a/pkg/core.py", "/tmp/work/site/pkg/core.py")  # the installed copy
    assert not same_file("lib_a/pkg/core.py", "/tmp/work/site/other/core.py")
    assert not same_file("lib_a/pkg/core.py", "core.py")


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
    print("ok")
