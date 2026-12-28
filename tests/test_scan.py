from dataclasses import replace
from pathlib import Path

import pytest
from fakes import Fake, json_reply, reply

from bitecheck import cli, scan
from bitecheck.cases import checkout, load
from bitecheck.envs import Recipe, Unbuildable, recipe_for
from bitecheck.finder import Suspect, Unfinished
from bitecheck.llm import Budget, ModelFailed, OverBudget
from bitecheck.notes import Entry, fetch, index
from bitecheck.scan import Finding, Report, render
from bitecheck.verdict import Verdict, _node

SUSPECT = Suspect(111, "a.py", "f", "w", "3.1.0", "wrong sum (GH 111)")
ENTRIES = [Entry(frozenset({111}), "3.1.0", "wrong sum (GH 111)")]
RECIPE = Recipe("3.12", "3.0.1", (), "2026-03-24")


def finding(status):
    return Finding(SUSPECT, Verdict(status, "because"), "def test_x():\n    pass\n")


def test_report():
    text = render(Report("3.0.1", [finding("proven"), finding("likely")], entries=819, tokens=1234, stopped=None))
    assert "pandas 3.0.1: 1 proven, 0 reproduced, 1 likely, 0 unknown" in text
    assert "def test_x" in text and "fixed in 3.1.0" in text and "819" in text
    assert "Not confirmed (not warnings)" in text
    assert "safe" not in text.lower()


def test_stopped_scan_says_why():
    text = render(Report("3.0.1", [], entries=0, tokens=0, stopped="could not build: no wheel\x1b[2J"))
    assert "could not build" in text and "safe" not in text.lower() and "\x1b" not in text


@pytest.fixture
def parts(tmp_path, monkeypatch):
    """A scan with the models, Docker and the sandbox stood in for."""
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "link.py").symlink_to("/etc/hostname")
    monkeypatch.setattr(scan, "image", lambda recipe: "tag")
    monkeypatch.setattr(scan, "find", lambda *a, **k: [SUSPECT, SUSPECT])
    monkeypatch.setattr(scan, "prove", lambda *a: Verdict("proven", "because"))

    def run(write, **options):
        monkeypatch.setattr(scan, "write_test", write)
        return scan.scan(tmp_path, RECIPE, ENTRIES, finder=None, writer=None, budget=Budget(10), **options)

    return run


def raising(error):
    def write(*a, **k):
        raise error
    return write


def test_each_suspect_gets_a_verdict(parts):
    report = parts(lambda *a, **k: "code")
    assert [f.verdict.status for f in report.findings] == ["proven", "proven"]
    assert (report.newest, report.stopped) == ("3.1.0", None)
    assert [f.verdict.reason for f in parts(lambda *a, **k: None).findings] == ["no test written"] * 2


def test_passes_merge_what_each_one_names(parts, monkeypatch):
    again = replace(SUSPECT, function=f"Class.{SUSPECT.function}()")  # the same place, written another way
    other = replace(SUSPECT, function="other")
    answers = iter([[SUSPECT], [again, other]])
    monkeypatch.setattr(scan, "find", lambda *a, **k: next(answers))
    report = parts(lambda *a, **k: "code", passes=2)
    assert [f.suspect for f in report.findings] == [SUSPECT, other] and report.stopped is None


def test_searches_alternate_between_the_two_wordings(parts, monkeypatch):
    asked = []
    monkeypatch.setattr(scan, "find", lambda *a, internal, **k: asked.append(internal) or [])
    parts(None, passes=3)
    assert asked == [True, False, True]


def test_the_same_method_name_in_two_classes_is_two_places(parts, monkeypatch):
    answers = iter([[replace(SUSPECT, function="A.f")], [replace(SUSPECT, function="B.f")]])
    monkeypatch.setattr(scan, "find", lambda *a, **k: next(answers))
    assert len(parts(lambda *a, **k: "code", passes=2).findings) == 2


