"""Video-generation protocol helpers: prompts, job records, HTTP routes."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from .common import (
    VERSION,
    VIDEO_API_KEYS,
    YoyoError,
    config_path,
    eprint,
    resolve_cwd,
)
from .imagegen import MIN_IMAGE_BYTES, publish_image
from .state import atomic_write_text, load_json_file, run_meta, runs_root


# --- videogen ---------------------------------------------------------------
# The same shape as imagegen, with one difference that drives the rest: every
# generate call is a paid render that outlives a minute, so the job id is
# recorded in the run ledger the moment it exists, `--resume RUN_ID` only ever
# fetches that job, and no route moves to another vendor once a job exists.
VIDEO_RATIOS = ("16:9", "9:16", "4:3", "3:4", "1:1", "21:9")
VIDEO_REF_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
VIDEO_DURATION_TOLERANCE_S = 1.5
VIDEO_RATIO_TOLERANCE = 0.03
MUSE_VIDEO_DURATION = (4, 30)
MUSE_VIDEO_MAX_IMAGES = 20
VIDEOGEN_RECORD = "videogen.json"
VIDEO_JOB_FILE = "job_id.txt"
VIDEO_JOB_RE = re.compile(r"^JOB_ID:\s*([A-Za-z0-9_.:-]{1,200})\s*$", re.MULTILINE)
FAL_QUEUE_URL = "https://queue.fal.run"
REPLICATE_API_URL = "https://api.replicate.com/v1"
# Owner decision (18 Dec 2026): Replicate is for the cheap MiniMax H3 models only.
REPLICATE_MODELS = ("minimax/h3-highspeed", "minimax/h3-lite")
REPLICATE_MODEL = REPLICATE_MODELS[0]  # default when neither --model nor YOYO_REPLICATE_MODEL names one
REPLICATE_DATA_URI_BYTES = 256 * 1024  # Replicate: data URIs for small files, the Files API above that


# Routes yoyo drives itself (HTTP or a local CLI), not delegated agents.
VIDEO_ROUTES = ("fal", "flow", "replicate")
VIDEO_AUTO_ORDER = ("muse", "flow", "replicate")
FLOW_MODEL = "veo-lite"
FLOW_LENGTHS = (4, 6, 8)
FLOW_RATIOS = ("16:9", "9:16")
# flowctl exits that mean nothing was submitted: usage or a refused spend,
# signed out, browser down, busy. Any other failure may have made a paid clip.
FLOW_NO_JOB_EXITS = (2, 3, 6, 7)


def probe_video(path: Path) -> dict[str, Any]:
    """What ffprobe says the file is; YoyoError when it is not a video."""
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60, check=False)
        data = json.loads(proc.stdout or "{}") if proc.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        raise YoyoError(f"ffprobe could not read {path}: {exc}") from exc
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise YoyoError(f"File at {path} has no video stream; it is not a playable clip")
    raw = (data.get("format") or {}).get("duration") or video.get("duration")
    try:
        duration = round(float(raw), 3)
    except (TypeError, ValueError):
        duration = None
    return {
        "duration_s": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "video_codec": video.get("codec_name"),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def video_mismatch(info: dict[str, Any], duration: int | None, ratio: str | None) -> str | None:
    """Why a real clip does not match the request, or None when it does."""
    problems = []
    if duration is not None:
        have = info.get("duration_s")
        if have is None or abs(have - duration) > VIDEO_DURATION_TOLERANCE_S:
            problems.append(f"duration {have}s, asked {duration}s (±{VIDEO_DURATION_TOLERANCE_S}s)")
    if ratio:
        rw, rh = (int(part) for part in ratio.split(":"))
        width, height = info.get("width") or 0, info.get("height") or 0
        if not height or abs(width / height - rw / rh) > VIDEO_RATIO_TOLERANCE * (rw / rh):
            problems.append(f"frame {width}x{height}, asked {ratio}")
    return "; ".join(problems) or None


def write_videogen_record(run_dir: Path | None, **fields: Any) -> None:
    """Merge fields into the run's videogen.json — the never-pay-twice record."""
    if run_dir is None:
        return
    path = run_dir / VIDEOGEN_RECORD
    record = load_json_file(path) or {}
    record.update(fields)
    try:
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2))
    except OSError as exc:
        eprint(f"yoyo videogen: could not record the job in {path}: {exc}")


