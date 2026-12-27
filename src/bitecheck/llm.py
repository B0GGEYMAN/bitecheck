"""Model clients and token budget."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage


MODELS = {"finder": "claude-sonnet-5-6", "writer": "claude-opus-5-6"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TOOLS = "Read,Grep,Glob"
# No commands, no settings, plugins or CLAUDE.md, and file tools confined to the working folder.
LOCKED = ["--restricted", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
          "--no-session-persistence"]


class OverBudget(Exception):
    pass


class ModelFailed(Exception):
    """The `claude` command gave no answer: not logged in, out of plan limit, and the like."""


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


class ClaudeCode:
    """Claude through the `claude` command: the Claude Code login pays, so no API key is needed."""

    def __init__(self, model: str, effort: str):
        self.model, self.effort = model, effort

    def invoke(self, prompt: str, *, system: str = "Answer the request.", cwd: Path | None = None,
               turns: int = 1, opened: list[str] | None = None) -> AIMessage:
        """One `claude -p` run. With `cwd` it may read files under that folder; without, it has no tools."""
        command = ["claude", "-p", *LOCKED, "--tools", TOOLS if cwd else "", "--system-prompt", system,
                   "--model", self.model, "--effort", self.effort, "--max-turns", str(turns),
                   "--output-format", "stream-json", "--verbose"]
        # A key in the environment would be billed instead of the login.
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        with tempfile.TemporaryDirectory() as empty:
            try:
                done = subprocess.run(command, input=prompt, cwd=cwd or empty, env=env, capture_output=True,
                                      text=True, errors="replace", timeout=1800)
            except FileNotFoundError:
                raise SystemExit("no `claude` command: install Claude Code, or set BITECHECK_BACKEND=api") from None
            except subprocess.TimeoutExpired:
                return AIMessage(content="it timed out", response_metadata={"stop_reason": "error"})
        events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        for event in events:
            if opened is not None and event.get("type") == "assistant":
                opened.extend(_seen(block, cwd) for block in event["message"]["content"]
                              if block.get("type") == "tool_use")
        result = next((e for e in reversed(events) if e.get("type") == "result"), None)
        if result is None:
            said = done.stderr.strip()[-500:] or f"no answer, exit code {done.returncode}"
            return AIMessage(content=said, response_metadata={"stop_reason": "error"})
        if result.get("subtype") == "error_max_turns":
            reason = "max_turns"
        elif result.get("is_error") or result.get("subtype") != "success":
            reason = "error"
        else:
            reason = result.get("stop_reason") or "end_turn"
        used = result.get("usage") or {}
        # Cache reads cost about a tenth, and Claude Code re-reads its own prompt every turn.
        read = (used.get("input_tokens", 0) + used.get("cache_creation_input_tokens", 0)
                + used.get("cache_read_input_tokens", 0) // 10)
        out = used.get("output_tokens", 0)
        return AIMessage(content=str(result.get("result") or ""), response_metadata={"stop_reason": reason},
                         usage_metadata={"input_tokens": read, "output_tokens": out, "total_tokens": read + out})


def _seen(call: dict, cwd: Path | None) -> str:
    """One line for the log of what the model looked at."""
    args = call.get("input") or {}
    path = str(args.get("file_path") or args.get("path") or ".")
    if cwd and os.path.isabs(path):
        path = os.path.relpath(path, cwd)
    return path if call.get("name") == "Read" else f"{call.get('name')} {args.get('pattern')!r} in {path}"


def chat_model(role: str) -> ChatAnthropic | ClaudeCode:
    """The model for "finder" or "writer": Claude Code, or the API with BITECHECK_BACKEND=api."""
    effort = os.environ.get("BITECHECK_EFFORT") or "medium"
    if effort not in EFFORTS:
        raise SystemExit(f"set BITECHECK_EFFORT to one of {', '.join(EFFORTS)}")
    model = os.environ.get(f"BITECHECK_{role.upper()}_MODEL") or MODELS[role]
    backend = os.environ.get("BITECHECK_BACKEND") or "claude-code"
    if backend == "claude-code":
        return ClaudeCode(model, effort)
    if backend != "api":
        raise SystemExit("set BITECHECK_BACKEND to claude-code or api")
    if role == "finder":
        # Every turn sends the change list again, so cache it. No refusal fallback here: langchain-anthropic
        # drops the `fallback` block from the history, and the API can reject the next turn without it.
        options = {"model_kwargs": {"cache_control": {"type": "ephemeral"}}}
    else:  # a declined request is tried again on another model
        options = {"betas": ["server-side-fallback-2026-07-01"], "model_kwargs": {"fallbacks": "default"}}
    return ChatAnthropic(model=model, effort=effort, max_tokens=16000, streaming=True, timeout=600,
                         **options)
