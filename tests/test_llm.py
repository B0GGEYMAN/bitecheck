import pytest
from langchain_core.messages import AIMessage

from bitecheck.llm import Budget, OverBudget, chat_model
from fakes import Fake, reply, serve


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


ENDPOINT = {
    "BITECHECK_FINDER_MODEL": "some/finder",
    "BITECHECK_WRITER_MODEL": "some/writer",
    "BITECHECK_BASE_URL": "http://localhost:9/v1",
    "BITECHECK_API_KEY": "not-a-key",
}


@pytest.fixture
def endpoint(monkeypatch):
    for name, value in ENDPOINT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("BITECHECK_THINKING", raising=False)
    return monkeypatch


@pytest.mark.parametrize("role", ["finder", "writer"])
def test_chat_model_comes_from_the_environment(endpoint, role):
    model = chat_model(role)
    assert model.model_name == f"some/{role}"
    assert model.openai_api_base == "http://localhost:9/v1"
    assert model.openai_api_key.get_secret_value() == "not-a-key"


@pytest.mark.parametrize("name", ["BITECHECK_WRITER_MODEL", "BITECHECK_BASE_URL", "BITECHECK_API_KEY"])
@pytest.mark.parametrize("empty", [False, True])
def test_chat_model_exits_naming_a_missing_variable(endpoint, name, empty):
    if empty:
        endpoint.setenv(name, "")
    else:
        endpoint.delenv(name)
    with pytest.raises(SystemExit, match=name):
        chat_model("writer")


def test_fake_gives_a_new_message_each_call():
    # An agent replaces a message whose id it has seen, so a repeated answer must not repeat its id.
    fake = Fake(responses=[reply("a")])
    assert fake.invoke("x").id != fake.invoke("x").id


def sent(endpoint, model):
    """The headers and body of the one request chat_model makes for a call."""
    endpoint.setenv("BITECHECK_WRITER_MODEL", model)
    with serve() as (url, requests):
        endpoint.setenv("BITECHECK_BASE_URL", url)
        chat_model("writer").invoke("hi")
    [request] = requests
    return request


NO_THINKING = {"enable_thinking": False}


@pytest.mark.parametrize("model, thinking, cap, template_kwargs", [
    ("Qwen/Qwen3.5-27B", None, 8000, NO_THINKING),
    ("some/QWEN-3", "0", 8000, NO_THINKING),
    ("Qwen/Qwen3.5-27B", "1", 32000, None),
    ("some/writer", None, 8000, None),
    ("some/writer", "1", 32000, None),
])
def test_the_request_caps_the_reply_and_sets_thinking(endpoint, model, thinking, cap, template_kwargs):
    if thinking:
        endpoint.setenv("BITECHECK_THINKING", thinking)
    _, body = sent(endpoint, model)
    assert body["max_tokens"] == cap
    assert "max_completion_tokens" not in body
    assert body.get("chat_template_kwargs") == template_kwargs


def test_a_request_gives_up_after_600_seconds(endpoint):
    headers, _ = sent(endpoint, "some/writer")
    assert float(headers["x-stainless-read-timeout"]) == 600
