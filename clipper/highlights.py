import json
import os

from mistralai import Mistral

from .transcribe import Segment

SYSTEM_PROMPT = """You are an editor that finds the most engaging moments in a stream/video transcript.
You will receive transcript lines with timestamps in seconds.
Select up to {max_clips} distinct highlight moments that would work as short vertical clips (TikTok/Shorts/Reels).
Rules:
- Each clip must be between {min_len} and {max_len} seconds long.
- Clips must not overlap.
- Prefer moments with strong emotion, punchlines, big plays, hot takes or a clear story arc.
- A clip should start a couple of seconds before the key moment and end after it.
Respond ONLY with JSON in this exact schema:
{{"clips": [{{"title": "short catchy title", "start": <float seconds>, "end": <float seconds>, "reason": "why this moment works"}}]}}"""


def _clamp(clips: list[dict], min_len: int, max_len: int) -> list[dict]:
    result = []
    for clip in clips:
        start = max(0.0, float(clip.get("start", 0)))
        end = float(clip.get("end", 0))
        if end - start < min_len:
            end = start + min_len
        if end - start > max_len:
            end = start + max_len
        result.append({
            "title": str(clip.get("title", "clip")).strip()[:80],
            "start": round(start, 2),
            "end": round(end, 2),
            "reason": str(clip.get("reason", "")).strip(),
        })
    result.sort(key=lambda c: c["start"])
    return result


def find_highlights(
    segments: list[Segment],
    max_clips: int = 6,
    min_len: int = 15,
    max_len: int = 60,
) -> list[dict]:
    api_key = os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        raise RuntimeError("MISTRAL_API_KEY is not set (copy .env.example to .env)")

    model_name = os.environ.get("LLM_MODEL", "mistral-small-latest")
    client = Mistral(api_key=api_key)

    transcript = "\n".join(f"[{s.start:.1f} - {s.end:.1f}] {s.text}" for s in segments)
    prompt = SYSTEM_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len)

    response = client.chat.complete(
        model=model_name,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        temperature=0.3,
        response_format={"type": "json_object"},
    )
    data = json.loads(response.choices[0].message.content)
    return _clamp(data.get("clips", []), min_len, max_len)
