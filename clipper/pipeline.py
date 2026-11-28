import json
import time
from pathlib import Path

from .cutter import build_srt, cut_vertical, _safe_name
from .downloader import download_video, is_url
from .highlights import find_highlights
from .transcribe import Segment, transcribe


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _load_segments(cache_file: Path) -> list[Segment] | None:
    if not cache_file.exists():
        return None
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    return [Segment(start=s["start"], end=s["end"], text=s["text"]) for s in data]


def run_pipeline(
    src: str,
    out_dir: str = "output",
    max_clips: int = 6,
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

    segments = _load_segments(cache_file)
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
        print(f"      {len(segments)} segments, took {_fmt(time.time() - t0)} (cached)")

    print("[2/3] Asking LLM for highlights...")
    t0 = time.time()
    clips = find_highlights(segments, max_clips=max_clips, min_len=min_len, max_len=max_len)
    print(f"      {len(clips)} clips found, took {_fmt(time.time() - t0)}")

    print("[3/3] Cutting vertical clips...")
    t0 = time.time()
    results = []
    for i, clip in enumerate(clips, start=1):
        name = _safe_name(clip["title"], i)
        srt = None
        if with_subs:
            srt = build_srt(segments, clip["start"], clip["end"], out_path / f"{name}.srt")
        out_file = cut_vertical(src, out_path / f"{name}.mp4", clip["start"], clip["end"], srt)
        results.append({**clip, "file": str(out_file)})
        print(f"      [{i}/{len(clips)}] ok: {out_file.name} [{clip['start']:.0f}s - {clip['end']:.0f}s] {clip['title']}")

    (out_path / "clips.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Done. {len(results)} clips in {out_path}/ (total {_fmt(time.time() - t_start)})")
    return results
