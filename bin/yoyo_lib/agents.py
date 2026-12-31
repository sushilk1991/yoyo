"""Agent registry loading and per-flavor command construction."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
from pathlib import Path

from .common import (
    AGY_PRINT_TIMEOUT_MARGIN_SECONDS,
    AGY_PROMPT_SENTINEL,
    GROK_READ_ONLY_DISALLOWED_TOOLS,
    GROK_READ_ONLY_TOOLS,
    _CLAUDE_READ_ONLY_DENIED,
    _CLAUDE_READ_ONLY_TOOLS,
    _MUSE_PROMPT_FILE,
    _MUSE_READ_ONLY_TOOLS,
    DEFAULT_AGENTS,
    DEFAULT_ROLE_EFFORT,
    DEFAULT_TIMEOUT_SECONDS,
    AgentSpec,
    YoyoError,
    _stdin_isatty,
    _stdin_pending,
    _stdin_wait_seconds,
    config_path,
    resolve_cwd,
)
from .text import format_go_duration


def default_buffers_output(name: str) -> bool:
    """Whether a built-in of this name is known to buffer until it exits.

    An override in agents.json or a YOYO_AGENT_* variable nearly always
    points at the same binary through a wrapper, so the measured fact
    survives the override; a config can still say otherwise outright.
    """
    spec = DEFAULT_AGENTS.get(name)
    return bool(spec and spec.buffers_output)


def load_configured_agents() -> dict[str, AgentSpec]:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise YoyoError(f"Could not read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise YoyoError(f"Invalid JSON in {path}: {exc}") from exc

    agents: dict[str, AgentSpec] = {}
    for name, raw in data.get("agents", {}).items():
        read_only_args: list[str] = []
        full_access_args: list[str] = []
        flavor: str | None = None
        buffers_output = default_buffers_output(name)
        if isinstance(raw, str):
            command = shlex.split(raw)
        elif isinstance(raw, dict) and isinstance(raw.get("command"), list):
            command = [str(part) for part in raw["command"]]
            read_only_args = [str(part) for part in raw.get("read_only_args", [])]
            full_access_args = [str(part) for part in raw.get("full_access_args", [])]
            flavor = raw.get("kind")
            if flavor is not None:
                flavor = str(flavor)
            if "buffers_output" in raw:
                buffers_output = bool(raw["buffers_output"])
        else:
            raise YoyoError(f"Invalid agent config for {name!r}; use a string or {{\"command\": [...]}}")
        if not command:
            raise YoyoError(f"Agent {name!r} has an empty command")
        agents[name] = AgentSpec(
            name, command, flavor=flavor, read_only_args=read_only_args,
            full_access_args=full_access_args, buffers_output=buffers_output,
        )
    return agents


def load_agents() -> dict[str, AgentSpec]:
    agents = dict(DEFAULT_AGENTS)
    agents.update(load_configured_agents())

    for key, value in os.environ.items():
        if key.startswith("YOYO_AGENT_") and value.strip():
            name = key.removeprefix("YOYO_AGENT_").lower().replace("_", "-")
            agents[name] = AgentSpec(name, shlex.split(value), buffers_output=default_buffers_output(name))
    return agents


def _muse_args(args: argparse.Namespace) -> list[str]:
    # One-shot runs retain native authentication and avoid a second session ledger.
    flags = ["--workspace", str(resolve_cwd(args.cwd)), "--prompt-file", _MUSE_PROMPT_FILE, "--no-session-log"]

    # Restrict the advertised tools as well as workspace writes/shell; no MCP bypass.
    if args.read_only:
        toolset = json.dumps(_MUSE_READ_ONLY_TOOLS, separators=(",", ":"))
        return flags + ["--disable-write", "--disable-shell", "-c", f"run.toolset={toolset}"]

    # Unattended workers load project guidance but keep Muse's default sandbox.
    return flags + ["--trust-workspace", "--disable-approval"]


def _muse_prompt_cmd(cmd: list[str], prompt: str, tmpdir: Path) -> list[str]:
    # Rendered prompt -> private regular file -> Muse; no argv-size or stdin ambiguity.
    path = tmpdir / "muse-prompt.txt"
    path.write_text(prompt, encoding="utf-8")
    return [str(path) if part == _MUSE_PROMPT_FILE else part for part in cmd]


def resolve_effort(args: argparse.Namespace) -> str | None:
    """Resolve effective reasoning effort for a call, or None to inherit CLI defaults."""
    explicit = getattr(args, "effort", None)
    if explicit == "inherit":
        return None
    if explicit is not None:
        return str(explicit)
    role = getattr(args, "role", None)
    return DEFAULT_ROLE_EFFORT.get(role) if isinstance(role, str) else None


def _agent_arg_sets_effort(spec: AgentSpec, agent_args: list[str] | None) -> bool:
    """True when raw --agent-arg already sets effort for a CLI that rejects duplicates."""
    if not agent_args or spec.flavor != "muse":
        return False
    for item in agent_args:
        if (
            item in ("--reasoning-effort", "--effort")
            or item.startswith("--reasoning-effort=")
            or item.startswith("--effort=")
            or item.startswith("reasoning_effort=")
        ):
            return True
    return False


CODEX_ISOLATION_CONFIG = (
    "skills.include_instructions=false",
    "project_doc_max_bytes=0",
    "include_permissions_instructions=false",
    "include_apps_instructions=false",
    "include_collaboration_mode_instructions=false",
    "include_environment_context=false",
)


def codex_home(env: dict[str, str] | None = None) -> str | None:
    """Opt-in CODEX_HOME for codex calls; fail loud on an invalid explicit value."""
    source = os.environ if env is None else env
    raw = source.get("YOYO_CODEX_HOME")
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        raise YoyoError(f"YOYO_CODEX_HOME must be an absolute path: {value}")
    if not path.is_dir():
        raise YoyoError(f"YOYO_CODEX_HOME is not an existing directory: {value}")
    return value


def codex_child_env(env: dict[str, str]) -> dict[str, str]:
    """Return the child environment with an opted-in CODEX_HOME applied."""
    home = codex_home(env)
    if home is None:
        return env
    child = dict(env)
    child["CODEX_HOME"] = home
    return child


def command_for_agent(
    spec: AgentSpec,
    args: argparse.Namespace,
    codex_output_file: str | None = None,
) -> list[str]:
    cmd = list(spec.command)
    cwd = str(resolve_cwd(args.cwd))
    session_info = getattr(args, "session_info", None)
    session_mode = session_info.get("mode") if isinstance(session_info, dict) else None
    session_backend_id = session_info.get("backend_id") if isinstance(session_info, dict) else None
    codex_exec_command = len(spec.command) >= 2 and spec.command[1] == "exec"
    effort = resolve_effort(args)
    lean_read_only = bool(args.read_only) and not bool(getattr(args, "raw", False))

    # Each branch only builds the flavor-specific flags. The shared tail
    # (--model, raw --agent-arg passthrough, and the trailing prompt/stdin
    # sentinel) is applied once below so a new agent cannot silently drop it.
    if spec.flavor == "codex":
        codex_home()
        codex_bin = spec.command[0]
        cmd = [codex_bin] if codex_exec_command else list(spec.command)
        if session_info:
            cmd = [part for part in cmd if part != "--ephemeral"]
        if not args.read_only:
            cmd.extend(["--ask-for-approval", "never"])
        cmd.append("exec")
        if session_info and session_mode == "resume":
            # `codex exec resume` rejects --color/-C/--sandbox; the process
            # cwd is already set by yoyo and the sandbox goes through -c.
            sandbox_mode = "read-only" if args.read_only else "danger-full-access"
            cmd.extend(["resume", str(session_backend_id), "--skip-git-repo-check"])
            cmd.extend(["-c", f'sandbox_mode="{sandbox_mode}"'])
        else:
            if codex_exec_command and len(spec.command) > 2:
                cmd.extend(part for part in spec.command[2:] if part != "--ephemeral")
            cmd.extend(["--skip-git-repo-check"])
            if not session_info:
                cmd.append("--ephemeral")
            cmd.extend(["--color", "never", "-C", cwd])
            if args.read_only:
                cmd.extend(["--sandbox", "read-only"])
            else:
                cmd.extend(["--sandbox", "danger-full-access"])
        if codex_output_file:
            cmd.extend(["--output-last-message", codex_output_file])
        if "--json" not in cmd:
            cmd.append("--json")
        if effort:
            cmd.extend(["-c", f"model_reasoning_effort={effort}"])
        if os.environ.get("YOYO_CODEX_ISOLATE") == "1":
            for setting in CODEX_ISOLATION_CONFIG:
                cmd.extend(["-c", setting])
    elif spec.flavor == "claude":
        # stream-json, as for cursor: every message and tool call lands in the
        # call's stdout capture as it happens (thread watch shows it, and a
        # killed run keeps what it wrote), and read_agent_stdout decodes the
        # answer from the final result event. Print mode requires --verbose
        # for stream-json.
        cmd.extend(["--output-format", "stream-json", "--verbose"])
        if session_info:
            cmd = [part for part in cmd if part != "--no-session-persistence"]
            if session_mode == "resume":
                cmd.extend(["--resume", str(session_backend_id)])
            else:
                cmd.extend(["--session-id", str(session_backend_id)])
        if args.read_only:
            # Restrict built-ins and MCP separately; --tools leaves MCP untouched.
            cmd.extend(["--tools", _CLAUDE_READ_ONLY_TOOLS, "--disallowedTools", _CLAUDE_READ_ONLY_DENIED])
            if lean_read_only:
                cmd.append("--disable-slash-commands")
        else:
            cmd.extend(["--permission-mode", "bypassPermissions"])
        if effort:
            cmd.extend(["--effort", effort])
    elif spec.flavor == "pi":
        if session_info:
            cmd = [part for part in cmd if part != "--no-session"]
            cmd.extend(["--session-id", str(session_backend_id)])
        if args.read_only:
            cmd.extend(["--tools", "read,grep,find,ls"])
        else:
            cmd.extend(["--tools", "read,grep,find,ls,bash,edit,write"])
    elif spec.flavor == "cursor":
        # --trust only applies to --print/headless mode.
        cmd.append("--trust")
        if args.read_only:
            cmd.extend(["--mode", "plan"])
        else:
            cmd.append("--force")
    elif spec.flavor == "agy":
        # agy reads the prompt as the value of -p (not stdin); execute_agent_call
        # swaps the sentinel for the real prompt and feeds empty stdin instead.
        # Print mode has its own wait clock (default 5m). Forward yoyo's
        # --timeout, plus a margin so yoyo's deadman is the one that fires,
        # or a long review is killed by agy while yoyo's clock is hours away.
        cmd = [spec.command[0], "-p", AGY_PROMPT_SENTINEL, "--add-dir", cwd]
        timeout = getattr(args, "timeout", None)
        if timeout is None or float(timeout) <= 0:
            timeout = DEFAULT_TIMEOUT_SECONDS
        cmd.extend(["--print-timeout", format_go_duration(float(timeout) + AGY_PRINT_TIMEOUT_MARGIN_SECONDS)])
        if args.read_only:
            # Measured on agy 1.1.27: `--mode plan` is a prompt-level directive,
            # and `--dangerously-skip-permissions` auto-approves the write
            # tools underneath it — a --read-only worker wrote its file to
            # disk. What holds is headless mode itself: a tool that needs a
            # permission it cannot prompt for is auto-denied. So read-only
            # drops the skip flag, keeps plan mode (the agent plans instead of
            # calling a write tool, so it answers rather than dying on a
            # denial — see agy_silent_exit_note), and adds --sandbox so a
            # command the user allowlisted in agy's own settings.json still
            # cannot write to the tree (measured: `touch` → Operation not
            # permitted). Reads (list_dir, view_file, grep_search) need no
            # permission and work as before.
            cmd.extend(["--mode", "plan", "--sandbox"])
            if lean_read_only:
                cmd.append("--disable-slash-commands")
        else:
            cmd.append("--dangerously-skip-permissions")
        if effort:
            cmd.extend(["--effort", effort])
    elif spec.flavor == "muse":
        cmd.extend(_muse_args(args))
        # muse exec rejects duplicate --reasoning-effort flags; skip the default
        # when the caller explicitly passed an effort flag through --agent-arg.
        if effort and (getattr(args, "effort", None) is not None or not _agent_arg_sets_effort(spec, getattr(args, "agent_arg", None))):
            cmd.extend(["--reasoning-effort", effort])
    elif spec.flavor == "grok":
        if args.read_only:
            # Measured on grok 1.0.13: `--permission-mode plan` blocks writes
            # but cancels the whole turn on the first denied call and returns
            # the preamble as the answer with exit 0 — a silent truncation.
            # `--sandbox read-only` reported itself applied and enforced
            # (Seatbelt) and the Write tool still landed a file. A headless
            # tool allowlist is what held: the model has no write, edit, or
            # shell tool, and a call to one returns an error it can report
            # instead of a cancelled turn. The allowlist does not strip the
            # MCP meta-tools (grok's docs: "MCP meta-tools remain available
            # unless denied"), so those go through --disallowed-tools, which
            # wins over --tools.
            cmd.extend([
                "--tools", GROK_READ_ONLY_TOOLS,
                "--disallowed-tools", GROK_READ_ONLY_DISALLOWED_TOOLS,
                "--permission-mode", "bypassPermissions",
            ])
        else:
            cmd.extend(["--permission-mode", "bypassPermissions"])
    else:
        if args.read_only and not spec.read_only_args:
            raise YoyoError(f"Agent {spec.name!r} has no configured read_only_args, so --read-only cannot be enforced")
        if args.read_only:
            cmd.extend(spec.read_only_args or [])
        else:
            cmd.extend(spec.full_access_args or [])

    if spec.flavor in ("codex", "claude", "pi", "cursor", "agy", "grok", "muse") and args.model:
        cmd.extend(["--model", args.model])
    cmd.extend(args.agent_arg or [])
    if spec.flavor == "codex":
        cmd.append("-")
    return cmd


def ask_wants_stdin(args: argparse.Namespace) -> bool:
    return (
        bool(getattr(args, "use_stdin_context", True))
        and not getattr(args, "no_stdin", False)
        and not _stdin_isatty()
    )


def read_background_stdin(args: argparse.Namespace) -> bytes | None:
    if not ask_wants_stdin(args) or not _stdin_pending(_stdin_wait_seconds(args)):
        return None

    limit = args.max_input_bytes
    stream = sys.stdin
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        size = min(65536, limit - total)
        try:
            if hasattr(stream, "buffer"):
                raw = stream.buffer.read(size)
            else:
                text = stream.read(size)
                raw = text.encode("utf-8", errors="replace")
        except (OSError, ValueError):
            break
        if not raw:
            break
        if len(raw) > size:
            raw = raw[:size]
        chunks.append(raw)
        total += len(raw)
    return b"".join(chunks)
