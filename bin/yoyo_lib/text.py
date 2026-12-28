"""Plain-text sanitizing and compact display formatting."""

from __future__ import annotations

import re
import signal
import unicodedata
from typing import Any


THREAD_EXCERPT_CHARS = 160


LONE_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def clean_text(text: Any) -> str:
    """text as valid UTF-8: lone surrogates (from JSON \\ud800 escapes or
    undecodable argv bytes) become U+FFFD instead of failing every later
    write and byte count."""
    return LONE_SURROGATE_RE.sub("\ufffd", str(text))


def _first_line(text: str, limit: int = THREAD_EXCERPT_CHARS) -> str:
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _utf8_head(text: str, max_bytes: int) -> str:
    return text.encode("utf-8")[: max(0, max_bytes)].decode("utf-8", errors="ignore")


def _nbytes(text: str) -> int:
    return len(text.encode("utf-8"))


def format_go_duration(seconds: float) -> str:
    """Seconds as a Go duration (agy --print-timeout uses time.ParseDuration)."""
    value = float(seconds)
    if value.is_integer():
        return f"{int(value)}s"
    return f"{value}s"


def signal_name(signum: Any) -> str:
    try:
        return signal.Signals(int(signum)).name
    except (ValueError, TypeError):
        return f"signal {signum}"


_WATCH_ESCAPE_RE = re.compile(
    r"(?:\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$))"
    r"|(?:\x1b[P^_X].*?(?:\x1b\\|$))"
    r"|(?:[\x1b\x9b]\[[0-?]*[ -/]*[@-~])"
    r"|(?:\x9b[0-?]*[ -/]*[@-~])"
    r"|(?:\x1b[@-_])", re.DOTALL,
)


def _watch_text(text: str) -> str:
    # Remove terminal commands and invisible formatting, including clipboard OSC.
    text = _WATCH_ESCAPE_RE.sub("", text)
    return "".join(ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C"))


THREAD_WATCH_LINE_CHARS = 200


_TERMINAL_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?")
_TERMINAL_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_TERMINAL_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
_TERMINAL_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")


_BARE_HEADING_RE = re.compile(r"#+\s*[\w ]{0,30}")


def terminal_safe(text: str) -> str:
    """Agent text bound for a person's terminal, minus what the terminal would act on.

    Answers are untrusted: an escape sequence in one could retitle the window,
    clear the screen, or hide text. Newlines and tabs survive; other control
    characters and bidi overrides do not.
    """
    text = _TERMINAL_OSC_RE.sub("", str(text))
    text = _TERMINAL_CSI_RE.sub("", text)
    text = _TERMINAL_ESC_RE.sub("", text)
    return _TERMINAL_CONTROL_RE.sub("", text.replace("\r\n", "\n"))


def _clip(text: str, limit: int = THREAD_WATCH_LINE_CHARS) -> str:
    text = terminal_safe(text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _watch_duration(seconds: Any) -> str:
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return ""
    minutes, secs = divmod(total, 60)
    return f"{minutes}m{secs:02d}s" if minutes else f"{secs}s"


def _watch_excerpt(text: Any) -> str:
    """The first line worth reading: skips blank lines and bare markdown headings."""
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or _BARE_HEADING_RE.fullmatch(line):
            continue
        return _clip(line)
    return _clip(_first_line(str(text or "")))
