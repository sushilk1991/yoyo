"""File:line citation parsing, on-disk resolution, and co-citation grouping."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .common import eprint


# A file:line citation. The path is one flat character run: nesting a repeat
# inside a repeat here goes quadratic on a single long token, and agents do
# paste base64. Shape is checked after the match instead — the path keeps a
# separator (bin/yoyo:34, an extensionless file still counts) or an extension
# (yoyo.py:34). One or the other must hold, and a match may not start
# mid-token, so "http://host:8080" and a "2:1" ratio never hit.
CITATION_RE = re.compile(r"(?<![\w:/+.-])([\w./+-]+):(\d{1,7})\b")
CITATION_STEM_RE = re.compile(r"[A-Za-z]")
CITATION_EXTENSION_RE = re.compile(r"[A-Za-z0-9_]{1,10}")


def is_citation_path(path: str) -> bool:
    if "/" in path:
        return True
    stem, separator, extension = path.rpartition(".")
    if not separator:
        return False
    if CITATION_EXTENSION_RE.fullmatch(extension) is None:
        return False
    stem = stem.rsplit(".", 1)[-1]
    return CITATION_STEM_RE.search(stem) is not None


# An answer is untrusted text, so a cited path is resolved only inside the
# run's own cwd. The citation grammar accepts any absolute path, so a
# delegate that writes "/Users/me/.ssh/id_rsa:1" into its answer would
# otherwise make yoyo read that line and print it back to the caller — the
# same reason the judge is forced read-only over candidate answers.
#
# The scan cap keeps a cited minified bundle or a binary from being walked
# end to end just to count newlines; past it the line is reported as not
# reached rather than as missing.
CITATION_SCAN_MAX_BYTES = 4_000_000
CITATION_LINE_MAX_CHARS = 200
# C1 as well as C0: U+009B is a bare CSI, so an answer that smuggles one
# through a cited line would steer the caller's terminal.
CITATION_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def citation_target(text: str, cwd: Path) -> tuple[Path | None, str]:
    """Where a cited path lands under this cwd, without opening it.

    Split out so an existence question costs a stat rather than a 4 MB read.
    """
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = cwd / path
    try:
        resolved = path.resolve()
        root = cwd.resolve()
    except OSError:
        return None, "io_error"

    # Symlinks are followed first, so a link inside the tree pointing out of
    # it is caught here rather than read.
    if resolved != root and root not in resolved.parents:
        return None, "outside_cwd"
    if not resolved.exists():
        return None, "missing"
    if not resolved.is_file():
        return None, "not_a_file"
    return resolved, "ok"


def read_citation_rows(resolved: Path, cache: dict[Path, Any] | None) -> tuple[list[bytes] | None, bool]:
    """The capped head of a file, split into lines, read at most once.

    One answer cites the same file on many lines and each site is tried in
    several spellings, so without the cache a 4 MB file is re-read per site.
    """
    if cache is not None and resolved in cache:
        return cache[resolved]

    try:
        with resolved.open("rb") as handle:
            data = handle.read(CITATION_SCAN_MAX_BYTES + 1)
    except OSError:
        rows: list[bytes] | None = None
        capped = False
    else:
        capped = len(data) > CITATION_SCAN_MAX_BYTES
        rows = data[:CITATION_SCAN_MAX_BYTES].split(b"\n")
        if rows and rows[-1] == b"":
            rows.pop()

    if cache is not None:
        cache[resolved] = (rows, capped)
    return rows, capped


def resolve_citation(text: str, line: str, cwd: Path, cache: dict[Path, Any] | None = None) -> dict[str, Any]:
    """What is on disk right now at a cited file:line, under this cwd.

    Reports the fact and never the verdict. "no such file under the run cwd"
    and "the file has 4750 lines" are evidence the reader can act on, where
    "hallucinated" or "verified" would be yoyo grading an answer it has no
    standing to grade. A full-access agent may also have edited the file
    between citing it and this read, which is why every caller labels the
    result as of print time.
    """
    try:
        number = int(line)
    except ValueError:
        return {"status": "io_error"}

    resolved, status = citation_target(text, cwd)
    if resolved is None:
        return {"status": status}

    rows, capped = read_citation_rows(resolved, cache)
    if rows is None:
        return {"status": "io_error"}

    # A cap that lands mid-line leaves a fragment, and a fragment presented as
    # the line would be evidence yoyo cannot stand behind.
    if 1 <= number <= len(rows) and not (capped and number == len(rows)):
        snippet = rows[number - 1].decode("utf-8", errors="replace")
        snippet = CITATION_CONTROL_RE.sub(" ", snippet).strip()
        if len(snippet) > CITATION_LINE_MAX_CHARS:
            snippet = snippet[:CITATION_LINE_MAX_CHARS] + "..."
        return {"status": "line", "text": snippet}
    if capped:
        return {"status": "scan_limit", "scanned_bytes": CITATION_SCAN_MAX_BYTES}
    return {"status": "line_out_of_range", "line_count": len(rows)}


CITATION_DISK_NOTES = {
    "line": "on disk now: {text}",
    "line_read_as": "on disk now at {read_as}: {text}",
    "missing": "on disk now: no such file under the run cwd",
    "outside_cwd": "not read: the path resolves outside the run cwd",
    "not_a_file": "on disk now: not a regular file",
    "line_out_of_range": "on disk now: the file has {line_count} lines",
    "scan_limit": "on disk now: that line is past the first {scanned_bytes} bytes",
    "io_error": "on disk now: unreadable",
}


def citation_disk_note(disk: dict[str, Any] | None) -> str:
    if not isinstance(disk, dict):
        return ""
    key = str(disk.get("status"))
    if key == "line" and disk.get("read_as"):
        key = "line_read_as"
    template = CITATION_DISK_NOTES.get(key)
    if template is None:
        return ""
    return template.format(**disk)


def resolve_co_cited(shared: list[dict[str, Any]], cwd: Path) -> None:
    """Attach what disk says to each co-cited site, in place.

    Agents spell the same site differently — one writes bin/yoyo:1338 where
    another writes the absolute path — and the site keeps the fullest
    spelling for display. That spelling can be the one that does not resolve,
    so every spelling seen is tried, shortest first, and the first that lands
    on a line is the one reported.
    """
    cache: dict[Path, Any] = {}
    for entry in shared:
        spellings = sorted(entry.pop("spellings", []), key=len)
        shown, _, line = entry["site"].rpartition(":")
        outcomes = [(text, resolve_citation(text, line, cwd, cache)) for text in spellings]
        found = next(((text, disk) for text, disk in outcomes if disk["status"] == "line"), None)
        read_as, disk = found or (outcomes[0] if outcomes else ("", {"status": "io_error"}))

        # Suffix matching merges two spellings that could name different files,
        # so a note about a path other than the one displayed says so.
        if disk["status"] == "line" and read_as != shown:
            disk = {**disk, "read_as": read_as}
        entry["disk"] = disk


CO_CITED_HEADER = "=== cited by more than one agent (co-citation, not agreement on the verdict) ==="


def citation_segments(path: str) -> tuple[str, ...]:
    """A cited path as its directory segments, with empty and "." segments
    dropped so "./bin/yoyo" and "bin/yoyo" compare equal. An absolute path
    keeps its leading segments; the suffix test below is what pairs it with
    the relative spelling.
    """
    return tuple(part for part in path.split("/") if part and part != ".")


def co_cited_sites(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The file:line sites that more than one answer in a fan-out names.

    Fan-out answers are mostly disjoint, so the rare overlap is the one signal
    no single answer carries. Two citations are the same site when the line
    matches and one path is a suffix of the other, because one agent writes
    bin/yoyo:1338 where another writes the absolute path; the fullest spelling
    seen is the one displayed. Answers are counted by position, not by agent
    name: `codex,codex` is a documented self-consistency sample, and two
    samples that land on the same line is exactly what it is asking about.
    """
    by_path: dict[tuple[tuple[str, ...], str], dict[str, Any]] = {}
    for index, result in enumerate(results):
        for match in CITATION_RE.finditer(str(result.get("stdout") or "")):
            path, line = match.group(1), match.group(2)
            if not is_citation_path(path):
                continue
            segments = citation_segments(path)
            if not segments:
                # A run of slashes clears the shape check but names no file.
                continue

            entry = by_path.setdefault((segments, line), {"text": path, "segments": segments, "line": line, "answers": []})
            if len(path) < len(entry["text"]):
                # Identical segments, so the spellings differ only by a "./"
                # or a doubled slash: show the reader the uncluttered one.
                entry["text"] = path
            if index not in entry["answers"]:
                entry["answers"].append(index)

    # A shorter spelling names the same site as a longer one when it is a
    # suffix of it: "auth.py" and "bin/yoyo" name "src/auth.py" and
    # "/tmp/bin/yoyo", while "src/auth.py" and "tests/auth.py" share only a
    # basename and stay two sites. So each site is filed under every suffix of
    # its own path, and looking a candidate up is one dict hit rather than a
    # scan — bucketing by filename alone still scans, and a monorepo greps
    # thousands of same-named files into a single bucket:
    #
    #   site  src/api/auth.py:42  files under  (auth.py, 42)
    #                                          (api/auth.py, 42)
    #                                          (src/api/auth.py, 42)
    #   candidate  auth.py:42  hits the first key directly
    sites: list[dict[str, Any]] = []
    by_suffix: dict[tuple[tuple[str, ...], str], list[dict[str, Any]]] = {}
    for entry in sorted(by_path.values(), key=lambda item: (-len(item["segments"]), item["text"])):
        # Fullest spelling first, so a shorter one folds into the site it
        # names. Two candidates means the spelling is ambiguous — a bare
        # auth.py cited alongside both src/auth.py and tests/auth.py — and
        # picking one would manufacture the agreement this block reports.
        matches = by_suffix.get((entry["segments"], entry["line"]), [])
        if len(matches) == 1:
            matches[0]["answers"].extend(answer for answer in entry["answers"] if answer not in matches[0]["answers"])
            matches[0]["spellings"].append(entry["text"])
            continue

        site = {**entry, "answers": list(entry["answers"]), "spellings": [entry["text"]]}
        sites.append(site)
        segments = site["segments"]
        for depth in range(1, len(segments) + 1):
            by_suffix.setdefault((segments[-depth:], site["line"]), []).append(site)

    # A site is built fullest-spelling first, so restore the order the agents
    # were asked in — that is the order the rest of the answer is printed in.
    labels = [str(result.get("agent") or "") for result in results]
    shared = [
        {
            "site": f"{site['text']}:{site['line']}",
            "agents": [labels[answer] for answer in sorted(site["answers"])],
            "spellings": site["spellings"],
        }
        for site in sites
        if len(site["answers"]) > 1
    ]
    shared.sort(key=lambda entry: (-len(entry["agents"]), entry["site"]))
    return shared


