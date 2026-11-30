"""QC checks for generated clips."""
from pathlib import Path

from . import library


def check_clip(path: str | Path, meta: dict | None = None,
               min_len: int = 15, max_len: int = 120) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    p = Path(path)
    if not p.exists():
        return False, ["file missing"]
    if p.stat().st_size < 10_000:
        reasons.append("file suspiciously small")
    meta = meta or library.ffprobe_meta(p)
    if not meta:
        return False, ["ffprobe failed - file corrupted?"]
    if not meta.get("duration"):
        reasons.append("no duration")
    if not meta.get("audio_streams"):
        reasons.append("no audio stream")
    if meta.get("width") != 1080 or meta.get("height") != 1920:
        reasons.append(f"not 1080x1920 (got {meta.get('width')}x{meta.get('height')})")
    dur = meta.get("duration") or 0
    if dur and (dur < max(1, min_len - 2) or dur > max_len + 5):
        reasons.append(f"duration {dur:.0f}s out of range {min_len}-{max_len}s")
    return (not reasons), reasons
