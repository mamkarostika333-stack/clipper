import os
import re
import subprocess
from pathlib import Path

from .library import ffmpeg as _ffmpeg_bin, ffprobe as _ffprobe_bin
from .transcribe import Segment

SUB_STYLE = (
    "FontName=Arial,FontSize=12,Bold=1,"
    "PrimaryColour=&H00FFFFFF,BackColour=&H60000000,"
    "BorderStyle=4,Shadow=0,Alignment=2,MarginV=60"
)


def nvenc_check() -> tuple[bool, str]:
    """Check if GPU (NVENC) encoding works with the local ffmpeg.

    Returns (available, reason): reason is one of
    "ok" | "ffmpeg" | "build" | "driver" | "test".
    """
    try:
        out = subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=30,
        ).stdout
    except Exception:
        return False, "ffmpeg"
    if "h264_nvenc" not in out:
        return False, "build"
    try:
        p = subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2:r=25",
             "-frames:v", "5", "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=60,
        )
    except Exception:
        return False, "test"
    if p.returncode == 0:
        return True, "ok"
    raw = p.stderr.decode("utf-8", "replace").lower()
    if "driver" in raw or "api version" in raw or "nvenc" in raw:
        return False, "driver"
    return False, "test"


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


# max characters per subtitle cue (2-3 short words); tune via .env: CUE_LIMIT=18..42
CUE_LIMIT = int(os.environ.get("CUE_LIMIT", "24"))

# lead-in before each clip so the thought starts naturally.
# CUT_PAD_START = minimum lead-in seconds (default 6)
# CUT_PAD_MAX   = maximum lead-in seconds (default 20)
# CUT_PAD_PAUSE = pause in speech that ends the lead-in walk-back (default 1.5)
# The clip starts at the beginning of the current speech block: we walk back
# over the transcript until a real pause, so a short setup costs only its own
# length and a long setup is covered up to CUT_PAD_MAX.
def pad_start(start: float, end: float, max_len: float | None = None, segments=None) -> float:
    pad = float(os.environ.get("CUT_PAD_START", "6"))
    pad_max = float(os.environ.get("CUT_PAD_MAX", "20"))
    pause = float(os.environ.get("CUT_PAD_PAUSE", "1.5"))
    if pad <= 0:
        return start
    s = max(0.0, start - pad)
    limit = max(0.0, start - pad_max) if pad_max > 0 else 0.0
    if segments and pad_max > 0:
        prev_start = None
        for seg in reversed(segments):
            if seg.start >= start:
                continue  # segment is inside the clip, not before it
            if seg.start < start < seg.end:
                # clip starts mid-sentence: include this sentence from its beginning
                if seg.start >= limit:
                    s = seg.start
                break
            if seg.end <= start + 1e-6:
                if prev_start is None:
                    if seg.end >= s and seg.start >= limit:
                        s = seg.start
                        prev_start = seg.start
                    else:
                        break  # pause before clip start is already long enough
                else:
                    if prev_start - seg.end <= pause and seg.start >= limit:
                        s = seg.start
                        prev_start = seg.start
                    else:
                        break  # real pause = start of the speech block
        s = max(s, limit)
    if max_len:
        s = max(s, end - max_len)  # never exceed the QC duration limit
    return s


def pad_end(end: float, segments=None, max_end: float | None = None) -> float:
    """Extend the clip end forward to the end of the current speech block, so
    the clip doesn't stop mid-sentence (env CUT_PAD_END = max extra seconds,
    default 5; 0 = off). max_end = absolute time limit (e.g. start + MAX_LEN)."""
    extra_max = float(os.environ.get("CUT_PAD_END", "5"))
    if not segments or extra_max <= 0:
        return end
    pause = float(os.environ.get("CUT_PAD_PAUSE", "1.5"))
    limit = end + extra_max
    if max_end:
        limit = min(limit, max_end)
    cur = end
    started = False
    for seg in segments:
        if seg.end <= end + 1e-6:
            continue
        if not started:
            if seg.start <= end:  # the clip end cuts inside this sentence
                cur = min(seg.end, limit)
                started = True
                if cur >= limit:
                    break
            else:
                break  # the clip ends in silence - nothing to finish
        else:
            if seg.start - cur <= pause and seg.start < limit:
                cur = min(seg.end, limit)
                if cur >= limit:
                    break
            else:
                break  # the thought is finished (pause or limit reached)
    return max(end, cur)