def render_co_cited(shared: list[dict[str, Any]]) -> str:
    if not shared:
        return f"{CO_CITED_HEADER}\nno file:line site was cited by more than one agent"
    lines: list[str] = []
    for entry in shared:
        lines.append(f"{entry['site']} — {', '.join(entry['agents'])}")
        note = citation_disk_note(entry.get("disk"))
        if note:
            lines.append(f"  {note}")
    return f"{CO_CITED_HEADER}\n" + "\n".join(lines)


# How many missing paths to name before the warning becomes a wall of text.
BRIEF_CITATION_SAMPLE = 5


def missing_brief_citations(text: str | None, cwd: Path) -> list[str]:
    """Paths the brief cites by file:line that are not there under the cwd.

    Existence only, never the line number: a brief written last week cites a
    line that has since moved, and reporting that as a problem would flag
    ordinary drift the worker is already told to expect. A path that is simply
    absent is a fact that does not go stale, and it is the one a fresh-context
    worker cannot recover from — it will hunt for the file, not for the truth.
    """
    if not text:
        return []
    missing: list[str] = []
    seen: set[Path] = set()
    for path, _ in CITATION_RE.findall(text):
        if not is_citation_path(path):
            continue
        resolved, status = citation_target(path, cwd)
        if status != "missing":
            continue

        # "missing/foo.py" and "./missing/foo.py" are one absent file, and
        # would otherwise take two of the five slots the warning names.
        target = (cwd / path).expanduser()
        if target in seen:
            continue
        seen.add(target)
        missing.append(path)
    return missing


def warn_missing_brief_citations(text: str | None, cwd: Path) -> None:
    """Say it once, at loop start, and let the loop run.

    Checking per iteration would repeat one warning for every round of a long
    loop, and yoyo has no standing to stop the run over it: the brief is the
    caller's document, and a path may be one the loop is about to create.
    """
    missing = missing_brief_citations(text, cwd)
    if not missing:
        return

    shown = ", ".join(missing[:BRIEF_CITATION_SAMPLE])
    extra = len(missing) - BRIEF_CITATION_SAMPLE
    more = f" (+{extra} more)" if extra > 0 else ""
    eprint(f"warning: the brief cites {len(missing)} path(s) not present under {cwd}: {shown}{more}")
