"""Source library: add files/URLs, probe metadata via ffprobe."""
import json
import os
import subprocess
from pathlib import Path

from . import store


def ffmpeg() -> str:
    """ffmpeg executable: FFMPEG_PATH env > local ffmpeg/bin > PATH."""
    p = os.environ.get("FFMPEG_PATH", "").strip()
    if p:
        return p
    local = Path("ffmpeg") / "bin" / "ffmpeg.exe"
    if local.exists():
        return str(local)
    return "ffmpeg"


def ffprobe() -> str:
    """ffprobe executable: FFMPEG_PATH env (same dir) > local ffmpeg/bin > PATH."""
    p = os.environ.get("FFMPEG_PATH", "").strip()
    if p:
        return str(Path(p).with_name("ffprobe.exe")) if "ffprobe" not in p else p
    local = Path("ffmpeg") / "bin" / "ffprobe.exe"
    if local.exists():
        return str(local)
    return "ffprobe"


def ffprobe_meta(path: str | Path) -> dict | None:
    """Return duration/width/height/fps/audio_streams/title, or None on failure."""
    try:
        out = subprocess.run(
            [ffprobe(), "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=60,
        ).stdout
        data = json.loads(out)
    except Exception:
        return None
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = sum(1 for s in streams if s.get("codec_type") == "audio")
    fps = None
    if v:
        num, _, den = (v.get("r_frame_rate") or "0/1").partition("/")
        try:
            den_f = float(den or 1)
            fps = round(float(num) / den_f, 2) if den_f else None
        except (ValueError, ZeroDivisionError):
            fps = None
    fmt = data.get("format", {})
    try:
        duration = float(fmt.get("duration", 0) or 0)
    except ValueError:
        duration = None
    return {
        "duration": duration,
        "width": v.get("width") if v else None,
        "height": v.get("height") if v else None,
        "fps": fps,
        "audio_streams": audio,
        "title": (fmt.get("tags") or {}).get("title", ""),
    }


def add_file(path: str, category: str = "") -> int:
    """Register a local video file in the library. Returns source id."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(path)
    sid = store.add_source(path=str(p.resolve()), title=p.stem)
    meta = ffprobe_meta(p)
    if meta:
        store.set_meta(sid, **meta)
    if category:
        store.set_category(sid, category)
    store.set_status(sid, "pending")
    return sid


def add_url(url: str, category: str = "") -> int:
    """Register a source link. Metadata is filled when the downloader runs."""
    sid = store.add_source(url=url, title=url)
    if category:
        store.set_category(sid, category)
    store.set_status(sid, "pending")
    return sid
