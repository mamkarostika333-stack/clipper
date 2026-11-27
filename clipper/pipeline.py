import json
from pathlib import Path

from .cutter import build_srt, cut_vertical, _safe_name
from .highlights import find_highlights
from .transcribe import Segment, transcribe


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
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    print(f"[1/3] Transcribing {src} (whisper model: {whisper_model})...")
    segments = transcribe(src, model_size=whisper_model, language=language)
    print(f"      {len(segments)} transcript segments")

    print("[2/3] Asking LLM for highlights...")
    clips = find_highlights(segments, max_clips=max_clips, min_len=min_len, max_len=max_len)
    print(f"      {len(clips)} clips found")

    print("[3/3] Cutting vertical clips...")
    results = []
    for i, clip in enumerate(clips, start=1):
        name = _safe_name(clip["title"], i)
        srt = None
        if with_subs:
            srt = build_srt(segments, clip["start"], clip["end"], out_path / f"{name}.srt")
        out_file = cut_vertical(src, out_path / f"{name}.mp4", clip["start"], clip["end"], srt)
        results.append({**clip, "file": str(out_file)})
        print(f"      ok: {out_file} [{clip['start']:.0f}s - {clip['end']:.0f}s] {clip['title']}")

    (out_path / "clips.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Done. {len(results)} clips in {out_path}/")
    return results