def _split_text(text: str, limit: int) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    cur = ""
    for word in words:
        if cur and len(cur) + 1 + len(word) > limit:
            chunks.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        chunks.append(cur)
    return chunks


def build_srt(segments: list[Segment], start: float, end: float, path: Path) -> Path | None:
    # subtitles follow speech exactly: cue appears when the phrase starts,
    # ends when it ends; any pause longer than SUB_GAP breaks the cue
    sub_gap = float(os.environ.get("SUB_GAP", "0.4"))
    min_cue = 0.4  # avoid single-frame flashes, but never linger into silence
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
        if buf_text and (gap > sub_gap or len(buf_text) + len(text) > CUE_LIMIT):
            cues.append((buf_start, prev_end, buf_text))
            buf_text, buf_start = "", None
        if not buf_text and len(text) > CUE_LIMIT:
            parts = _split_text(text, CUE_LIMIT)
            duration = max(0.5, min(end, seg.end) - max(start, seg.start))
            step = duration / len(parts)
            for j, part in enumerate(parts):
                cues.append((max(start, seg.start) + step * j, max(start, seg.start) + step * (j + 1), part))
            prev_end = min(end, seg.end)
            continue
        buf_text = f"{buf_text} {text}".strip()
        if buf_start is None:
            buf_start = max(start, seg.start)
        prev_end = min(end, seg.end)
    if buf_text:
        cues.append((buf_start, prev_end, buf_text))

    lines = []
    for idx, (cue_start, cue_end, text) in enumerate(cues, start=1):
        cue_end = max(cue_end, cue_start + min_cue)
        lines.append(
            f"{idx}\n{_fmt_ts(cue_start - start)} --> {_fmt_ts(cue_end - start)}\n{text}\n"
        )
    if not lines:
        return None
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def detect_webcam(src: str) -> str | None:
    try:
        import cv2
    except ImportError:
        return None
    try:
        out = subprocess.run(
            [_ffprobe_bin(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
            capture_output=True, text=True, timeout=30,
        )
        duration = float(out.stdout.strip())
    except Exception:
        return None

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    src_w, src_h = _source_size(src)
    boxes = []
    for frac in (0.15, 0.3, 0.45, 0.6, 0.75, 0.9):
        t = duration * frac
        frame_path = f"_webcam_probe_{int(t)}.jpg"
        try:
            subprocess.run(
                [_ffmpeg_bin(), "-y", "-ss", f"{t:.1f}", "-i", src, "-frames:v", "1", frame_path],
                capture_output=True, timeout=60,
            )
            img = cv2.imread(frame_path)
        finally:
            if os.path.exists(frame_path):
                os.unlink(frame_path)
        if img is None:
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, 1.1, 5, minSize=(40, 40))
        for face in faces:
            boxes.append(face)

    if len(boxes) < 3:
        return None
    import statistics

    def grid_key(b):
        gx = int((b[0] + b[2] / 2) / src_w * 20)
        gy = int((b[1] + b[3] / 2) / src_h * 20)
        return gx, gy

    clusters: dict[tuple[int, int], list] = {}
    for b in boxes:
        clusters.setdefault(grid_key(b), []).append(b)

    def cluster_score(item):
        key, group = item
        cy_rel = (statistics.median(b[1] + b[3] / 2 for b in group)) / src_h
        top_bonus = 0.5 if cy_rel < 0.45 else 0.0
        return len(group) + top_bonus

    best = max(clusters.items(), key=cluster_score)
    group = best[1]
    if len(group) < 2:
        return None
    cx = statistics.median(b[0] + b[2] / 2 for b in group)
    cy = statistics.median(b[1] + b[3] / 2 for b in group)
    face_w = statistics.median(b[2] for b in group)
    box_w = face_w / 0.3
    box_h = box_w * 0.75
    x = max(0.0, min(src_w - box_w, cx - box_w / 2))
    y = max(0.0, min(src_h - box_h, cy - box_h / 2))
    return f"{x / src_w * 100:.0f},{y / src_h * 100:.0f},{box_w / src_w * 100:.0f},{box_h / src_h * 100:.0f}"


def _source_size(src: str) -> tuple[int, int]:
    try:
        out = subprocess.run(
            [_ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", src],
            capture_output=True, text=True, timeout=30,
        )
        w, h = out.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except Exception:
        return 1920, 1080


def _webcam_layout(src_size: tuple[int, int], width: int):
    spec = os.environ.get("WEBCAM_CROP", "").strip()
    if not spec:
        return None
    try:
        x, y, w, h = [float(v) for v in spec.split(",")]
    except ValueError:
        return None
    src_w, src_h = src_size
    cw = max(2, int(src_w * w / 100) // 2 * 2)
    ch = max(2, int(src_h * h / 100) // 2 * 2)
    cx = max(0, int(src_w * x / 100) // 2 * 2)
    cy = max(0, int(src_h * y / 100) // 2 * 2)
    wc_h = max(2, int(width * ch / cw) // 2 * 2)
    return cw, ch, cx, cy, wc_h


BANNER_VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".gif")


def find_banner() -> str | None:
    path = os.environ.get("BANNER", "").strip().strip('"')
    if not path:
        for cand in ("banner.png", "banner.jpg", "banner.jpeg", "banner.mp4", "banner.webm", "banner.gif"):
            if os.path.exists(cand):
                path = cand
                break
    if path and os.path.exists(path):
        return path
    return None


def _banner_specs(width: int, height: int, wc_h: int | None):
    path = find_banner()
    if not path:
        return None
    pos = os.environ.get("BANNER_POS", "bottom").strip().lower()
    bw_pct = max(10, min(100, float(os.environ.get("BANNER_WIDTH", "60"))))
    bw = int(width * bw_pct / 100) // 2 * 2
    if pos == "top":
        y = str(wc_h + 40) if wc_h else "60"
    elif pos == "center":
        y = "(H-h)/2"
    else:
        y = f"H-h-{max(240, int(height * 0.15))}"
    return path, bw, y


def _banner_windows(dur: float) -> list[tuple[float, float]]:
    """Time windows when the banner is visible, [(start, end), ...].

    BANNER_AT (default '10,mid'): comma list of start times in seconds;
    'mid' = a bit past the middle (60% of the clip). BANNER_DUR (default 3)
    is how long each appearance lasts. BANNER_AT=0 -> old behavior: the
    banner is visible for the whole clip.
    """
    spec = os.environ.get("BANNER_AT", "10,mid").strip().strip('"').lower()
    if not spec or spec in ("0", "all", "none", "off"):
        return []  # always visible (previous behavior)
    bdur = float(os.environ.get("BANNER_DUR", "3"))
    out: list[tuple[float, float]] = []
    for part in spec.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if part in ("mid", "middle"):
            t = dur * 0.6
        elif part == "end":
            t = dur - bdur
        else:
            try:
                t = float(part)
            except ValueError:
                continue
        if dur <= 0 or bdur <= 0:
            continue
        t = max(0.0, min(t, dur - 0.5))
        if out and t < out[-1][1]:
            # never stack two banners: start this one when the previous ends
            t = out[-1][1]
        if t > dur - 0.5:
            continue
        b = min(t + bdur, dur)
        if b - t > 0.2:
            out.append((t, b))
    return out


def cut_vertical(
    src: str,
    out_path: Path,
    start: float,
    end: float,
    srt_path: Path | None = None,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    webcam = _webcam_layout(_source_size(src), width)
    if webcam:
        cw, ch, cx, cy, wc_h = webcam
        filters = [
            f"[0:v]split=3[bg][fg][wc]",
            # blur at 1/4 resolution - much faster on CPU, looks the same
            f"[bg]scale={width // 4}:{height // 4}:force_original_aspect_ratio=increase,"
            f"crop={width // 4}:{height // 4},gblur=sigma=8,scale={width}:{height}[bgb]",
            f"[wc]crop={cw}:{ch}:{cx}:{cy},scale={width}:-2[wcs]",
            f"[fg]scale={width}:-2[fgs]",
            f"[bgb][wcs]overlay=(W-w)/2:0[wtop]",
            f"[wtop][fgs]overlay=(W-w)/2:{wc_h}[vpre]",
        ]
    else:
        filters = [
            f"[0:v]split=2[bg][fg]",
            f"[bg]scale={width // 4}:{height // 4}:force_original_aspect_ratio=increase,"
            f"crop={width // 4}:{height // 4},gblur=sigma=8,scale={width}:{height}[bgb]",
            f"[fg]scale={width}:-2[fgs]",
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2[vpre]",
        ]
    banner = _banner_specs(width, height, wc_h if webcam else None)
    def _has_stream(path: str, selector: str) -> bool:
        try:
            r = subprocess.run(
                [_ffprobe_bin(), "-v", "error", "-select_streams", selector,
                 "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                capture_output=True, timeout=30)
            return bool(r.stdout.strip())
        except Exception:
            return False

    def _media_duration(path: str) -> float:
        try:
            r = subprocess.run(
                [_ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(path)],
                capture_output=True, timeout=30)
            return float(r.stdout.decode().strip().splitlines()[0])
        except Exception:
            return 0.0

    banner_is_video = bool(banner and banner[0].lower().endswith(BANNER_VIDEO_EXT))
    wins = _banner_windows(end - start) if banner else []

    def _key_suffix() -> str:
        key = os.environ.get("BANNER_KEY", "").strip().lower()
        return f",colorkey={key}:0.15:0.10" if key and key != "none" else ""

    vlabel = "vpre"
    if banner:
        bpath, bw, by = banner
        if banner_is_video and wins:
            # Video banner: the animation plays at the first moment, then the
            # last frame STAYS on screen; at every next moment (BANNER_AT) the
            # frozen copy is REPLACED by a fresh replay of the animation (never
            # two copies stacked), which freezes again until the next moment.
            t0 = wins[0][0]
            dur = end - start
            bdur = _media_duration(bpath) or 3.0
            # each appearance stays visible until the NEXT moment starts (or the
            # clip ends), so exactly one banner is on screen at any time
            until = [w[0] for w in wins[1:]] + [dur]
            sd = dur - bdur - t0
            tpad = f"tpad=stop_mode=clone:stop_duration={sd:.2f}," if sd > 0.05 else ""
            filters.append(
                f"[1:v]scale={bw}:-2{_key_suffix()},{tpad}"
                f"setpts=PTS-STARTPTS+{t0:.2f}/TB[bhold]"
            )
            filters.append(f"[{vlabel}][bhold]overlay=(W-w)/2:{by}:"
                           f"enable='between(t,{t0:.2f},{until[0]:.2f})'[vb1]")
            vlabel = "vb1"
            for i, ((t0i, _t1i), t_until) in enumerate(zip(wins[1:], until[1:]), start=2):
                sd_i = dur - bdur - t0i
                tpad_i = f"tpad=stop_mode=clone:stop_duration={sd_i:.2f}," if sd_i > 0.05 else ""
                filters.append(
                    f"[{i}:v]scale={bw}:-2{_key_suffix()},{tpad_i}"
                    f"setpts=PTS-STARTPTS+{t0i:.2f}/TB[br{i}]"
                )
                filters.append(
                    f"[{vlabel}][br{i}]overlay=(W-w)/2:{by}:"
                    f"enable='between(t,{t0i:.2f},{t_until:.2f})'[vb{i}]"
                )
                vlabel = f"vb{i}"
        else:
            filters.append(f"[1:v]scale={bw}:-2{_key_suffix()}[bann]")
            ov = f"[{vlabel}][bann]overlay=(W-w)/2:{by}"
            if wins:
                if banner_is_video:
                    # old short-windows behavior (BANNER_AT=0 keeps always-on)
                    en = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in wins)
                    ov += f":enable='{en}'"
                else:
                    # image banner: appears at the first moment and stays
                    ov += f":enable='gte(t,{wins[0][0]:.2f})'"
            filters.append(ov + "[vout]")
            vlabel = "vout"
    filters.append(f"[{vlabel}]format=yuv420p")
    if srt_path is not None:
        filters[-1] += f",subtitles='{srt_path.as_posix()}':force_style='{SUB_STYLE}'"

    # banner sound: mix the banner's own audio at every appearance window
    map_a = ["-map", "0:a?"]
    if banner and banner_is_video and wins and _has_stream(banner[0], "a"):
        n = len(wins)
        splits = "".join(f"[ba{k}]" for k in range(1, n + 1))
        if _has_stream(src, "a"):
            filters.append("[0:a]anull[a0]")
            filters.append(f"[1:a]asplit={n}{splits}")
            for k, (t0k, _t1k) in enumerate(wins, start=1):
                filters.append(f"[ba{k}]adelay={int(t0k * 1000)}:all=1[bd{k}]")
            mixes = "".join(f"[bd{k}]" for k in range(1, n + 1))
            filters.append(f"[a0]{mixes}amix=inputs={n + 1}:normalize=0:duration=first[aout]")
        else:
            filters.append(f"[1:a]asplit={n}{splits}")
            for k, (t0k, _t1k) in enumerate(wins, start=1):
                filters.append(f"[ba{k}]adelay={int(t0k * 1000)}:all=1[bd{k}]")
            mixes = "".join(f"[bd{k}]" for k in range(1, n + 1))
            filters.append(f"{mixes}amix=inputs={n}:normalize=0:duration=longest[aout]")
        map_a = ["-map", "[aout]"]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    base = [
        _ffmpeg_bin(), "-y",
        "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", src,
    ]
    if banner:
        if banner_is_video and not wins:
            # always-on mode (BANNER_AT=0): loop the banner for the whole clip
            base += ["-stream_loop", "-1", "-t", f"{end - start:.2f}"]
        base += ["-i", banner[0]]
        if banner_is_video and wins:
            for _ in wins[1:]:  # one extra input per replay moment
                base += ["-i", banner[0]]
    base += [
        "-filter_complex", ";".join(filters),
        *map_a,
        "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart",
    ]
    if banner_is_video and (not wins or _media_duration(banner[0]) > 0):
        # safety: never let banner streams stretch the output past the clip
        base += ["-shortest"]
    gpu_args = ["-c:v", "h264_nvenc", "-preset", "fast", "-rc", "vbr", "-cq", "23"]
    cpu_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]
    variants = [("full", gpu_args), ("minimal", ["-c:v", "h264_nvenc"])]
    # below-normal priority: the PC stays usable while ffmpeg renders
    prio = {"creationflags": 0x00004000} if os.name == "nt" else {}
    done = False
    for label, vargs in variants:
        try:
            subprocess.run(base + vargs + [str(out_path)], check=True,
                           capture_output=True, timeout=600, **prio)
            print("      encoding with GPU (NVENC) - CPU stays free", flush=True)
            done = True
            break
        except subprocess.TimeoutExpired:
            print("      nvenc timed out, retrying with cpu...", flush=True)
            subprocess.run(base + cpu_args + [str(out_path)], check=True,
                           capture_output=True, timeout=1800, **prio)
            print("      encoding with CPU (libx264) - high CPU usage is normal", flush=True)
            done = True
            break
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            err = ""
            if getattr(e, "stderr", None):
                raw = e.stderr.decode("utf-8", "replace")
                try:
                    (out_path.parent / "ffmpeg_error.txt").write_text(raw, encoding="utf-8")
                except OSError:
                    pass
                lines = [
                    ln for ln in raw.replace("\r", "\n").splitlines()
                    if ln.strip() and "Lsize=" not in ln and not ln.startswith("frame=")
                ]
                err = " | ".join(lines)[-200:]
                if "nvenc API version" in raw or "minimum required Nvidia driver" in raw:
                    print("      NVENC: NVIDIA driver is too old for this ffmpeg -", flush=True)
                    print("      update the NVIDIA driver from nvidia.com to get GPU encoding", flush=True)
            print(f"      nvenc {label} failed ({err or e}), trying simpler settings...", flush=True)
    if not done:
        print("      encoding with CPU (libx264) - high CPU usage is normal", flush=True)
        subprocess.run(base + cpu_args + [str(out_path)], check=True,
                       capture_output=True, timeout=1800, **prio)
    return out_path
