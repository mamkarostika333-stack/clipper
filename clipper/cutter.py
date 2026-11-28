import re
import subprocess
from pathlib import Path

from .transcribe import Segment

SUB_STYLE = (
    "FontName=Arial,FontSize=18,Bold=1,"
    "PrimaryColour=&H00FFFFFF,BackColour=&H60000000,"
    "BorderStyle=4,Shadow=0,Alignment=2,MarginV=70"
)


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
    cues = []
    buf_text = ""
    buf_start = None
    prev_end = None

    for seg in segments:
        if seg.end <= start or seg.start >= end:
            continue
        text = seg.text.strip()
        if not text:
            continue
        gap = (seg.start - prev_end) if prev_end is not None else 0.0
        if buf_text and (gap > 0.7 or len(buf_text) + len(text) > 70):
            cues.append((buf_start, prev_end, buf_text))
            buf_text, buf_start = "", None
        buf_text = f"{buf_text} {text}".strip()
        if buf_start is None:
            buf_start = max(start, seg.start)
        prev_end = min(end, seg.end)
    if buf_text:
        cues.append((buf_start, prev_end, buf_text))

    lines = []
    for idx, (cue_start, cue_end, text) in enumerate(cues, start=1):
        cue_end = max(cue_end, cue_start + 0.8)
        lines.append(
            f"{idx}\n{_fmt_ts(cue_start - start)} --> {_fmt_ts(cue_end - start)}\n{text}\n"
        )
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
) -> Path:
    filters = [
        f"[0:v]split=2[bg][fg]",
        f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},gblur=sigma=20[bgb]",
        f"[fg]scale={width}:-2[fgs]",
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2",
    ]
    if srt_path is not None:
        filters[-1] += f",subtitles='{srt_path.as_posix()}':force_style='{SUB_STYLE}'"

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
