import pytest
from langchain_core.messages import AIMessage

from bitecheck.llm import Budget, OverBudget, chat_model
from fakes import Fake, reply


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
    return monkeypatch


@pytest.mark.parametrize("role", ["finder", "writer"])
def test_chat_model_comes_from_the_environment(endpoint, role):
    model = chat_model(role)
    assert model.model_name == f"some/{role}"
    assert model.openai_api_base == "http://localhost:9/v1"
    assert model.openai_api_key.get_secret_value() == "not-a-key"
    assert model.max_tokens == 8000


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
