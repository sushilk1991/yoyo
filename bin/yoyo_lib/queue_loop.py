"""Loop prompt/state/queue verification helpers (no agent execution)."""

from __future__ import annotations

import argparse
import fcntl
import os
import re
from pathlib import Path

from .common import (
    AgentSpec,
    DEFAULT_MAX_INPUT_BYTES,
    YoyoError,
    eprint,
    read_input_file,
    resolve_cwd,
    timeout_is_explicit,
)


LOOP_PROTOCOL = """=== LOOP PROTOCOL (yoyo loop) ===
You are one iteration of a fresh-context loop. You have NO memory of prior
iterations; the state file is your only continuity.

State file: {state_path}
1. Read the state file FIRST. It records the goal, done work, and next step.
2. Do ONE meaningful increment of work this iteration. Keep this session small.
3. Before ending, REWRITE the state file: goal, what is done (terse list),
   exactly what the next iteration should do first, and any gotchas learned.
4. When the overall goal is fully complete and verified, write a line
   containing exactly "STATUS: DONE" in the state file.
=== END LOOP PROTOCOL ===

TASK:
{task}"""


# Kept out of the protocol header on purpose: the counter changes every
# iteration, and anything before it can never be a stable, cacheable prompt
# prefix across iterations. It rides at the end of the iteration prompt.
LOOP_POSITION = "Loop position: iteration {iteration} of at most {max_iter}."


LOOP_STATE_SEED = """# yoyo loop state

GOAL:
{task}

DONE:
(nothing yet)

NEXT:
Start from scratch.
"""


# Re-read every iteration, never rewritten — the standing spec that fights goal
# drift when the mutable state file's lossy summaries shed the original
# constraints. Prepended ahead of the loop protocol so it anchors each fresh
# context.
LOOP_SPEC_BLOCK = """=== STANDING SPEC (immutable; defines the goal and constraints; re-read every iteration; DO NOT edit) ===
{spec}
=== END STANDING SPEC ==="""


# Shared context a fresh iteration would otherwise re-derive (repo map,
# conventions, build/test commands, prior findings). Written by the caller —
# typically one agent call before the loop — re-read every iteration, and
# never rewritten by the worker. Injected in the stable prefix region: its
# content should not change during a loop, so it can prefix-cache.
LOOP_BRIEF_BLOCK = """=== BACKGROUND BRIEF (shared knowledge; re-read every iteration; DO NOT edit) ===
{brief}
=== END BACKGROUND BRIEF ===
The brief is context gathered before this loop started. Trust it as a starting
point, verify against the worktree when it matters, and do not spend the
iteration re-deriving what it already records."""


# The queue file is the loop's work list. The worker edits it (checking items
# off); yoyo only counts unchecked boxes when DONE is claimed — mechanical
# file inspection like a gate, never grading prose. Injected near the prompt
# tail because its content changes every iteration.
LOOP_QUEUE_BLOCK = """=== WORK QUEUE (file: {queue_path}) ===
{queue}
=== END WORK QUEUE ===
Queue rules: this iteration, pick exactly ONE unchecked item ("- [ ]") —
normally the first — and complete it. Then edit the queue file to mark that
item "- [x]". Never check off an item you did not complete this iteration.
STATUS: DONE is only accepted once every queue item is checked."""


def loop_task_text(args: argparse.Namespace) -> str:
    if args.input and args.prompt:
        raise YoyoError("Pass the loop task as positional text or --input, not both")
    if args.input:
        path = Path(args.input).expanduser()
        if not path.is_absolute():
            path = resolve_cwd(args.cwd) / path
        if not path.is_file():
            raise YoyoError(f"Loop task file not found: {path}")
        task, _, _ = read_input_file(path, args.max_input_bytes)
    else:
        task = " ".join(args.prompt)
    if not task.strip():
        raise YoyoError("yoyo loop requires a task; pass text or --input FILE")
    return task.strip()


def resolve_loop_state_path(args: argparse.Namespace) -> Path:
    state = Path(args.state).expanduser()
    if not state.is_absolute():
        state = resolve_cwd(args.cwd) / state
    if state.exists() and not state.is_file():
        raise YoyoError(f"Loop state path is not a file: {state}")
    return state


def loop_task_sidecar(state_path: Path) -> Path:
    return state_path.with_name(state_path.name + ".task")


