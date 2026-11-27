import re
import subprocess
from pathlib import Path

from .transcribe import Segment


def _safe_name(title: str, index: int) -> str:
    slug = re.sub(r"[^\w\s-]", "", title, flags=re.UNICODE).strip().lower()
    slug = re.sub(r"[\s_-]+", "_", slug) or "clip"
    return f"{index:02d}_{slug[:50]}"


def _fmt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(segments: list[Segment], start: float, end: float, path: Path) -> Path | None:
    lines = []
    idx = 0
    for seg in segments:
        if seg.end <= start or seg.start >= end:
            continue
        idx += 1
        rel_start = max(0.0, seg.start - start)
        rel_end = min(end, seg.end) - start
        text = seg.text.strip()
        if not text:
            continue
        lines.append(f"{idx}\n{_fmt_ts(rel_start)} --> {_fmt_ts(rel_end)}\n{text}\n")
    if not lines:
        return None
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def cut_vertical(
    src: str,
    out_path: Path,
    start: float,
    end: float,
    srt_path: Path | None = None,
    width: int = 1080,
    height: int = 1920,
    style: str = "FontName=Arial,FontSize=16,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=60",
) -> Path:
    filters = [
        f"[0:v]split=2[bg][fg]",
        f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},gblur=sigma=20[bgb]",
        f"[fg]scale={width}:-2[fgs]",
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2",
    ]
    if srt_path is not None:
        filters[-1] += f",subtitles='{srt_path.as_posix()}':force_style='{style}'"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", src,
        "-filter_complex", ";".join(filters),
        "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return out_path
