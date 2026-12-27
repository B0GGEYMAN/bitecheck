"""A chat model with fixed answers, so no test needs a key."""
import json

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage


class Fake(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, *args, **kwargs):
        """A new message each time, as a real model gives: the listed one never gets an id."""
        result = super()._generate(*args, **kwargs)
        result.generations[0].message = result.generations[0].message.model_copy()
        return result


def reply(text, tokens=10):
    usage = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return AIMessage(content=text, usage_metadata=usage)


def json_reply(obj):
    return reply(f"```json\n{json.dumps(obj)}\n```")