def guard_loop_state_task(state_path: Path, task: str) -> None:
    """Refuse to reuse a state file recorded for a different task.

    The sidecar holds the task verbatim because the agent rewrites the state
    file itself, so the GOAL section in the state body cannot be trusted to
    stay literal. A state file without a sidecar (hand-crafted) is accepted
    and adopted when the loop seeds its metadata.
    """
    if not state_path.exists():
        return
    try:
        recorded = loop_task_sidecar(state_path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return
    if recorded and recorded != task:
        raise YoyoError(
            f"State file {state_path} belongs to a different loop task ({recorded[:80]!r}). "
            "Pass --state with a new path, or delete the state file and its .task sidecar to start over."
        )


def acquire_loop_lock(state_path: Path) -> int:
    """flock an adjacent lockfile so two loops cannot interleave one state file.

    flock rather than a pid file: the kernel drops the lock when the holding
    process dies, so stale locks cannot exist and there is no reclaim step to
    race on. The lockfile itself is left in place by design — unlinking it
    would reintroduce an inode-swap race between a finishing and a starting
    loop. The pid inside is informational, for the lockout error message only.
    """
    lock_path = state_path.with_name(state_path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            holder = lock_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            holder = ""
        os.close(fd)
        suffix = f" (pid {holder})" if holder else ""
        raise YoyoError(
            f"Another loop{suffix} is already running against {state_path}; "
            "stop it or pass a different --state path"
        )
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode("ascii"))
    return fd


def loop_state_done(state_path: Path) -> bool:
    try:
        text = state_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    # Exact-line match: the seeded GOAL embeds the task verbatim, so a task
    # that merely mentions STATUS: DONE must not stop the loop at iteration 1.
    return any(line.strip() == "STATUS: DONE" for line in text.splitlines())


def resolve_loop_spec_path(args: argparse.Namespace) -> Path | None:
    if not getattr(args, "spec", None):
        return None
    path = Path(args.spec).expanduser()
    if not path.is_absolute():
        path = resolve_cwd(args.cwd) / path
    if not path.is_file():
        raise YoyoError(f"--spec file not found: {path}")
    return path


def read_loop_spec(spec_path: Path | None, max_bytes: int) -> str | None:
    """Read the standing spec fresh (so edits are picked up) under the byte cap."""
    if spec_path is None:
        return None
    text, _, _ = read_input_file(spec_path, max_bytes)
    return text.strip()


def resolve_loop_brief_path(args: argparse.Namespace) -> Path | None:
    if not getattr(args, "brief", None):
        return None
    path = Path(args.brief).expanduser()
    if not path.is_absolute():
        path = resolve_cwd(args.cwd) / path
    if not path.is_file():
        raise YoyoError(f"--brief file not found: {path}")
    return path


def read_loop_brief(brief_path: Path | None, max_bytes: int) -> str | None:
    """Read the shared brief fresh (so a caller-side regeneration is picked up).

    A transient read failure skips the block for this iteration instead of
    killing a possibly long-running loop.
    """
    if brief_path is None:
        return None
    try:
        text, _, _ = read_input_file(brief_path, max_bytes)
    except OSError as exc:
        eprint(f"warning: brief file unreadable this iteration ({exc}); omitting the brief block")
        return None
    return text.strip()


QUEUE_ITEM_RE = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(\S.*)$")
QUEUE_FENCE_RE = re.compile(r"(`{3,}|~{3,})(.*)")


def parse_queue_items(text: str) -> list[tuple[bool, str]]:
    """Checklist items as (checked, text) pairs; every other line is free text.

    Fenced code blocks are skipped so example checklists in the queue's prose
    can neither block DONE forever nor count as real work.
    """
    items: list[tuple[bool, str]] = []
    fence = ""
    for line in text.splitlines():
        marker = QUEUE_FENCE_RE.match(line.lstrip())
        if marker:
            delimiter, suffix = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter[0] == fence[0] and len(delimiter) >= len(fence) and not suffix.strip():
                fence = ""
            continue
        if fence:
            continue
        match = QUEUE_ITEM_RE.match(line)
        if match:
            items.append((match.group(1).lower() == "x", match.group(2).strip()))
    return items


def unchecked_queue_or_error(queue_path: Path) -> tuple[list[str] | None, str | None]:
    """Full, uncapped queue read for DONE verification — fails closed.

    The prompt-injection read is capped by --max-input-bytes, but verification
    must see the whole file: a truncated or unreadable queue, or one the
    worker rewrote without any checklist items, must reject DONE rather than
    silently pass it.
    """
    try:
        text = queue_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"the queue file could not be read ({exc})"
    items = parse_queue_items(text)
    if not items:
        return None, "the queue file no longer contains any checklist items"
    return [item for checked, item in items if not checked], None


def resolve_loop_queue_path(args: argparse.Namespace) -> Path | None:
    if not getattr(args, "queue", None):
        return None
    path = Path(args.queue).expanduser()
    if not path.is_absolute():
        path = resolve_cwd(args.cwd) / path
    if not path.is_file():
        raise YoyoError(f"--queue file not found: {path}")
    text, _, _ = read_input_file(path, DEFAULT_MAX_INPUT_BYTES)
    if not parse_queue_items(text):
        raise YoyoError(f"--queue file has no checklist items (lines like '- [ ] task'): {path}")
    return path


def read_loop_queue(queue_path: Path | None, max_bytes: int) -> str | None:
    """Read the queue fresh each iteration — the worker checks items off in it.

    A transient read failure (worker renaming the file mid-write, non-atomic
    regeneration) skips the block for this iteration instead of killing the
    loop; DONE verification still fails closed on its own uncapped read.
    """
    if queue_path is None:
        return None
    try:
        text, _, _ = read_input_file(queue_path, max_bytes)
    except OSError as exc:
        eprint(f"warning: queue file unreadable this iteration ({exc}); omitting the queue block")
        return None
    return text.strip()


# Check output lands in the state file; keep failure evidence bounded so it
# cannot dominate every later iteration's context.
LOOP_CHECK_MAX_CHARS = 8000
LOOP_CHECK_TIMEOUT_EXIT = 124


def _check_output(path: Path, limit: int) -> str:
    # Test commands usually print the diagnosis last. Preserve that tail when
    # noisy build output exceeds the state file's evidence budget.
    with path.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - limit))
        text = handle.read(limit).decode("utf-8", errors="replace")
    if size > limit:
        return f"[...showing last {limit} bytes]\n{text}"
    return text


