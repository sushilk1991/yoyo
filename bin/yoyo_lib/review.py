"""Review prompts, diff collection, and review call-argument helpers."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from .common import YoyoError, resolve_cwd, timeout_is_explicit


REVIEW_DIFF_PROMPT = """Review scope: {scope}.

The unified diff below is the focus of this review. The repository at {cwd} is
the source of truth: read surrounding code when the diff alone is ambiguous.
Report findings ordered by severity with file/line references. If you find no
issues, say so explicitly.

<diff>
{diff}
</diff>"""


REVIEW_SYNTHESIS_PROMPT = """You are consolidating {count} independent code reviews of the same diff, each
produced by a different AI agent. Merge them into one review with two sections:

1. CONSENSUS — findings raised by two or more reviewers (name the reviewers).
2. SINGLE-REVIEWER — findings raised by exactly one reviewer; worth attention but unconfirmed.

Drop pure style nits. If reviewers contradict each other, resolve the conflict
from the diff when possible, otherwise flag the disagreement explicitly.
Order findings by severity and keep file/line references.

<diff>
{diff}
</diff>

{reviews}"""


# Optional synthesis stances: a precision/recall dial the caller sets per call.
# Unanimous juries measurably cut false positives at the cost of recall; "any"
# maximizes recall for audits where a missed issue costs more than noise.
REVIEW_STANCE_PROMPTS: dict[str, str] = {
    "unanimous": """You are consolidating {count} independent code reviews of the same diff, each
produced by a different AI agent. Take the UNANIMOUS stance: report as findings
ONLY the issues that every reviewer independently raised — match by underlying
issue, not wording. This maximizes precision; treat it as the high-confidence
short list.

Then add a NOT UNANIMOUS section: one line per remaining finding with who
raised it, so nothing is silently dropped. Drop pure style nits. Order by
severity and keep file/line references.

<diff>
{diff}
</diff>

{reviews}""",
    "any": """You are consolidating {count} independent code reviews of the same diff, each
produced by a different AI agent. Take the ANY stance: include every distinct
issue raised by at least one reviewer — deduplicate by underlying issue, tag
each finding with how many reviewers raised it (agreement is signal, not
proof), and resolve contradictions from the diff when possible, otherwise flag
the disagreement explicitly. This maximizes recall for audits where a missed
issue costs more than noise. Drop pure style nits. Order by severity and keep
file/line references.

<diff>
{diff}
</diff>

{reviews}""",
}


def git_capture(cmd: list[str], cwd: Path) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, errors="replace")
    except FileNotFoundError as exc:
        raise YoyoError("git is required for yoyo review") from exc
    return proc.returncode, proc.stdout


def detect_review_base(cwd: Path) -> str:
    code, out = git_capture(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd)
    if code == 0 and out.strip():
        return out.strip()
    for candidate in ("main", "master"):
        code, _ = git_capture(["git", "rev-parse", "--verify", "--quiet", candidate], cwd)
        if code == 0:
            return candidate
    raise YoyoError("Could not detect a base branch; pass --base REF")


def collect_review_diff(cwd: Path, base: str | None) -> tuple[str, str, list[str]]:
    code, _ = git_capture(["git", "rev-parse", "--git-dir"], cwd)
    if code != 0:
        raise YoyoError(f"yoyo review requires a git repository at {cwd}")
    code, listed = git_capture(["git", "ls-files", "--others", "--exclude-standard"], cwd)
    untracked = [line for line in listed.splitlines() if line.strip()] if code == 0 else []
    code, diff = git_capture(["git", "diff", "HEAD"], cwd)
    if code == 0 and diff.strip():
        return diff, "uncommitted changes (git diff HEAD)", untracked
    resolved = base or detect_review_base(cwd)
    code, diff = git_capture(["git", "diff", f"{resolved}...HEAD"], cwd)
    if code != 0:
        raise YoyoError(f"git diff {resolved}...HEAD failed; pass a valid --base")
    if not diff.strip():
        hint = f" ({len(untracked)} untracked files exist; git add them to make them reviewable)" if untracked else ""
        raise YoyoError(f"Nothing to review: the working tree is clean and {resolved}...HEAD is empty{hint}")
    return diff, f"committed changes ({resolved}...HEAD)", untracked


def review_call_args(args: argparse.Namespace, agent_name: str, role: str | None, prompt_text: str, trace_suffix: str) -> argparse.Namespace:
    return argparse.Namespace(
        cwd=str(resolve_cwd(args.cwd)),
        agent=agent_name,
        role=role,
        read_only=True,
        caller=args.caller,
        trace_id=f"{args.trace_id}:{trace_suffix}",
        timeout=args.timeout,
        _timeout_explicit=timeout_is_explicit(args),
        max_input_bytes=args.max_input_bytes,
        max_output_bytes=args.max_output_bytes,
        model=args.model,
        effort=getattr(args, "effort", None) if getattr(args, "effort", None) is not None else ("medium" if role is None else None),
        agent_arg=None,
        session=None,
        session_info=None,
        dry_run=args.dry_run,
        quiet=args.quiet,
        idle_timeout=None,
        prompt=[prompt_text],
        file=[],
        skill=[],
        use_stdin_context=False,
    )
