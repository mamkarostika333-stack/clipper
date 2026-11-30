import os
import time
from dataclasses import dataclass


@dataclass
class Segment:
    start: float
    end: float
    text: str


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def transcribe(path: str, model_size: str = "small", language: str | None = None) -> list[Segment]:
    from faster_whisper import WhisperModel

    device = os.environ.get("WHISPER_DEVICE", "cuda")  # prefer GPU, fall back to CPU
    if device != "cpu":
        compute = os.environ.get("WHISPER_COMPUTE", "int8_float16")
    else:
        compute = os.environ.get("WHISPER_COMPUTE", "int8")
    beam_size = int(os.environ.get("BEAM_SIZE", "1"))
    model = None
    if device != "cpu":
        try:
            print(f"      loading whisper model '{model_size}' on {device} ({compute})...")
            model = WhisperModel(model_size, device=device, compute_type=compute)
        except Exception as e:
            print(f"      GPU failed ({str(e)[:100]}) - falling back to CPU...", flush=True)
            device = "cpu"
            compute = os.environ.get("WHISPER_COMPUTE", "int8")
    if model is None:
        print(f"      loading whisper model '{model_size}' on {device} ({compute})...")
        model = WhisperModel(model_size, device=device, compute_type=compute)
    segments_iter, info = model.transcribe(
        path,
        language=language,
        vad_filter=True,
        beam_size=beam_size,
        condition_on_previous_text=False,
    )
    duration = info.duration or 0.0
    out: list[Segment] = []
    t0 = time.time()
    for seg in segments_iter:
        text = seg.text.strip()
        if text:
            out.append(Segment(start=seg.start, end=seg.end, text=text))
        if duration:
            elapsed = time.time() - t0
            speed = seg.end / elapsed if elapsed > 1 else 0.0
            eta = (duration - seg.end) / speed if speed else 0.0
            print(
                f"\r      transcription: {seg.end / duration * 100:5.1f}%  "
                f"[{_fmt(seg.end)}/{_fmt(duration)}]"
                + (f"  speed x{speed:.1f}  ETA {_fmt(eta)}" if speed else ""),
                end="",
                flush=True,
            )
    if duration:
        print()
    return out
