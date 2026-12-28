"""Research lenses, prompts, and research call-argument helpers."""

from __future__ import annotations

import argparse
import re

from .common import resolve_cwd, timeout_is_explicit


# Each lens is a distinct investigative angle. The point of research is diverse
# perspectives, not a vote — so every researcher is told to go deep from ONE
# angle and ignore the others, and the synthesis surfaces the disagreement
# rather than averaging it away.
RESEARCH_LENSES: dict[str, str] = {
    "proponent": (
        "Research lens: PROPONENT. Build the strongest evidence-based case FOR the proposition in "
        "the question and surface the biggest opportunities. What does success look like, what is "
        "the upside, and under what conditions is this clearly the right move? Do not hedge toward "
        "balance — other researchers cover the downside."
    ),
    "skeptic": (
        "Research lens: SKEPTIC. Build the strongest case AGAINST. Hunt for failure modes, hidden "
        "costs, risks, and the conditions under which this would be a mistake. Find who has tried "
        "something similar and failed, and why. Be specific and evidence-led, not merely cynical."
    ),
    "analyst": (
        "Research lens: ANALYST (first principles). Establish the load-bearing facts and "
        "fundamentals from primary sources. Separate what is actually known from what is assumed or "
        "asserted, and quantify wherever possible — show your numbers and where they came from."
    ),
    "explorer": (
        "Research lens: EXPLORER (prior art and alternatives). Map the landscape: comparable "
        "approaches, prior art, and alternatives that may not yet be on the table. For each, note "
        "what its adopters chose it for and what they traded away."
    ),
    "pragmatist": (
        "Research lens: PRAGMATIST (execution). Focus on how this would actually get done: concrete "
        "steps, effort, dependencies, cost, and the realistic path with its tradeoffs. Distinguish "
        "the cheap reversible first move from the expensive irreversible one."
    ),
}


RESEARCH_DEFAULT_LENSES = "proponent,skeptic,analyst,explorer,pragmatist"


def research_lens_preamble(name: str, freeform: bool = False) -> str:
    preset = RESEARCH_LENSES.get(name)
    if preset:
        return preset
    # Free-text lens (--lens "..."): the caller wrote the full investigative
    # angle; use it verbatim so nothing is forced through a canned template.
    if freeform:
        return f"Research lens: {name.strip()}"
    # Unknown --lenses name -> treat the string as an ad-hoc angle so callers
    # can research any domain-specific lens (e.g. --lenses "regulatory,market").
    return (
        f"Research lens: {name.upper()}. Investigate the question specifically through the lens of "
        f"{name}: what does this angle reveal that a generic answer would miss? Stay in this lens "
        f"and go deep rather than broad."
    )


def research_lens_label(name: str, index: int) -> str:
    """A short, trace-safe label for a lens (free-text lenses get a slug)."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-")[:24].rstrip("-")
    return slug or f"lens{index + 1}"


RESEARCH_BRIEF_PROMPT = """You are one of several independent researchers investigating the same
question, each assigned a DIFFERENT lens so the group surfaces genuinely diverse perspectives. Stay
in your lens — do not try to be balanced or cover every angle; the others are handled by other
researchers. Going deep from one angle is the whole point.

{lens}

Question / topic:
{topic}{context}

Investigate thoroughly with whatever sources you can reach — the repository at {cwd}, web search,
documentation, code, and primary sources. Do not invent facts: every finding must trace to evidence
you can name. This is investigation only; do not modify files.

Return concise sections:
- Key findings (each with the evidence or source that backs it)
- Strongest point from this lens
- Confidence, and what would change your view
- Open questions this lens raises"""


RESEARCH_SYNTHESIS_PROMPT = """You are synthesizing {count} independent research perspectives on the
same question, each produced by a different agent working from a different lens. The goal is to
inform a decision about what to do next — surface the diversity, do not flatten it into bland
consensus.

Question / topic:
{topic}

Write a decision brief with these sections:
1. CONVERGENCE — points that two or more perspectives independently support (name them); treat
   these as higher-confidence.
2. TENSION — where perspectives genuinely disagree or trade off. This is the most important
   section: state each side, who argued it, and what evidence would settle it.
3. KEY EVIDENCE — the most load-bearing facts and sources surfaced, with their origin. Flag
   anything asserted without support.
4. OPEN QUESTIONS — what remains unknown or unverified before a confident decision.
5. OPTIONS & NEXT STEPS — 2-4 distinct paths forward, each with its main tradeoff, plus the
   smallest next action that would most reduce the remaining uncertainty.

Attribute claims to the lens/agent that raised them. Do not invent findings no perspective raised.

{perspectives}"""


def research_call_args(args: argparse.Namespace, agent_name: str, prompt_text: str, trace_suffix: str) -> argparse.Namespace:
    return argparse.Namespace(
        cwd=str(resolve_cwd(args.cwd)),
        agent=agent_name,
        role=None,
        read_only=args.read_only,
        caller=args.caller,
        trace_id=f"{args.trace_id}:{trace_suffix}",
        timeout=args.timeout,
        _timeout_explicit=timeout_is_explicit(args),
        max_input_bytes=args.max_input_bytes,
        max_output_bytes=args.max_output_bytes,
        model=args.model,
        effort=getattr(args, "effort", None),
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
