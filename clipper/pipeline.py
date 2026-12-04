import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .cutter import build_srt, cut_vertical, detect_webcam, find_banner, pad_start, pad_end, _safe_name
from .downloader import download_video, is_url
from .highlights import find_highlights
from .library import ffprobe as _ffprobe_bin
from .transcribe import Segment, transcribe


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _probe_duration(src: str) -> float | None:
    import subprocess

    try:
        out = subprocess.run(
            [_ffprobe_bin(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
            capture_output=True, text=True, timeout=30,
        )
        return float(out.stdout.strip())
    except Exception:
        return None


def _load_segments(cache_file: Path, src: str | None = None) -> list[Segment] | None:
    if not cache_file.exists():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        segments = [Segment(start=s["start"], end=s["end"], text=s["text"]) for s in data]
    except Exception:
        return None
    if src and segments:
        duration = _probe_duration(src)
        if duration:
            # Poisoned-cache signature: transcript claims MORE than the video has
            # (e.g. stale source.mp4 transcribed under a new id).
            # A transcript that ENDS EARLIER is normal - VAD skips trailing music/silence.
            if segments[-1].end > duration + max(30, duration * 0.05):
                print(
                    f"      cached transcript does not match this video "
                    f"(cache {int(segments[-1].end // 60)} min vs video {int(duration // 60)} min) - re-transcribing",
                    flush=True,
                )
                cache_file.unlink()
                return None
            if duration - segments[-1].end > 30:
                print(
                    f"      note: transcript ends {int(duration - segments[-1].end)}s before video end (trailing music/silence) - OK",
                    flush=True,
                )
    return segments


def url_video_id(url: str) -> str:
    """Video id from a YouTube/Twitch url (youtu.be/ID, ?v=ID, /shorts/ID)."""
    import re
    m = re.search(r"(?:youtu\.be/|[?&]v=|/shorts/|/embed/|/live/)([\w-]{6,})", url or "")
    return m.group(1) if m else ""


def resolve_video_id(src: str, video_id: str, out_path: Path) -> str:
    """Real video id for URL downloads (file is source.mp4, id is in the
    source_id.txt marker next to it - per-video folder or legacy flat layout)."""
    if video_id:
        return video_id
    p = Path(src)
    video_id = p.stem
    if p.name == "source.mp4":
        markers = [p.parent / "source_id.txt", Path(out_path) / "source_id.txt"]
        for marker in markers:
            if marker.exists():
                vid = marker.read_text(encoding="utf-8").strip()
                if vid:
                    return vid
    return video_id


def resolve_webcam(src: str, video_id: str, out_path: Path) -> str:
    """WEBCAM_CROP from env, or auto-detect with per-video cache. Returns 'x,y,w,h' or ''."""
    webcam = os.environ.get("WEBCAM_CROP", "").strip()
    if webcam or os.environ.get("WEBCAM_AUTO", "1") == "0":
        return webcam
    webcam_cache = out_path / f"webcam_crop_{video_id}.txt"
    if webcam_cache.exists():
        webcam = webcam_cache.read_text(encoding="utf-8").strip()
        if webcam:
            print(f"[0/3] Using cached webcam position ({webcam})")
        return webcam
    print("[0/3] Detecting webcam position (face detection)...")
    webcam = detect_webcam(src) or ""
    if webcam:
        webcam_cache.write_text(webcam, encoding="utf-8")
        print(f"      webcam found at {webcam} (cached to {webcam_cache.name})")
    else:
        print("      webcam not found, clips will use full frame")
    return webcam


def run_pipeline(
    src: str,
    out_dir: str = "output",
    max_clips: int = 10,
    min_len: int = 15,
    max_len: int = 60,
    whisper_model: str = "small",
    language: str | None = None,
    with_subs: bool = True,
) -> list[dict]:
    t_start = time.time()
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    if is_url(src):
        t0 = time.time()
        print("[0/3] Downloading video from URL...")
        src, video_id = download_video(src, out_path)
        cache_file = out_path / f"transcript_{video_id}.json"
        print(f"      download took {_fmt(time.time() - t0)}")
    else:
        cache_file = out_path / "transcript.json"
        video_id = Path(src).stem

    webcam = resolve_webcam(src, video_id, out_path)
    if webcam:
        os.environ["WEBCAM_CROP"] = webcam

    banner = find_banner()
    if banner:
        pos = os.environ.get("BANNER_POS", "bottom").strip().lower()
        at = os.environ.get("BANNER_AT", "10,mid").strip()
        sched = "whole clip" if not at or at == "0" else f"at {at}s"
        print(f"[0/3] Banner overlay enabled ({banner}, pos={pos}, width={os.environ.get('BANNER_WIDTH', '60')}%, {sched})")

    segments = _load_segments(cache_file, src)
    if segments:
        print(f"[1/3] Using cached transcript ({len(segments)} segments, {cache_file})")
    else:
        print(f"[1/3] Transcribing {src} (whisper model: {whisper_model})...")
        t0 = time.time()
        segments = transcribe(src, model_size=whisper_model, language=language)
        cache_file.write_text(
            json.dumps(
                [{"start": s.start, "end": s.end, "text": s.text} for s in segments],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"      {len(segments)} segments, took {_fmt(time.time() - t0)} (cached to {cache_file.name})")

    print("[2/3] Asking LLM for highlights...")
    t0 = time.time()
    clips = find_highlights(segments, max_clips=max_clips, min_len=min_len, max_len=max_len)
    print(f"      {len(clips)} clips found, took {_fmt(time.time() - t0)}")

    print("[3/3] Cutting vertical clips (2 in parallel)...")
    t0 = time.time()

    # precompute ranges in the main thread: lead-in (pad_start) must not reach
    # into the previous clip's content, and the end is extended to finish the
    # sentence (pad_end)
    tasks = []
    prev_end = None
    for i, clip in enumerate(sorted(clips, key=lambda c: c["start"]), start=1):
        eff_start = pad_start(clip["start"], clip["end"], max_len=max_len, segments=segments)
        if prev_end is not None and eff_start < prev_end:
            if clip["end"] - prev_end >= min_len:
                eff_start = prev_end
            else:
                prev_end = clip["end"]
                continue  # fragment sits inside the previous clip - skip
        eff_end = pad_end(clip["end"], segments, max_end=eff_start + max_len)
        prev_end = eff_end
        tasks.append((i, clip, eff_start, eff_end))

    def cut_one(index: int, clip: dict, eff_start: float, eff_end: float):
        name = _safe_name(clip["title"], index)
        srt = None
        if with_subs:
            srt = build_srt(segments, eff_start, eff_end, out_path / f"{name}.srt")
        out_file = cut_vertical(src, out_path / f"{name}.mp4", eff_start, eff_end, srt)
        return index, clip, out_file

    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(cut_one, i, clip, s, e) for i, clip, s, e in tasks]
        for fut in as_completed(futures):
            try:
                index, clip, out_file = fut.result()
            except Exception as e:
                print(f"      clip failed: {str(e)[:160]}", flush=True)
                continue
            results.append({**clip, "file": str(out_file)})
            print(f"      [{index}/{len(clips)}] ok: {out_file.name} [{clip['start']:.0f}s - {clip['end']:.0f}s] {clip['title']}", flush=True)

    results.sort(key=lambda r: r["start"])

    (out_path / "clips.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Done. {len(results)} clips in {out_path}/ (total {_fmt(time.time() - t_start)})")
    return results
