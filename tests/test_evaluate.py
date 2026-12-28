from pathlib import Path

import pytest
from fakes import Fake, json_reply, reply

from bitecheck import evaluate
from bitecheck.cases import Case, load, sealed
from bitecheck.envs import Recipe
from bitecheck.evaluate import Result, named, score
from bitecheck.notes import fetch, index
from bitecheck.runner import Run

CASES = Path(__file__).resolve().parent.parent / "cases"


def test_named_is_whole_word():
    assert named("Fixed bug in read_csv with dtype", {"read_csv"})
    assert not named("Fixed bug in read_csv_chunked", {"read_csv"})


def make(id, date):
    repo = next(f"o/{id}{i}" for i in range(99) if not sealed(f"o/{id}{i}"))
    return Case(id, repo, "s", date, 1, "3.0.1", "3.1.0", (), (), Recipe("3.12", "3.0.1", (), date), Path("t"), True)


def test_score_reports_newer_cases_apart():
    results = [Result("a", "one_call", True, True, 1, 100, 2.0),
               Result("b", "one_call", False, False, 0, 300, 4.0)]
    table = score(results, [make("a", "2026-01-01"), make("b", "2026-12-01")], model_date="2026-06-01")
    assert "| one_call | before | 1 | 100% | 100% |" in table
    assert "| one_call | after | 1 | 0% | 0% |" in table


def test_called_names_skip_what_does_not_parse(tmp_path):
    (tmp_path / "a.py").write_text("import pandas as pd\npd.concat([len(x)])\n")
    (tmp_path / "old.py").write_text("print 'python 2'\n")
    assert evaluate._called(tmp_path) == {"concat", "len"}


def test_own_tests_count_what_the_upgrade_fixes(tmp_path, monkeypatch):
    runs = iter([{"m::a": "failed", "m::b": "failed", "::t.broken": "error"},  # your pandas
                 {"m::a": "passed", "m::b": "failed", "t.broken::x": "passed"},  # the fixed one
                 {"m::a": "passed", "t.broken::x": "passed"}])  # your pandas with the workaround
    monkeypatch.setattr(evaluate, "checkout", lambda case, into, **kw: into)
    monkeypatch.setattr(evaluate, "image", lambda recipe: "yours")
    monkeypatch.setattr(evaluate, "fixed_image", lambda *a: "fixed")
    monkeypatch.setattr(evaluate, "run_tests", lambda *a, **kw: Run(next(runs), {}, {}, ""))
    result = evaluate.own_tests(make("a", "2026-01-01"), tmp_path)
    assert (result.warned, result.green, result.warnings) == (True, True, 2)


def test_only_checked_cases_are_scored(capsys, tmp_path):
    for name in ("02.json", "02_test.py"):
        (tmp_path / name).write_text((CASES / name).read_text().replace('"checked": true', '"checked": false'))
    args = ["--method", "mentions", "--model-date", "2026-01-01", "--cases", str(tmp_path)]
    assert evaluate.main(args) == 2 and "checked" in capsys.readouterr().err


@pytest.mark.docker
@pytest.mark.network
def test_the_model_methods_on_a_real_case(tmp_path):
    """Both methods that use a model, with stand-ins for the model and everything else real."""
    case = next(c for c in load(CASES) if c.id == "02")
    entries = index(fetch(tmp_path / "notes"), case.bug, through=case.fix)
    proof = reply(f"```python\n{case.proof.read_text()}```")
    hit = {"gh": case.issue, "file": case.workaround_files[0], "function": "", "why": "w"}
    one = evaluate.one_call(case, entries, Fake(responses=[proof]), tmp_path)
    whole = evaluate.first_version(case, entries, Fake(responses=[json_reply([hit])]), Fake(responses=[proof]),
                                   tmp_path)
    assert [(r.warned, r.green, r.warnings) for r in (one, whole)] == [(True, True, 1)] * 2
