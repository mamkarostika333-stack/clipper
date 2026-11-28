import json
import os
import time
import urllib.error
import urllib.request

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


def _parse_raw(raw: str, min_len: int, max_len: int) -> list[dict]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`").lstrip()
        if raw.lower().startswith("json"):
            raw = raw[4:]
    data = json.loads(raw.strip())
    return _clamp(data.get("clips", [])[:max_clips], min_len, max_len)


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


def _extract_text(data: dict) -> str:
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    texts: list[str] = []

    def walk(value) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("text"), str):
                texts.append(value["text"])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(data.get("output", data))
    return "\n".join(texts)


def _ask_gemini(prompt: str, transcript: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    body = {
        "model": model,
        "input": [{"type": "text", "text": prompt + "\n\nTRANSCRIPT:\n" + transcript}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    delays = [10, 30, 60, 120, 180]
    for attempt, delay in enumerate([0] + delays):
        if delay:
            print(f"      Gemini did not respond, retrying in {delay}s... (attempt {attempt}/{len(delays)})")
            time.sleep(delay)
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if delay == delays[-1]:
                raise RuntimeError(f"Gemini request failed after retries: {e}") from e
            continue
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300]
            if e.code in (429, 500, 503) and delay != delays[-1]:
                continue
            raise RuntimeError(f"Gemini API error {e.code}: {detail}") from e
    return _extract_text(data)


def _ask_mistral(prompt: str, transcript: str) -> str:
    from mistralai import Mistral

    client = Mistral(api_key=os.environ["MISTRAL_API_KEY"])
    model_name = os.environ.get("LLM_MODEL", "mistral-small-latest")
    response = client.chat.complete(
        model=model_name,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        temperature=0.3,
        response_format={"type": "json_object"},
    )
    return response.choices[0].message.content


def find_highlights(
    segments: list[Segment],
    max_clips: int = 6,
    min_len: int = 15,
    max_len: int = 60,
) -> list[dict]:
    prompt = SYSTEM_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len)
    transcript = "\n".join(f"[{s.start:.1f} - {s.end:.1f}] {s.text}" for s in segments)

    if os.environ.get("GEMINI_API_KEY"):
        raw = _ask_gemini(prompt, transcript)
    elif os.environ.get("MISTRAL_API_KEY"):
        raw = _ask_mistral(prompt, transcript)
    else:
        raise RuntimeError(
            "No API key found: set GEMINI_API_KEY (free, from aistudio.google.com) "
            "or MISTRAL_API_KEY in .env"
        )
    return _parse_raw(raw, min_len, max_len)
