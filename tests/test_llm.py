import pytest
from langchain_core.messages import AIMessage

from bitecheck.llm import Budget, OverBudget, chat_model
from fakes import Fake, point_at, reply, says, serve


def test_budget():
    budget = Budget(100)
    budget.add(reply("a", 60))
    with pytest.raises(OverBudget):
        budget.add(reply("b", 60))
    with pytest.raises(OverBudget):          # no usage reported: still counted
        Budget(10).add(AIMessage(content="x" * 400))


def test_budget_keeps_count_and_allows_exactly_the_limit():
    budget = Budget(100)
    budget.add(reply("a", 40))
    budget.add(reply("b", 60))
    assert budget.used == 100


def test_budget_counts_tool_calls_when_no_usage_is_reported():
    call = {"name": "read_file", "args": {"path": "x" * 400}, "id": "1"}
    with pytest.raises(OverBudget):
        Budget(10).add(AIMessage(content="", tool_calls=[call]))


def test_budget_does_not_trust_a_usage_of_zero():
    with pytest.raises(OverBudget):
        Budget(10).add(reply("x" * 400, tokens=0))


def test_fake_gives_a_new_message_each_call():
    # An agent replaces a message whose id it has seen, so a repeated answer must not repeat its id.
    fake = Fake(responses=[reply("a")])
    assert fake.invoke("x").id != fake.invoke("x").id


def sent(monkeypatch, role, **env):
    """The reply to one call, and the headers and body of the request it made."""
    with serve(says("ok")) as (url, requests):
        point_at(monkeypatch, url)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        answer = chat_model(role).invoke("hi")
    [(headers, body)] = requests
    return answer, headers, body


@pytest.mark.parametrize("role, model", [("finder", "claude-sonnet-5-6"), ("writer", "claude-opus-5-6")])
def test_the_request_each_role_sends(monkeypatch, role, model):
    _, headers, body = sent(monkeypatch, role)
    assert (body["model"], body["max_tokens"], body["stream"]) == (model, 16000, True)
    assert body["output_config"] == {"effort": "high" if role == "finder" else "medium"}
    assert body.get("fallbacks") == ("default" if role == "writer" else None)
    assert ("server-side-fallback-2026-07-01" in headers.get("anthropic-beta", "")) == (role == "writer")
    assert not {"temperature", "top_p", "top_k"} & set(body)
    assert body.get("thinking", {"type": "adaptive"})["type"] == "adaptive"
    assert body.get("cache_control") == ({"type": "ephemeral"} if role == "finder" else None)


def test_model_and_effort_come_from_the_environment(monkeypatch):
    _, _, body = sent(monkeypatch, "writer", BITECHECK_WRITER_MODEL="claude-sonnet-5-6", BITECHECK_EFFORT="high")
    assert (body["model"], body["output_config"]) == ("claude-sonnet-5-6", {"effort": "high"})


def test_an_unknown_effort_exits_naming_the_variable(monkeypatch):
    monkeypatch.setenv("BITECHECK_EFFORT", "extreme")
    with pytest.raises(SystemExit, match="BITECHECK_EFFORT"):
        chat_model("writer")


def test_the_budget_counts_cached_tokens_too(monkeypatch):
    answer, _, _ = sent(monkeypatch, "finder")
    budget = Budget(1000)
    budget.add(answer)
    assert budget.used == 10 + 100 + 20 + 5
    assert answer.response_metadata["stop_reason"] == "end_turn"

