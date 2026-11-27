from dataclasses import dataclass


@dataclass
class Segment:
    start: float
    end: float
    text: str


def transcribe(path: str, model_size: str = "small", language: str | None = None) -> list[Segment]:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="auto", compute_type="auto")
    segments, _info = model.transcribe(
        path,
        language=language,
        vad_filter=True,
    )
    return [
        Segment(start=seg.start, end=seg.end, text=seg.text.strip())
        for seg in segments
        if seg.text.strip()
    ]
