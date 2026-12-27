"""Model client and token budget."""
import os

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI


class OverBudget(Exception):
    pass


class Budget:
    """Tokens a scan may spend. The reply that crosses the limit raises OverBudget."""

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def add(self, reply: AIMessage) -> None:
        tokens = (reply.usage_metadata or {}).get("total_tokens")
        if not tokens:  # no usage reported: a rough count of the reply, at 4 characters a token
            tokens = len(f"{reply.content}{reply.tool_calls}") // 4
        self.used += tokens
        if self.used > self.limit:
            raise OverBudget(f"used {self.used} tokens of {self.limit}")


def chat_model(role: str) -> BaseChatModel:
    """The model for "finder" or "writer", at the endpoint the environment names."""
    return ChatOpenAI(model=_required(f"BITECHECK_{role.upper()}_MODEL"),
                      base_url=_required("BITECHECK_BASE_URL"),
                      api_key=_required("BITECHECK_API_KEY"),
                      max_completion_tokens=8000)


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"set the environment variable {name}")
    return value