def format_queue_rejection(queue_path: Path, remaining: list[str]) -> str:
    preview = "\n".join(f"- [ ] {item}" for item in remaining[:10])
    extra = f"\n(+{len(remaining) - 10} more)" if len(remaining) > 10 else ""
    return (
        "## VERIFICATION REJECTED — your STATUS: DONE was not accepted\n"
        f"The work queue {queue_path} still has {len(remaining)} unchecked item(s):\n"
        f"{preview}{extra}\n"
        "Complete every queue item (checking each off as you go) before declaring done."
    )


def reject_loop_done(state_path: Path, feedback: str) -> None:
    """Strip the worker's false STATUS: DONE and append why it was rejected."""
    try:
        text = state_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    kept = [line for line in text.splitlines() if line.strip() != "STATUS: DONE"]
    body = "\n".join(kept).rstrip()
    state_path.write_text(body + "\n\n" + feedback + "\n", encoding="utf-8")


def loop_iteration_args(
    args: argparse.Namespace,
    iteration: int,
    spec: AgentSpec,
    task: str,
    state_path: Path,
    spec_text: str | None = None,
    agent_name: str | None = None,
    queue_path: Path | None = None,
    queue_text: str | None = None,
    brief_text: str | None = None,
) -> argparse.Namespace:
    # Stable blocks first, per-iteration content last: everything before the
    # queue block is byte-identical across iterations, so it can prefix-cache.
    parts: list[str] = []
    if spec_text:
        parts.append(LOOP_SPEC_BLOCK.format(spec=spec_text))
    if brief_text:
        parts.append(LOOP_BRIEF_BLOCK.format(brief=brief_text))
    parts.append(LOOP_PROTOCOL.format(state_path=state_path, task=task))
    if getattr(args, "verify", None):
        # Keep the caller's acceptance criterion stable across fresh contexts.
        parts.append(f"Completion check (run by yoyo after STATUS: DONE): {args.verify}\n"
                     "Fix the work when this fails; do not weaken the check to make it pass.")
    if queue_path is not None and queue_text:
        parts.append(LOOP_QUEUE_BLOCK.format(queue_path=queue_path, queue=queue_text))
    parts.append(LOOP_POSITION.format(iteration=iteration, max_iter=args.max_iter))
    body = "\n\n".join(parts)
    return argparse.Namespace(
        cwd=str(resolve_cwd(args.cwd)),
        agent=agent_name or args.agent,
        role="worker",
        read_only=args.read_only,
        caller=args.caller,
        trace_id=f"{args.trace_id}:{iteration}",
        timeout=args.timeout,
        _timeout_explicit=timeout_is_explicit(args),
        max_input_bytes=args.max_input_bytes,
        max_output_bytes=args.max_output_bytes,
        model=args.model,
        effort=getattr(args, "effort", None),
        agent_arg=list(args.agent_arg or []),
        session=None,
        session_info=None,
        dry_run=args.dry_run,
        quiet=args.quiet,
        idle_timeout=args.idle_timeout,
        prompt=[body],
        file=[],
        skill=list(args.skill or []),
        use_stdin_context=False,
    )
