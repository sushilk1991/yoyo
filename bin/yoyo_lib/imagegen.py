"""Image-generation validation/prompt helpers shared with videogen."""

from __future__ import annotations

import argparse
import math
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from .common import (
    DEFAULT_MAX_INPUT_BYTES,
    AgentSpec,
    YoyoError,
    resolve_cwd,
    timeout_is_explicit,
)


IMAGE_MAGIC: dict[str, bytes] = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".webp": b"RIFF",
}
IMAGE_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
IMAGE_SIZE_RE = re.compile(r"^\d{2,4}x\d{2,4}$")
MIN_IMAGE_BYTES = 1024

# `imagegen --agent auto` order: the better renderer for yoyo's diagram and
# explainer work first, the other subscription as its backup. Codex leads on
# label text and layout fidelity; Muse is faster and comparable on photoreal
# scenes (docs/compatibility/2026-12-07-imagegen-muse.md). A machine reorders
# it with YOYO_IMAGEGEN_AGENTS.
IMAGEGEN_AUTO_ORDER = ("codex", "muse")

# Each vendor names its image tool differently and leaves the file elsewhere.
IMAGEGEN_TOOL_HINTS: dict[str, tuple[str, str]] = {
    "codex": (
        "the imagegen skill's built-in image_gen tool, its preferred default mode — it needs no API key; "
        "do NOT use the scripts/image_gen.py CLI fallback, which requires OPENAI_API_KEY",
        "the built-in tool saves under $CODEX_HOME/generated_images/; "
        "copy that file to the exact path above — the sandbox allows it",
    ),
    "muse": (
        "the image_generation tool; it takes no size or quality argument, so put the aspect ratio in its prompt; "
        "to edit, pass the reference image in image_paths",
        "the tool saves under generated_images/ in the workspace; copy that file to the exact path above",
    ),
}


def image_fingerprint(path: Path) -> tuple[bool, int, int]:
    try:
        stat = path.stat()
    except OSError:
        return (False, 0, 0)
    return (True, stat.st_size, stat.st_mtime_ns)


def sniff_image_format(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return None
    if header.startswith(IMAGE_MAGIC[".png"]):
        return "png"
    if header.startswith(IMAGE_MAGIC[".jpg"]):
        return "jpeg"
    if header.startswith(IMAGE_MAGIC[".webp"]) and header[8:12] == b"WEBP":
        return "webp"
    return None


def resolve_imagegen_out(args: argparse.Namespace) -> Path:
    out = Path(args.out).expanduser()
    if not out.is_absolute():
        out = resolve_cwd(args.cwd) / out
    suffix = out.suffix.lower()
    if suffix not in IMAGE_MAGIC:
        supported = ", ".join(sorted(set(IMAGE_MAGIC)))
        raise YoyoError(f"Unsupported image extension {suffix!r} for --out; use one of: {supported}")
    if not out.parent.is_dir():
        raise YoyoError(f"Output directory does not exist: {out.parent}")
    return out


def build_imagegen_prompt(args: argparse.Namespace, out: Path, edit_path: Path | None, flavor: str | None) -> str:
    tool, saved = IMAGEGEN_TOOL_HINTS.get(flavor or "", (None, None))
    parts = [
        "You are being called as an image-generation worker.",
        "Generate the requested image with your image-generation skill" + (f" ({tool})." if tool else "."),
        "Hard constraints:",
        "- Do NOT draw or render the image with code. No PIL/Pillow, no matplotlib, no SVG, no HTML/canvas, no ASCII art. "
        "A programmatically drawn image is a failure.",
        "- If no real image-generation tool is available, create nothing, state that clearly, and exit non-zero.",
        f"- Save the single final image to exactly this path: {out}",
    ]
    if saved:
        parts.append(f"  ({saved}).")
    parts.append("- After saving, verify the file exists at that path and report its byte size and dimensions.")
    if edit_path is not None:
        parts.append(f"Edit the existing image at {edit_path} (use your tool's edit mode with it as the reference input).")
    spec = [f"Image prompt:\n{args.prompt_text}"]
    if args.size:
        width, height = (int(part) for part in args.size.split("x"))
        divisor = math.gcd(width, height) or 1
        spec.append(f"Size: {args.size} (aspect ratio {width // divisor}:{height // divisor}).")
    if args.quality:
        spec.append(f"Quality: {args.quality}.")
    return "\n".join(parts) + "\n\n" + "\n".join(spec) + "\n"


def imagegen_exec_args(args: argparse.Namespace, agent: str, out: Path) -> argparse.Namespace:
    return argparse.Namespace(
        cwd=str(out.parent),
        agent=agent,
        role=None,
        read_only=False,
        caller=args.caller,
        trace_id=args.trace_id,
        timeout=args.timeout,
        _timeout_explicit=timeout_is_explicit(args),
        max_input_bytes=DEFAULT_MAX_INPUT_BYTES,
        max_output_bytes=args.max_output_bytes,
        model=args.model,
        agent_arg=args.agent_arg or [],
        session=None,
        session_info=None,
        dry_run=args.dry_run,
        json=args.json,
        quiet=args.quiet,
        idle_timeout=None,
        prompt=[],
        file=[],
        skill=[],
    )


def publish_image(staged: Path, out: Path) -> None:
    # Copy beside the target, then rename: a reader never sees half an image.
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex[:8]}{out.suffix}")
    try:
        shutil.copyfile(staged, tmp)
        os.replace(tmp, out)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def imagegen_candidates(args: argparse.Namespace, agents: dict[str, AgentSpec]) -> list[str]:
    if args.agent == "auto":
        if args.fallback is not None:
            raise YoyoError("--fallback needs a named --agent; --agent auto already falls back")
        if args.model or args.agent_arg:
            raise YoyoError("--model and --agent-arg are agent-specific; pass --agent NAME with them")
        configured = os.environ.get("YOYO_IMAGEGEN_AGENTS", "").strip()
        names = configured.split(",") if configured else list(IMAGEGEN_AUTO_ORDER)
    else:
        names = [args.agent] + (args.fallback.split(",") if args.fallback is not None else [])
    names = [name.strip() for name in names]
    if not all(names):
        raise YoyoError("imagegen agent lists need comma-separated agent names")
    for name in names:
        if name not in agents:
            known = ", ".join(sorted(agents))
            raise YoyoError(f"Unknown agent {name!r}. Known agents: {known}")
    return list(dict.fromkeys(names))


def imagegen_failure_detail(result: dict[str, Any]) -> str:
    if result.get("error"):
        return str(result["error"])
    if result.get("timed_out") or result.get("idle_timed_out"):
        return "timed out"
    text = str(result.get("stderr_plain") or result.get("stderr") or result.get("stdout") or "")
    last = next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")
    return f"exit {result.get('exit_code', 1)}" + (f": {last[:200]}" if last else "")
