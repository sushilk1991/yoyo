"""Shared primitives: constants, agent specs, errors, path/input/stderr helpers.

Stdlib only. Every other yoyo_lib module and bin/yoyo itself builds on this
module, so it must never import upward into the rest of the package.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import select
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


VERSION = "0.38.3"
# The implicit deadline renews on captured activity, bounded by an absolute
# ceiling. Caller-chosen task budgets and buffered agents remain hard kills.
DEFAULT_TIMEOUT_SECONDS = 14400
DEFAULT_MAX_RUNTIME_SECONDS = 43200
DEFAULT_SOFT_EXTENSION_SECONDS = 3600
DEFAULT_SOFT_ACTIVITY_WINDOW_SECONDS = 1800
# `ps` answers in milliseconds; the bound only exists so a wedged ps cannot
# hang a status read.
PS_PROBE_TIMEOUT_SECONDS = 5.0
# Catalog probes exchange metadata only; bound startup and malformed output
# independently of the much longer budget for agent work.
MODEL_PROBE_SECONDS = 20.0
MODEL_PROBE_MAX_BYTES = 2_000_000
MODEL_PAGE_SIZE = 100
DEFAULT_MAX_OUTPUT_BYTES = 2_000_000
DEFAULT_MAX_INPUT_BYTES = 2_000_000
DEFAULT_HEARTBEAT_SECONDS = 20.0
DEFAULT_SKILL_MAX_BYTES = 100_000
DEFAULT_STATE_DIR = "~/.local/state/yoyo"
SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
CODEX_SESSION_ID_RE = re.compile(r"session id:\s*([0-9a-f-]{36})")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "inherit")
DEFAULT_ROLE_EFFORT: dict[str, str] = {
    "opinion": "medium",
    "review": "medium",
    "worker": "high",
}
REVIEW_CAP_MAX_RUNS = 2
REVIEW_CAP_WINDOW_SECONDS = 3600


@dataclass(frozen=True)
class AgentSpec:
    name: str
    command: list[str]
    flavor: str | None = None
    read_only_args: list[str] | None = None
    full_access_args: list[str] | None = None
    # Measured, not guessed: pi emits nothing at all until it exits. Its
    # silence is work, not a stall, which changes what --idle-timeout means.
    # cursor and claude buffer only in text mode, so yoyo runs both on
    # stream-json and neither is marked: cursor flushes every chunk (0 bytes
    # for ~15s of thinking, then steady growth); claude 2.1.316 writes its
    # first event within a second and then one per message or tool call,
    # silent only while a single model step runs.
    buffers_output: bool = False


# agy takes the prompt as the value of its -p flag rather than on stdin. The
# final prompt is not known where command_for_agent builds argv, so the flavor
# emits this sentinel as the -p value and execute_agent_call swaps it for the
# real prompt (and feeds empty stdin). NUL makes accidental collisions with real
# prompt text impossible.
AGY_PROMPT_SENTINEL = "\x00YOYO_AGY_PROMPT\x00"

# agy's print mode has its own wait clock (--print-timeout, default 5m). yoyo
# forwards its --timeout plus this margin so that when a call runs out of time
# it is yoyo's deadman that fires: yoyo records exit 124 and timed_out, while
# agy's own expiry (measured, 1.1.27) exits 1 with "Error: timeout waiting for
# response" and an empty answer, which the ledger would file as a crash.
AGY_PRINT_TIMEOUT_MARGIN_SECONDS = 60

# grok's headless tool allowlist for --read-only: the model never sees a
# write, edit, or shell tool. Tool IDs are grok's (see `grok --help` and the
# Headless Mode section of ~/.grok/README.md). `--tools` keeps grok's always-on
# MCP meta-tools (search_tool/use_tool reach any configured MCP server, which
# can write), so they are removed by name, along with subagent spawning.
GROK_READ_ONLY_TOOLS = "read_file,grep,list_dir"
GROK_READ_ONLY_DISALLOWED_TOOLS = "search_tool,use_tool,Agent"

# Claude's built-in allowlist does not cover MCP; deny every configured MCP tool.
_CLAUDE_READ_ONLY_TOOLS = "Read,Grep,Glob,LS"
_CLAUDE_READ_ONLY_DENIED = "mcp__*"

# Muse requires a regular prompt file; the per-call driver replaces this path.
_MUSE_PROMPT_FILE = "\x00YOYO_MUSE_PROMPT_FILE\x00"

# File reads/search are the only review tools; MCP and subagents are excluded.
_MUSE_READ_ONLY_TOOLS = ("read_file", "search")

DEFAULT_AGENTS: dict[str, AgentSpec] = {
    "codex": AgentSpec("codex", ["codex", "exec"], flavor="codex"),
    "claude": AgentSpec("claude", ["claude", "-p", "--no-session-persistence"], flavor="claude"),
    "pi": AgentSpec("pi", ["pi", "-p", "--no-session", "--mode", "text"], flavor="pi", buffers_output=True),
    # On-demand agents: one-shot only (no --session), useful for cross-vendor
    # opinions. cursor-agent reads the prompt from piped stdin in print mode and
    # speaks stream-json, because its text mode buffers the whole answer until
    # exit and a transport drop then loses work that already landed on disk
    # (see decode_cursor_stream). grok has no stdin sentinel, so the prompt
    # arrives via --prompt-file
    # /dev/stdin; under --read-only it gets a headless tool allowlist
    # (GROK_READ_ONLY_TOOLS). agy (Google Antigravity, the Gemini CLI
    # successor) takes the prompt as the value of -p — injected into argv via
    # AGY_PROMPT_SENTINEL — and under --read-only runs plan mode without
    # --dangerously-skip-permissions, so headless mode auto-denies every write
    # (see command_for_agent for what was measured). Its print mode defaults
    # --print-timeout to 5m, so command_for_agent forwards yoyo's --timeout
    # plus AGY_PRINT_TIMEOUT_MARGIN_SECONDS or a p90 call dies on agy's clock.
    "cursor": AgentSpec("cursor", ["cursor-agent", "-p", "--output-format", "stream-json"], flavor="cursor"),
    "agy": AgentSpec("agy", ["agy"], flavor="agy", buffers_output=True),
    "grok": AgentSpec("grok", ["grok", "--prompt-file", "/dev/stdin", "--output-format", "plain"], flavor="grok"),
    # Native text answers can stay quiet across tool/model steps after startup logs.
    "muse": AgentSpec("muse", ["muse", "exec"], flavor="muse", buffers_output=True),
}


class YoyoError(Exception):
    pass


class AgentIdleTimeout(Exception):
    """Raised when a child agent produces no output for the idle window."""

    def __init__(self, idle_seconds: float, captured_bytes: int) -> None:
        super().__init__(f"No output for {idle_seconds}s")
        self.idle_seconds = idle_seconds
        self.captured_bytes = captured_bytes


def eprint(*parts: object, **kwargs: Any) -> None:
    print(*parts, file=sys.stderr, **kwargs)


def _safe_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _stdin_isatty() -> bool:
    try:
        return sys.stdin.isatty()
    except (ValueError, OSError):
        return False


def _stdin_pending(grace: float) -> bool:
    """Whether stdin has data ready, without blocking on an idle open pipe.

    Returns True for in-memory streams that expose no real fd (e.g. test
    harnesses) and when readiness cannot be probed, so explicit input is never
    silently dropped; returns the actual readiness for real file descriptors so
    an open-but-idle pipe (the agent-to-agent case) never hangs the caller.
    """
    stream = sys.stdin
    try:
        fd = stream.fileno()
    except (OSError, ValueError, AttributeError):
        return True
    try:
        ready, _, _ = select.select([fd], [], [], max(0.0, grace))
    except (OSError, ValueError):
        return True
    return bool(ready)


def _stdin_wait_seconds(args: argparse.Namespace) -> float:
    cli = getattr(args, "stdin_wait", None)
    if cli is not None:
        return max(0.0, float(cli))
    raw = os.environ.get("YOYO_STDIN_WAIT")
    if raw is not None:
        try:
            return max(0.0, float(raw))
        except ValueError as exc:
            raise YoyoError("YOYO_STDIN_WAIT must be a number") from exc
    return 0.0


def resolve_heartbeat(args: argparse.Namespace) -> float | None:
    if getattr(args, "quiet", False):
        return None
    raw = os.environ.get("YOYO_HEARTBEAT_SECS")
    if raw is None:
        return DEFAULT_HEARTBEAT_SECONDS
    try:
        value = float(raw)
    except ValueError as exc:
        raise YoyoError("YOYO_HEARTBEAT_SECS must be a number") from exc
    return None if value <= 0 else value


def resolve_idle_timeout(args: argparse.Namespace) -> float | None:
    cli = getattr(args, "idle_timeout", None)
    if cli is not None:
        if cli <= 0:
            raise YoyoError("--idle-timeout must be greater than 0")
        return float(cli)
    raw = os.environ.get("YOYO_IDLE_TIMEOUT")
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise YoyoError("YOYO_IDLE_TIMEOUT must be a number") from exc
    return None if value <= 0 else value


def idle_timeout_warning(spec: AgentSpec, idle_timeout: float | None) -> str | None:
    """Say so when --idle-timeout cannot mean what the caller thinks it means.

    The idle clock arms on the first captured byte, so against an agent that
    buffers everything until it exits the flag is bimodal and never a hang
    guard: total silence never arms it, and one early stderr line arms it in
    time to fire in the middle of healthy work. Report the mismatch and run the
    call anyway — the caller chose the flag, and yoyo does not overrule it.
    """
    if idle_timeout is None or not spec.buffers_output:
        return None
    return (
        f"yoyo: {spec.name} buffers its output until it exits, so --idle-timeout "
        f"{idle_timeout:g}s is not a hang guard for it — it either never arms or "
        f"fires mid-work. --timeout is the bound that applies."
    )


def config_path() -> Path:
    return Path(os.environ.get("YOYO_CONFIG", "~/.config/yoyo/agents.json")).expanduser()


def positive_env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise YoyoError(f"{name} must be an integer") from exc
    if value < 1:
        raise YoyoError(f"{name} must be at least 1")
    return value


# --- Nested delegation ------------------------------------------------------
# yoyo installs its skill into every agent home, so a delegate can call yoyo,
# whose delegate calls yoyo again. Each agent yoyo launches inherits
# YOYO_DEPTH + 1 and the launching call's ids, so a nested call knows how deep
# it is and its ledger record names its parent. The depth is a guard against
# runaway recursion, not an authentication boundary: anything with a shell can
# rewrite its own environment.
DEFAULT_MAX_DEPTH = 3
DELEGATING_COMMANDS = ("ask", "loop", "review", "research", "imagegen", "videogen")


def delegation_depth() -> int:
    raw = os.environ.get("YOYO_DEPTH", "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError as exc:
        raise YoyoError("YOYO_DEPTH must be a non-negative integer") from exc
    if value < 0:
        raise YoyoError("YOYO_DEPTH must be a non-negative integer")
    return value


def max_delegation_depth() -> int:
    return positive_env_int("YOYO_MAX_DEPTH", DEFAULT_MAX_DEPTH)


def check_delegation_depth(command: str) -> None:
    depth = delegation_depth()
    limit = max_delegation_depth()
    if depth >= limit:
        raise YoyoError(
            f"nested delegation refused: this `yoyo {command}` runs inside a delegate {depth} level(s) deep "
            f"(YOYO_DEPTH={depth}, limit YOYO_MAX_DEPTH={limit}). Finish the task yourself and return the "
            "answer to your caller, or have the top-level caller raise YOYO_MAX_DEPTH."
        )


def parent_provenance() -> dict[str, Any]:
    """Who launched this yoyo, as recorded by the yoyo above it (if any)."""
    record: dict[str, Any] = {"depth": delegation_depth()}
    for key, env_name in (("parent_trace_id", "YOYO_PARENT_TRACE_ID"), ("parent_run_id", "YOYO_PARENT_RUN_ID")):
        value = os.environ.get(env_name, "").strip()
        if value:
            record[key] = value
    return record


def delegate_env(trace_id: Any, run_id: str | None) -> dict[str, str]:
    env = os.environ.copy()
    # yoyo's own video API keys are for yoyo's HTTP calls; no delegate needs
    # them, and one that printed a key would put it in the ledger and the envelope.
    for name in VIDEO_API_KEYS.values():
        env.pop(name, None)
    env["YOYO_DEPTH"] = str(delegation_depth() + 1)
    if trace_id:
        env["YOYO_PARENT_TRACE_ID"] = str(trace_id)
    else:
        env.pop("YOYO_PARENT_TRACE_ID", None)
    if run_id:
        env["YOYO_PARENT_RUN_ID"] = run_id
    else:
        env.pop("YOYO_PARENT_RUN_ID", None)
    return env


def source_record_path() -> Path:
    return Path(os.environ.get("YOYO_SOURCE_RECORD", "~/.config/yoyo/source")).expanduser()


def read_recorded_source() -> Path:
    override = os.environ.get("YOYO_SOURCE_ROOT")
    if override:
        source = Path(override).expanduser().resolve()
    else:
        path = source_record_path()
        if not path.exists():
            raise YoyoError(
                f"No recorded yoyo source checkout at {path}. Run ./install.sh from a cloned checkout or set YOYO_SOURCE_ROOT."
            )
        source = Path(path.read_text(encoding="utf-8").strip()).expanduser().resolve()
    if not source.exists():
        raise YoyoError(f"Recorded yoyo source checkout does not exist: {source}")
    if not (source / "install.sh").is_file():
        raise YoyoError(f"Recorded yoyo source checkout has no install.sh: {source}")
    return source


def resolve_cwd(raw: str) -> Path:
    cwd = Path(raw).expanduser().resolve()
    if not cwd.exists():
        raise YoyoError(f"Working directory does not exist: {cwd}")
    if not cwd.is_dir():
        raise YoyoError(f"Working directory is not a directory: {cwd}")
    return cwd


def display_path(path: Path, base: Path) -> str:
    try:
        return os.path.relpath(path, base)
    except ValueError:
        return path.name


def read_limited_text(path: Path, limit: int) -> tuple[str, bool]:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    truncated = len(data) > limit
    if truncated:
        data = data[:limit]
    text = data.decode("utf-8", errors="replace")
    if truncated:
        text += f"\n...[truncated after {limit} bytes]\n"
    return text, truncated


def read_input_file(path: Path, limit: int) -> tuple[str, bool, int]:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    truncated = len(data) > limit
    consumed = min(len(data), limit)
    if truncated:
        data = data[:limit]
    text = data.decode("utf-8", errors="replace")
    if truncated:
        text += f"\n...[file truncated after input budget limit]\n"
    return text, truncated, consumed


def read_file_context(paths: list[str], base: Path, limit: int) -> str:
    blocks: list[str] = []
    remaining = limit
    for item in paths:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = base / path
        if not path.exists():
            raise YoyoError(f"Context file not found: {path}")
        if not path.is_file():
            raise YoyoError(f"Context path is not a file: {path}")
        label = display_path(path, base)
        if remaining < 1:
            blocks.append(f"<file path=\"{label}\">\n...[input budget exhausted before this file]\n</file>")
            continue
        text, _, consumed = read_input_file(path, remaining)
        remaining -= consumed
        blocks.append(f"<file path=\"{label}\">\n{text}\n</file>")
    return "\n\n".join(blocks)


VIDEO_API_KEYS = {"fal": "FAL_KEY", "replicate": "REPLICATE_API_TOKEN"}


def positive_env_seconds(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except ValueError as exc:
        raise YoyoError(f"{name} must be a positive finite number") from exc
    if not math.isfinite(value) or value <= 0:
        raise YoyoError(f"{name} must be a positive finite number")
    return value


class TaskTimeoutAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        namespace._timeout_explicit = True


def timeout_is_explicit(args: argparse.Namespace) -> bool:
    if hasattr(args, "_timeout_explicit"):
        return bool(args._timeout_explicit)
    if "YOYO_TIMEOUT" in os.environ:
        return True
    raw = getattr(args, "_raw_argv", None)
    if raw is not None:
        return any(value == "--timeout" or value.startswith("--timeout=") for value in raw)
    # Programmatic callers (doctor probes) supply their own bounded timeout.
    return hasattr(args, "timeout")


def default_timeout() -> float:
    """The task deadline argparse applies; explicit environment budgets stay hard."""
    key = "YOYO_TIMEOUT" if "YOYO_TIMEOUT" in os.environ else "YOYO_SOFT_TIMEOUT"
    return positive_env_seconds(key, DEFAULT_TIMEOUT_SECONDS)


def timeout_default_text() -> str:
    """The same budget as help text names it: seconds, whole ones without a `.0`.

    Help is built in the same process as the default, so both read one value.
    Quoting the constant instead advertised 14400s to a caller who had already
    exported YOYO_TIMEOUT=300 — a wrong number on the flag that kills the most
    runs, read by an agent with no other way to check it.
    """
    seconds = default_timeout()
    if seconds.is_integer():
        return f"{int(seconds)}s"
    return f"{seconds}s"
