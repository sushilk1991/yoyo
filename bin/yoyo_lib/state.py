"""Run-ledger and state-path storage helpers shared across modules."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import DEFAULT_STATE_DIR, YoyoError


def state_dir() -> Path:
    return Path(os.environ.get("YOYO_STATE_DIR", DEFAULT_STATE_DIR)).expanduser()


def sessions_path() -> Path:
    return state_dir() / "sessions.json"


def atomic_write_text(path: Path, text: str, *, make_parents: bool = True) -> None:
    """Replace path with text so a reader never sees a half-written file.

    The temp file sits beside the target (same filesystem, so os.replace is
    atomic) and is created 0600 by mkstemp. A crash mid-write leaves the old
    file intact and, at worst, an orphan temp file — never truncated JSON.
    """
    if make_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def runs_root() -> Path:
    return state_dir() / "runs"


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def validate_run_id(run_id: str) -> None:
    if not run_id or run_id in (".", "..") or "/" in run_id or "\\" in run_id or os.sep in run_id:
        raise YoyoError(f"Invalid run_id: {run_id!r}")


def run_dir_for(run_id: str) -> Path:
    validate_run_id(run_id)
    path = runs_root() / run_id
    if not path.is_dir():
        raise YoyoError(f"Unknown run_id: {run_id}")
    return path


def load_json_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def run_meta(run_dir: Path) -> dict[str, Any] | None:
    return load_json_file(run_dir / "meta.json")


def run_result(run_dir: Path) -> dict[str, Any] | None:
    return load_json_file(run_dir / "result.json")
