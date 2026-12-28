"""Model clients and token budget."""
import json
import os
import subprocess
import tempfile
import threading
from datetime import UTC, datetime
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

    def __init__(self, model: str, effort: str, limit: float = 0.9):
        self.model, self.effort = model, effort
        self.limit = limit  # pause once this share of a plan limit is used

    def invoke(self, prompt: str, *, system: str = "Answer the request.", cwd: Path | None = None,
               turns: int = 1, opened: list[str] | None = None) -> AIMessage:
        """One `claude -p` run. With `cwd` it may read files under that folder; without, it has no tools."""
        command = ["claude", "-p", *LOCKED, "--tools", TOOLS if cwd else "", "--system-prompt", system,
                   "--model", self.model, "--effort", self.effort, "--max-turns", str(turns),
                   "--output-format", "stream-json", "--verbose"]
        # A key in the environment would be billed instead of the login.
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        events, errors = self._run(command, prompt, cwd, env)
        for event in events:
            if opened is not None and event.get("type") == "assistant":
                opened.extend(_seen(block, cwd) for block in event["message"]["content"]
                              if block.get("type") == "tool_use")
        result = next((e for e in reversed(events) if e.get("type") == "result"), None)
        if result is None:
            said = errors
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

    def _run(self, command: list[str], prompt: str, cwd: Path | None, env: dict) -> tuple[list[dict], str]:
        """The events `claude` printed, and what to say if none is a result. Stops it near a plan limit."""
        events = []
        with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryFile("w+", errors="replace") as errors:
            try:
                process = subprocess.Popen(command, cwd=cwd or empty, env=env, stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=errors, text=True, errors="replace")
            except FileNotFoundError:
                raise SystemExit("no `claude` command: install Claude Code, or set BITECHECK_BACKEND=api") from None
            timer = threading.Timer(1800, process.kill)
            timer.start()
            try:
                with process:
                    try:
                        process.stdin.write(prompt)
                        process.stdin.close()
                    except BrokenPipeError:  # it gave up before reading: stderr says why
                        pass
                    for line in process.stdout:
                        if not line.startswith("{"):
                            continue
                        events.append(json.loads(line))
                        if events[-1].get("type") != "rate_limit_event":
                            continue
                        if why := _over_limit(events[-1].get("rate_limit_info") or {}, self.limit):
                            process.kill()
                            raise ModelFailed(f"paused: {why}")
            finally:
                timer.cancel()
                process.kill()  # nothing to do when it has ended
            errors.seek(0)
            said = errors.read().strip()[-500:] or f"no answer, exit code {process.returncode}"
        return events, said


def _over_limit(info: dict, limit: float) -> str | None:
    """Why nothing more should be spent, going by Claude Code's report of the plan's limits."""
    if info.get("isUsingOverage"):
        return "this would use extra usage, which is billed"
    windows = info.get("unifiedWindows") or {info.get("rateLimitType") or "plan": info}
    for name, window in windows.items():
        used = window.get("utilization")
        if window.get("status") == "rejected" or (used is not None and used >= limit):
            share = "used up" if used is None else f"{used:.0%} used"
            resets = window.get("resetsAt")
            when = f"; it resets {datetime.fromtimestamp(resets, UTC):%Y-%m-%d %H:%M} UTC" if resets else ""
            return f"your {name.replace('_', '-')} limit is {share}{when}"
    return None


def _seen(call: dict, cwd: Path | None) -> str:
    """One line for the log of what the model looked at."""
    args = call.get("input") or {}
    path = str(args.get("file_path") or args.get("path") or ".")
    if cwd and os.path.isabs(path):
        path = os.path.relpath(path, cwd)
    return path if call.get("name") == "Read" else f"{call.get('name')} {args.get('pattern')!r} in {path}"


def chat_model(role: str) -> ChatAnthropic | ClaudeCode:
    """The model for "finder" or "writer": Claude Code, or the API with BITECHECK_BACKEND=api."""
    # at medium the finder missed bugs that it names at high
    effort = os.environ.get("BITECHECK_EFFORT") or ("high" if role == "finder" else "medium")
    if effort not in EFFORTS:
        raise SystemExit(f"set BITECHECK_EFFORT to one of {', '.join(EFFORTS)}")
    model = os.environ.get(f"BITECHECK_{role.upper()}_MODEL") or MODELS[role]
    backend = os.environ.get("BITECHECK_BACKEND") or "claude-code"
    if backend == "claude-code":
        said = os.environ.get("BITECHECK_USAGE_LIMIT") or "0.9"
        try:
            limit = float(said)
        except ValueError:
            limit = -1.0
        if not 0 <= limit <= 1:  # "90" would otherwise never pause
            raise SystemExit(f"BITECHECK_USAGE_LIMIT is a share from 0 to 1, such as 0.9; got {said!r}")
        return ClaudeCode(model, effort, limit)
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