def find_videogen_record(run_dir: Path) -> dict[str, Any] | None:
    """The job record for a run id: its own, or a background run's child call's."""
    record = load_json_file(run_dir / VIDEOGEN_RECORD)
    if record and record.get("job_id"):
        return record
    trace = (run_meta(run_dir) or {}).get("trace_id")
    if not trace:
        return None
    try:
        siblings = sorted(runs_root().iterdir(), reverse=True)
    except OSError:
        return None
    for sibling in siblings:
        if sibling == run_dir or (run_meta(sibling) or {}).get("trace_id") != trace:
            continue
        record = load_json_file(sibling / VIDEOGEN_RECORD)
        if record and record.get("job_id"):
            return record
    return None


class VideoJob:
    """The job id of one attempt, written to the ledger as soon as it is seen."""

    def __init__(self, fields: dict[str, Any], job_id: str | None = None) -> None:
        self.fields = fields
        self.job_id = job_id
        self.run_dir: Path | None = None
        self.lock = threading.Lock()

    def attach(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        write_videogen_record(run_dir, **self.fields, job_id=self.job_id, state="started")

    def note(self, job_id: str | None, **extra: Any) -> None:
        with self.lock:
            if not job_id or job_id == self.job_id:
                return
            self.job_id = job_id
            write_videogen_record(self.run_dir, job_id=job_id, state="rendering", **extra)
            if self.run_dir is not None:
                eprint(f"yoyo videogen: job {job_id} recorded; if this call dies, run: yoyo videogen --resume {self.run_dir.name}")

    def watch(self, path: Path, parse: Any = None) -> Any:
        """Poll a job file in a thread; parse(text) -> (job_id, extra record fields). Returns the stop function."""
        stop = threading.Event()

        def read() -> None:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return
            if parse is not None:
                job_id, extra = parse(text)
                self.note(job_id, **extra)
                return
            match = re.match(r"\s*(?:JOB_ID:\s*)?([A-Za-z0-9_.:-]{1,200})\s*$", text)
            self.note(match.group(1) if match else None)

        def loop() -> None:
            while not stop.wait(1.0):
                read()

        thread = threading.Thread(target=loop, daemon=True)
        thread.start()

        def finish() -> None:
            stop.set()
            thread.join(5)
            read()

        return finish

    def stamp(self, result: dict[str, Any]) -> dict[str, Any]:
        if self.job_id:
            result["job_id"] = self.job_id
        if self.run_dir is not None:
            result["run_id"] = self.run_dir.name
        return result


def resolve_video_path(raw: str, cwd: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else resolve_cwd(cwd) / path


def build_videogen_prompt(args: argparse.Namespace, target: Path, refs: list[Path], job_file: Path) -> str:
    settings = [f'ratio "{args.ratio}"']
    if args.duration is not None:
        settings.append(f"duration {args.duration}")
    if refs:
        settings.append("reference_image_paths " + json.dumps([str(ref) for ref in refs]))
    parts = [
        "You are being called as a video-generation worker.",
        "Make the requested clip with your video_generation tool (Meta's video model).",
        "Hard constraints:",
        '- Call video_generation with operation "generate" exactly ONCE. Each generate makes a new paid video: never call '
        "generate a second time for any reason, not to retry, not after an error, not to improve a weak result. "
        "Do not review frames or regenerate shots.",
        f"- The moment that call returns a job ID, write only the job ID to {job_file} before doing anything else.",
        '- If the call ends before the render finishes, call operation "status" with that job_id about every 20 seconds '
        'until it is finished, then operation "download" with the job_id.',
        "- Do NOT make the video with code: no ffmpeg slideshow, no Remotion, no programmatic or stitched video. "
        "If no video_generation tool is available, create nothing, state that clearly, and exit non-zero.",
        f"- Copy the single finished MP4 from generated_videos/ to exactly this path: {target}",
        "- Report the file's byte size, then end your reply with a line `JOB_ID: <the job id>`.",
        f"Call settings: {', '.join(settings)}.",
    ]
    if refs:
        names = ", ".join(f"@Image{index} is {ref.name}" for index, ref in enumerate(refs, 1))
        parts.append(f"Reference images, named in the prompt as @Image1, @Image2…: {names}.")
    return "\n".join(parts) + f"\n\nVideo prompt:\n{args.prompt_text}\n"


def build_video_resume_prompt(job_id: str, target: Path) -> str:
    return "\n".join([
        "You are being called as a video-download worker for a render that already exists.",
        f'Use your video_generation tool with only operation "status" and operation "download", job_id "{job_id}".',
        'Never call operation "generate": that makes a new paid video. If the job failed or is unknown, say so and exit non-zero.',
        '- Call "status" about every 20 seconds until the job is finished, then "download".',
        f"- Copy the downloaded MP4 from generated_videos/ to exactly this path: {target}",
        f"- Report the file's byte size, then end your reply with a line `JOB_ID: {job_id}`.",
    ]) + "\n"


def finish_video(result: dict[str, Any], staged: Path, out: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Verify the staged clip with ffprobe and publish it; never trust the worker's report.

    A real clip that misses the asked duration or shape is still published —
    it was paid for — but the result is unverified and carries the reason.
    """
    try:
        if not staged.is_file() or staged.stat().st_size < MIN_IMAGE_BYTES:
            raise YoyoError(f"Video not created: {out}")
        info = probe_video(staged)
        publish_image(staged, out)
    except (YoyoError, OSError) as exc:
        result["error"] = str(exc)
        return result
    mismatch = video_mismatch(info, args.duration, args.ratio)
    result.update(out=str(out), bytes=out.stat().st_size, video=info, verified=mismatch is None)
    if mismatch:
        result["error"] = f"clip does not match the request: {mismatch} (kept at {out})"
    return result


def staged_video(stage: Path, target: Path) -> Path:
    """The worker's copy, else the newest MP4 its tool left in generated_videos/."""
    if target.is_file():
        return target
    made = sorted((stage / "generated_videos").glob("*.mp4"), key=lambda p: p.stat().st_mtime)
    return made[-1] if made else target


def route_key(route: str) -> str:
    """A video API key from the environment, else from ~/.config/yoyo/<route>.env (which must be private)."""
    var = VIDEO_API_KEYS[route]
    key = os.environ.get(var, "").strip()
    path = config_path().parent / f"{route}.env"
    if not key and path.is_file():
        if path.stat().st_mode & 0o077:
            raise YoyoError(f"{path} is readable by other users; run: chmod 600 {path}")
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and name.strip() == var:
                key = value.strip().strip("\"'")
    if not key:
        raise YoyoError(f"--agent {route} needs an API key: set {var} or write {var}=... to {path} (chmod 600)")
    return key


def image_mime(ref: Path) -> str:
    return "image/jpeg" if ref.suffix.lower() in (".jpg", ".jpeg") else f"image/{ref.suffix.lower()[1:]}"


def image_data_uri(ref: Path) -> str:
    return f"data:{image_mime(ref)};base64," + base64.b64encode(ref.read_bytes()).decode("ascii")


def fal_input(args: argparse.Namespace, refs: list[Path]) -> dict[str, Any]:
    uris = [image_data_uri(ref) for ref in refs]
    fields: dict[str, Any] = {}
    if uris:
        fields[args.image_field or "image_url"] = uris[0]
    if len(uris) > 1:
        fields["image_urls"] = uris
    if args.duration is not None:
        fields["duration"] = str(args.duration)
    return video_input(args, "fal", fields)


def shown_input(body: dict[str, Any]) -> str:
    """A request body for --dry-run, with data URIs cut short."""
    cut = {k: (v[:48] + "…" if isinstance(v, str) and v.startswith("data:") else v) for k, v in body.items()}
    return json.dumps(cut, indent=2) + "\n"


def video_input(args: argparse.Namespace, route: str, fields: dict[str, Any]) -> dict[str, Any]:
    """A route's video input; --agent-arg KEY=JSON adds, replaces, or (null) drops a field."""
    body: dict[str, Any] = {"prompt": args.prompt_text, **fields}
    if args.ratio:
        body["ratio" if route == "replicate" else "aspect_ratio"] = args.ratio  # MiniMax H3 names it `ratio`
    for item in args.agent_arg or []:
        name, sep, raw = item.partition("=")
        if not sep or not name:
            raise YoyoError(f"--agent-arg for {route} takes KEY=VALUE input fields, got {item!r}")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        if value is None:
            body.pop(name, None)
        else:
            body[name] = value
    return body


def video_request(route: str, method: str, url: str, key: str | None, body: dict[str, Any] | None = None,
                  dest: Path | None = None, upload: tuple[bytes, str] | None = None) -> dict[str, Any]:
    """One fal/Replicate HTTP call; the key goes only in the header and never into an error."""
    import urllib.error
    import urllib.parse
    import urllib.request

    # Replicate's Cloudflare edge refuses urllib's default User-Agent (error 1010).
    headers = {"Accept": "application/json", "User-Agent": f"yoyo/{VERSION}"}
    if key:
        headers["Authorization"] = f"{'Key' if route == 'fal' else 'Bearer'} {key}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif upload is not None:
        data, headers["Content-Type"] = upload

    class KeyStaysHome(urllib.request.HTTPRedirectHandler):
        # urllib copies Authorization onto a redirect to any host; the key never leaves its own.
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):  # type: ignore[no-untyped-def]
            new = super().redirect_request(req, fp, code, msg, hdrs, newurl)
            if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
                new.remove_header("Authorization")
            return new

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(KeyStaysHome).open(request, timeout=120) as response:
            if dest is not None:
                with dest.open("wb") as handle:
                    shutil.copyfileobj(response, handle)
                return {}
            payload = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read(400).decode("utf-8", "replace")
        message = f"{route} {method} {url} -> HTTP {exc.code}: {detail}"
        raise YoyoError(message.replace(key, "<redacted>") if key else message) from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        message = f"{route} {method} {url} failed: {exc}"
        raise YoyoError(message.replace(key, "<redacted>") if key else message) from None
    return payload if isinstance(payload, dict) else {"output": payload}


def fal_video_url(output: dict[str, Any]) -> str | None:
    video = output.get("video")
    if isinstance(video, dict) and isinstance(video.get("url"), str):
        return video["url"]
    videos = output.get("videos")
    if isinstance(videos, list) and videos and isinstance(videos[0], dict) and isinstance(videos[0].get("url"), str):
        return videos[0]["url"]
    return None


def replicate_video_url(output: Any) -> str | None:
    if isinstance(output, list):
        output = output[0] if output else None
    if isinstance(output, dict):
        output = output.get("video") or output.get("url")
    return output if isinstance(output, str) and output.startswith(("https://", "http://")) else None


def flowctl_bin() -> str:
    return os.environ.get("YOYO_FLOWCTL", "flowctl")


def flow_job_note(text: str) -> tuple[str | None, dict[str, Any]]:
    """flowctl's <out>.job.json -> (job id, the whole job for --resume); half-written reads as nothing yet."""
    try:
        job = json.loads(text)
    except json.JSONDecodeError:
        return None, {}
    ids = job.get("media_ids") if isinstance(job, dict) else None
    return (",".join(map(str, ids)), {"flow_job": job}) if ids else (None, {})


def flow_refusal(args: argparse.Namespace, refs: list[Path]) -> str | None:
    """Why Flow cannot take this request (flowctl only animates images), else None."""
    if not refs or len(refs) > 2:
        return "Flow animates a start image: pass one --image (a second is the end frame)"
    if args.duration is not None and args.duration not in FLOW_LENGTHS:
        return f"Flow renders {', '.join(map(str, FLOW_LENGTHS))} seconds; got --duration {args.duration}"
    if args.ratio not in FLOW_RATIOS:
        return f"Flow renders {' or '.join(FLOW_RATIOS)}; got --ratio {args.ratio}"
    return None