def test_a_lost_pass_keeps_what_was_already_named(parts, monkeypatch):
    answers = iter([[SUSPECT]])

    def find(*a, **k):
        found = next(answers, None)
        if found is None:
            raise Unfinished("no JSON list")
        return found

    monkeypatch.setattr(scan, "find", find)
    report = parts(lambda *a, **k: "code", passes=3)
    assert [f.verdict.status for f in report.findings] == ["proven"]
    assert report.stopped == "a search pass did not finish: no JSON list"


def test_the_rest_are_unknown_at_the_token_limit(parts):
    report = parts(raising(OverBudget("over")))
    assert [f.verdict.reason for f in report.findings] == ["token limit"] * 2 and report.stopped


def test_a_failed_model_or_build_stops_the_scan(parts, monkeypatch):
    report = parts(raising(ModelFailed("paused: your seven-day limit is 93% used")))
    assert report.stopped.startswith("paused")
    assert [f.verdict.reason for f in report.findings] == ["not tested: the scan stopped"] * 2
    monkeypatch.setattr(scan, "image", raising(Unbuildable("no wheel")))
    assert parts(None).stopped == "could not build: no wheel"


def test_a_linked_file_is_not_read(tmp_path):
    (tmp_path / "link.py").symlink_to("/etc/hostname")
    assert scan._source(tmp_path, "link.py") is None


def test_a_failing_test_is_rerun_by_its_node_id():
    assert _node("test_bitecheck::test_f[1]") == ("test_bitecheck.py::test_f[1]",)
    assert _node("test_bitecheck.TestA::test_f") == ("test_bitecheck.py::TestA::test_f",)
    assert _node("::test_bitecheck") == ()


@pytest.mark.parametrize("pandas, python", [("1.5.3", "3.11"), ("2.1.1", "3.12"), ("3.0.1", "3.14")])
def test_python_is_one_that_pandas_has_wheels_for(tmp_path, pandas, python):
    assert recipe_for(tmp_path, "2026-12-27", pandas).python == python


def test_a_project_with_no_pin_is_told_what_to_pass(tmp_path, capsys):
    assert cli.main(["scan", str(tmp_path)]) == 2
    assert "--pandas" in capsys.readouterr().err


@pytest.mark.docker
@pytest.mark.network
def test_end_to_end(tmp_path):
    """A whole scan of a real project with its real bug; only the two models are stood in for."""
    case = next(c for c in load(Path(__file__).resolve().parent.parent / "cases") if c.id == "02")
    old = checkout(case, tmp_path / "old")
    entry = next(e for e in index(fetch(tmp_path / "notes"), case.bug, case.fix) if case.issue in e.issues)
    hit = {"gh": case.issue, "file": case.workaround_files[0], "function": "", "why": "w"}
    writer = Fake(responses=[reply(f"```python\n{case.proof.read_text()}```")])
    report = scan.scan(old, case.recipe, [entry], finder=Fake(responses=[json_reply([hit])]),
                       writer=writer, budget=Budget(10_000))
    assert [f.verdict.status for f in report.findings] == ["proven"], report


@pytest.mark.parametrize("args, passes, budget", [
    ([], 1, 600_000),
    (["--passes", "3"], 3, 1_800_000),
    (["--passes", "3", "--budget", "7"], 3, 7),
])
def test_the_command_line_sets_passes_and_budget(tmp_path, monkeypatch, capsys, args, passes, budget):
    seen = {}

    def fake(path, recipe, entries, **options):
        seen.update(passes=options["passes"], budget=options["budget"].limit)
        return Report("3.0.1", [], entries=0, tokens=0, stopped=None)

    monkeypatch.setattr(cli, "chat_model", lambda role: None)
    monkeypatch.setattr(cli, "recipe_for", lambda *a: RECIPE)
    monkeypatch.setattr(cli, "fetch", lambda cache: [])
    monkeypatch.setattr(cli, "index", lambda notes, version: [])
    monkeypatch.setattr(cli, "scan", fake)
    assert cli.main(["scan", str(tmp_path), *args]) == 0
    assert seen == {"passes": passes, "budget": budget}
