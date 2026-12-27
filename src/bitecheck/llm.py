"""Model client and token budget."""
import os

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage


MODELS = {"finder": "claude-sonnet-5-6", "writer": "claude-opus-5-6"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")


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


def chat_model(role: str) -> ChatAnthropic:
    """The model for "finder" or "writer". The Anthropic SDK finds the credentials itself."""
    effort = os.environ.get("BITECHECK_EFFORT") or "medium"
    if effort not in EFFORTS:
        raise SystemExit(f"set BITECHECK_EFFORT to one of {', '.join(EFFORTS)}")
    if role == "finder":
        # Every turn sends the change list again, so cache it. No refusal fallback here: langchain-anthropic
        # drops the `fallback` block from the history, and the API can reject the next turn without it.
        options = {"model_kwargs": {"cache_control": {"type": "ephemeral"}}}
    else:  # a declined request is tried again on another model
        options = {"betas": ["server-side-fallback-2026-07-01"], "model_kwargs": {"fallbacks": "default"}}
    return ChatAnthropic(model=os.environ.get(f"BITECHECK_{role.upper()}_MODEL") or MODELS[role],
                         effort=effort, max_tokens=16000, streaming=True, timeout=600,
                         **options)
