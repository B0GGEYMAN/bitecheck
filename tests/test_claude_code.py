"""The `claude` backend, against a stand-in command: no login and no tokens."""
import json
import sys

import pytest

from bitecheck.finder import Unfinished, find
from bitecheck.llm import Budget, ClaudeCode, ModelFailed, chat_model
from bitecheck.notes import Entry
from bitecheck.writer import write_test

ENTRIES = [Entry(frozenset({1}), "3.1.0", "a bug")]
STAND_IN = """#!{python}
import json, os, sys
folder = os.path.dirname(os.path.abspath(__file__))
seen = {{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "files": sorted(os.listdir()),
        "key": os.environ.get("ANTHROPIC_API_KEY")}}
open(os.path.join(folder, "seen.json"), "w").write(json.dumps(seen))
print(open(os.path.join(folder, "events.jsonl")).read())
"""


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """Put a `claude` on the path that answers with `result`; returns what it was called with."""
    folder = tmp_path / "bin"
    folder.mkdir()
    command = folder / "claude"
    command.write_text(STAND_IN.format(python=sys.executable))
    command.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "would-be-billed")
    for name in ("BITECHECK_BACKEND", "BITECHECK_EFFORT", "BITECHECK_FINDER_MODEL", "BITECHECK_WRITER_MODEL"):
        monkeypatch.delenv(name, raising=False)

    def answers(result, *calls, **fields):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
                 "output_tokens": 5}
        done = {"type": "result", "subtype": "success", "is_error": False, "result": result, "usage": usage,
                "stop_reason": "end_turn"} | fields
        limits = done.pop("limits", None)
        used = [{"type": "rate_limit_event", "rate_limit_info": limits}] if limits else []
        used += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": n, "input": i}]}}
                for n, i in calls]
        (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [*used, done]))
        return lambda: json.loads((folder / "seen.json").read_text())

    return answers


def option(seen, name):
    return seen["argv"][seen["argv"].index(name) + 1]


def test_claude_code_is_the_default_and_the_writer_gets_no_tools(claude):
    seen = claude("```python\nx = 1\n```")
    budget = Budget(10_000)
    model = chat_model("writer")
    assert isinstance(model, ClaudeCode)
    assert write_test(model, budget, note="n", bug="3.0.1", fix=None, python="3.12", files={}) == "x = 1\n"
    call = seen()
    assert (option(call, "--tools"), option(call, "--model")) == ("", "claude-opus-5-6")
    assert {"--restricted", "--safe-mode", "--strict-mcp-config"} <= set(call["argv"])
    assert call["key"] is None and "# Task" in call["stdin"]
    assert budget.used == 1 + 100 + 1000 // 10 + 5


def test_the_finder_reads_only_the_copy_and_logs_what_it_opened(claude, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "a.py").touch()
    seen = claude('```json\n[{"gh": 1, "file": "project/a.py"}]\n```',
                  ("Read", {"file_path": "project/a.py"}), ("Grep", {"pattern": "merge"}))
    opened = []
    [suspect] = find(chat_model("finder"), Budget(10_000), project, ENTRIES, "3.0.1", steps=7, opened=opened)
    assert (suspect.issue, suspect.file) == (1, "a.py")
    call = seen()
    assert call["files"] == ["changes.txt", "project"]
    assert (option(call, "--tools"), option(call, "--max-turns")) == ("Read,Grep,Glob", "7")
    assert opened == ["project/a.py", "Grep 'merge' in ."]


@pytest.mark.parametrize("fields, said", [
    ({"subtype": "error_max_turns", "is_error": True}, "limit of 40"),
    ({"is_error": True}, "claude code failed: Not logged in"),
])
def test_a_failed_run_is_not_an_empty_answer(claude, tmp_path, fields, said):
    claude("Not logged in", **fields)
    with pytest.raises(Unfinished, match=said):
        find(chat_model("finder"), Budget(10_000), tmp_path, ENTRIES, "3.0.1")


def test_a_backend_that_is_not_one_exits(monkeypatch):
    monkeypatch.setenv("BITECHECK_BACKEND", "other")
    with pytest.raises(SystemExit, match="BITECHECK_BACKEND"):
        chat_model("writer")


@pytest.mark.parametrize("info, why", [
    ({"isUsingOverage": True}, "billed"),
    ({"unifiedWindows": {"five_hour": {"utilization": 0.1}, "seven_day": {"utilization": 0.93}}},
     "seven-day limit is 93% used"),
    ({"status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1798405800},
     "five-hour limit is used up; it resets 2026-12-27 21:10 UTC"),
])
def test_it_pauses_before_the_limit_is_blown(claude, info, why):
    claude("x", limits=info)
    with pytest.raises(ModelFailed, match=why):
        chat_model("writer").invoke("p")


def test_a_limit_with_room_left_does_not_pause(claude, monkeypatch):
    claude("fine", limits={"status": "allowed_warning", "utilization": 0.8, "isUsingOverage": False})
    assert chat_model("writer").invoke("p").text == "fine"
    monkeypatch.setenv("BITECHECK_USAGE_LIMIT", "0.75")
    with pytest.raises(ModelFailed):
        chat_model("writer").invoke("p")


@pytest.mark.parametrize("said", ["90", "90%", "-1", "nan"])
def test_a_limit_that_would_never_pause_is_refused(monkeypatch, said):
    monkeypatch.setenv("BITECHECK_USAGE_LIMIT", said)
    with pytest.raises(SystemExit, match="share from 0 to 1"):
        chat_model("writer")
