import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from .transcribe import Segment

SYSTEM_PROMPT = """You are a strict TikTok/Shorts editor that finds the most engaging moments in a stream/video transcript.
You will receive transcript lines with timestamps in seconds.
Select up to {max_clips} distinct highlight moments that would work as short vertical clips.
Rules:
- Each clip must be between {min_len} and {max_len} seconds long.
- Clips must not overlap.
- Prefer moments with strong emotion, punchlines, big plays, hot takes or a clear story arc.
- Start the clip where the THOUGHT begins, not where the punchline lands: include the necessary setup/lead-in inside the fragment. If the payoff depends on something said earlier, move the start back so the clip is fully understandable on its own. End when the thought is finished, do not cut it mid-sentence.
Quality bar (very important):
- A clip must be understandable WITHOUT the rest of the stream: a self-contained joke, story, argument or big play.
- Skip silence, background gameplay without interesting speech, inside jokes that need earlier context, filler talk and reactions to things not explained in the clip.
- The first 3 seconds must hook the viewer.
- Mentally rate each candidate 1-10 for entertainment value; only include moments you would rate 8 or higher.
- If there are fewer good moments than {max_clips}, return fewer clips. Quality over quantity - a boring clip is worse than a missing one.
- For each clip also write "caption": a short unique post description (1-2 sentences) in the SAME language as the speech. It must match what actually happens in the clip, complement it, grab attention and naturally invite engagement (a question, a reaction request). No clickbait lies, no generic template phrases like "you won't believe".
- For each clip also write "tags": 3 to 6 topical hashtags that match the content of THIS clip (game name, topic names, what is discussed). Never add random popular tags that have nothing to do with the moment.
Respond ONLY with JSON in this exact schema:
{{"clips": [{{"title": "short catchy title", "start": <float seconds>, "end": <float seconds>, "score": <int 1-10>, "reason": "why this moment works", "caption": "post description", "tags": ["#tag1", "#tag2"]}}]}}"""

PICK_PROMPT = """You are given candidate highlight moments (as JSON) found by a first pass over a long stream transcript, each with start/end in seconds, a title, a score and a reason.
Select up to {max_clips} the very best distinct moments for short vertical clips (TikTok/Shorts/Reels).
Rules:
- Chosen clips must not overlap in time.
- Prefer variety: do not pick many moments from the same part of the stream.
- Rank by the score and how entertaining the reason sounds; strongly prefer moments a viewer with zero context would enjoy.
- It is better to return fewer clips than to include boring ones.
- Keep the original start/end values (you may trim them slightly to fit {min_len}-{max_len} seconds).
- For each chosen clip write "caption" (short unique post description in the same language as the speech, based on what happens in the clip, with a natural call to engage) and "tags" (3-6 topical hashtags specific to this clip, no random trending tags).
Respond ONLY with JSON in the same schema:
{{"clips": [{{"title": "...", "start": <float>, "end": <float>, "score": <int 1-10>, "reason": "...", "caption": "post description", "tags": ["#tag1", "#tag2"]}}]}}"""


def _parse_raw(raw: str, min_len: int, max_len: int, max_clips: int = 6) -> list[dict]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`").lstrip()
        if raw.lower().startswith("json"):
            raw = raw[4:]
    try:
        data = json.loads(raw.strip())
    except json.JSONDecodeError:
        first = raw.find("{")
        last = raw.rfind("}")
        if first == -1 or last <= first:
            raise
        data = json.loads(raw[first:last + 1])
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
        entry = {
            "title": str(clip.get("title", "clip")).strip()[:80],
            "start": round(start, 2),
            "end": round(end, 2),
            "reason": str(clip.get("reason", "")).strip(),
            "caption": str(clip.get("caption", "")).strip()[:220],
        }
        tags: list[str] = []
        raw_tags = clip.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = raw_tags.replace(",", " ").split()
        for t in raw_tags:
            t = re.sub(r"[^\w\-]", "", str(t).lstrip("#").strip(), flags=re.UNICODE)
            if t and t.lower() not in [x.lower() for x in tags]:
                tags.append(t)
        entry["tags"] = tags[:6]
        try:
            entry["score"] = int(clip.get("score", 8))
        except (TypeError, ValueError):
            entry["score"] = 8
        result.append(entry)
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


def _post_with_retries(req: urllib.request.Request, service: str) -> dict:
    delays = [10, 30, 60, 120, 180]
    attempt = 0
    while True:
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300]
            low = detail.lower()
            if e.code == 429 and ("per day" in low or "per_day" in low or "daily" in low or "limit: " in low and "day" in low):
                raise RuntimeError(f"{service} daily free limit reached: {detail}") from e
            if e.code in (429, 500, 502, 503) and attempt < len(delays):
                wait = min(delays[attempt], 30) if e.code == 429 else delays[attempt]
                attempt += 1
                print(f"      {service} HTTP {e.code}, retrying in {wait}s... (attempt {attempt}/{len(delays)}) [{detail[:120]}]", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"{service} API error {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < len(delays):
                wait = delays[attempt]
                attempt += 1
                print(f"      {service} did not respond, retrying in {wait}s... (attempt {attempt}/{len(delays)})", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"{service} request failed after retries: {e}") from e


def _ask_proxyapi(prompt: str, transcript: str) -> str:
    api_key = os.environ["PROXYAPI_API_KEY"]
    model = os.environ.get("PROXYAPI_MODEL", "gpt-4o-mini")
    url = "https://api.proxyapi.ru/openai/v1/chat/completions"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    data = _post_with_retries(req, "ProxyAPI")
    content = data["choices"][0]["message"]["content"]
    if not content.strip():
        raise RuntimeError("ProxyAPI returned empty response")
    return content


def _custom_pick_model(base: str, api_key: str) -> str:
    url = base.rstrip("/") + "/models"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    ids = [str(m.get("id", "")) for m in data.get("data", [])]
    if "openrouter" in base:
        ids = [m for m in ids if m.endswith(":free")]

    def score(mid: str) -> int:
        low = mid.lower()
        if any(x in low for x in ("embed", "tts", "rerank", "whisper", "guard", "speech", "image", "vl")):
            return -1
        s = 1
        for name in ("nemotron", "gemma", "deepseek", "qwen", "llama", "mistral", "inkling", "glm"):
            if name in low:
                s += 2
        if "free" in low:
            s += 1
        return s

    best = sorted((m for m in ids if score(m) > 0), key=score, reverse=True)
    return best[0] if best else ""


def _ask_custom(prompt: str, transcript: str) -> str:
    api_key = os.environ["LLM_API_KEY"]
    base = os.environ["LLM_BASE_URL"].rstrip("/")
    model = os.environ.get("LLM_MODEL", "").strip()
    if not model and "openrouter" in base:
        model = _custom_pick_model(base, api_key)
        if model:
            os.environ["LLM_MODEL"] = model
            print(f"      OpenRouter: picked free model '{model}'", flush=True)
    if not model:
        raise RuntimeError("LLM_MODEL is not set (e.g. llama-3.3-70b for Cerebras, deepseek/deepseek-chat:free for OpenRouter)")
    if not base.endswith("/chat/completions"):
        url = base + "/chat/completions"
    else:
        url = base
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        "temperature": 0.3,
        "max_tokens": 8192,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    data = _post_with_retries(req, "LLM")
    content = data["choices"][0]["message"]["content"]
    if not content.strip():
        raise RuntimeError("LLM returned empty response")
    return content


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
    return _extract_text(_post_with_retries(req, "Gemini"))


def _groq_body(prompt: str, transcript: str) -> dict:
    model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
        "reasoning_effort": os.environ.get("GROQ_REASONING", "low"),
        "max_tokens": 8192,
    }


def _groq_headers(api_key: str) -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    }


def _groq_request(url: str, api_key: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=_groq_headers(api_key),
        method="POST",
    )
    return _post_with_retries(req, "Groq")


def _groq_pick_model(api_key: str) -> str:
    url = "https://api.groq.com/openai/v1/models"
    req = urllib.request.Request(url, headers=_groq_headers(api_key))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        try:
            data = _ask_groq_curl(url, api_key, None)
        except Exception:
            return ""
    ids = [m.get("id", "") for m in data.get("data", [])]

    def score(mid: str) -> int:
        low = mid.lower()
        if any(x in low for x in ("whisper", "tts", "guard", "embed", "orpheus")):
            return -1
        s = 1
        if "120b" in low:
            s += 4
        if "70b" in low:
            s += 3
        if "llama" in low or "oss" in low or "qwen" in low:
            s += 2
        if "instruct" in low or "versatile" in low:
            s += 2
        return s

    best = sorted((m for m in ids if score(m) > 0), key=score, reverse=True)
    return best[0] if best else ""


def _ask_groq(prompt: str, transcript: str) -> str:
    api_key = os.environ.get("GROQ_API_KEY")
    url = "https://api.groq.com/openai/v1/chat/completions"
    try:
        data = _groq_request(url, api_key, _groq_body(prompt, transcript))
    except RuntimeError as e:
        msg = str(e)
        if "404" in msg and ("model_not_found" in msg or "does not exist" in msg):
            picked = _groq_pick_model(api_key)
            if picked:
                os.environ["GROQ_MODEL"] = picked
                print(f"      Groq model not found, switching to '{picked}'", flush=True)
                data = _groq_request(url, api_key, _groq_body(prompt, transcript))
            else:
                raise
        elif "json_validate_failed" in msg:
            print("      Groq JSON mode failed, retrying without JSON mode...", flush=True)
            body = _groq_body(prompt, transcript)
            body.pop("response_format", None)
            data = _groq_request(url, api_key, body)
        elif "403" in msg or "1010" in msg or ("404" in msg and "Unknown request URL" in msg):
            print("      Groq blocked the request, retrying via curl...", flush=True)
            data = _ask_groq_curl(url, api_key, _groq_body(prompt, transcript))
        elif "413" in msg or "request too large" in msg.lower():
            print("      request too large, retrying with shorter transcript...", flush=True)
            last_err = e
            for frac in (0.7, 0.4, 0.2):
                try:
                    data = _groq_request(url, api_key, _groq_body(prompt, transcript[: int(len(transcript) * frac)]))
                    last_err = None
                    break
                except Exception as e2:
                    m2 = str(e2)
                    if "413" not in m2 and "too large" not in m2.lower():
                        raise
                    last_err = e2
            if last_err is not None:
                raise last_err
        else:
            raise
    content = data["choices"][0]["message"]["content"]
    if content.strip():
        return content
    print("      Groq returned empty content, retrying with low reasoning...", flush=True)
    body = _groq_body(prompt, transcript)
    body.pop("response_format", None)
    body["reasoning_effort"] = "low"
    data = _groq_request(url, api_key, body)
    content = data["choices"][0]["message"]["content"]
    if not content.strip():
        raise RuntimeError("Groq returned empty response even after retry")
    return content


def _ask_groq_curl(url: str, api_key: str, body: dict | None) -> dict:
    import subprocess
    import tempfile

    cmd = [
        "curl", "-sS",
        "-H", "Content-Type: application/json",
        "-H", f"Authorization: Bearer {api_key}",
        "-H", "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "-m", "600",
    ]
    payload_file = None
    if body is None:
        cmd += ["-X", "GET", url]
    else:
        payload = json.dumps(body, ensure_ascii=False)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            f.write(payload)
            payload_file = f.name
        cmd += ["-X", "POST", "--data", f"@{payload_file}", url]
    proc = None
    try:
        for attempt in range(3):
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if (proc.stdout or "").strip():
                break
            if attempt < 2:
                print(f"      curl attempt {attempt + 1} failed ({(proc.stderr or '')[:80]}), retrying in 10s...", flush=True)
                time.sleep(10)
    finally:
        if payload_file:
            os.unlink(payload_file)
    out = (proc.stdout or "").strip() if proc else ""
    if not out:
        raise RuntimeError(f"Groq curl request failed: {(proc.stderr if proc else '')[:300]}")
    data = json.loads(out)
    if "error" in data:
        raise RuntimeError(f"Groq API error: {json.dumps(data['error'])[:300]}")
    return data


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


def _split_chunks(segments: list[Segment], chunk_seconds: float) -> list[list[Segment]]:
    chunks: list[list[Segment]] = []
    current: list[Segment] = []
    chunk_start: float | None = None
    for seg in segments:
        if chunk_start is None:
            chunk_start = seg.start
        current.append(seg)
        if seg.end - chunk_start >= chunk_seconds:
            chunks.append(current)
            current = []
            chunk_start = None
    if current:
        chunks.append(current)
    return chunks


def _is_daily_limit(e: Exception) -> bool:
    text = str(e).lower()
    return "daily" in text or "tokens per day" in text or "per day" in text or "per-day" in text


def _drop_overlaps(clips: list[dict]) -> list[dict]:
    result: list[dict] = []
    for clip in sorted(clips, key=lambda c: c["start"]):
        if result and clip["start"] < result[-1]["end"]:
            continue
        result.append(clip)
    return result


def _ask_llm(prompt: str, transcript: str) -> str:
    providers = []
    if os.environ.get("PROXYAPI_API_KEY"):
        providers.append(("ProxyAPI", _ask_proxyapi))
    if os.environ.get("LLM_BASE_URL") and os.environ.get("LLM_API_KEY"):
        providers.append(("LLM", _ask_custom))
    if os.environ.get("GROQ_API_KEY"):
        providers.append(("Groq", _ask_groq))
    if os.environ.get("GEMINI_API_KEY"):
        providers.append(("Gemini", _ask_gemini))
    if os.environ.get("MISTRAL_API_KEY"):
        providers.append(("Mistral", _ask_mistral))
    if not providers:
        raise RuntimeError(
            "No API key found: set GROQ_API_KEY (free, from console.groq.com), "
            "GEMINI_API_KEY (free, from aistudio.google.com) or MISTRAL_API_KEY "
            "(free, from console.mistral.ai) in .env"
        )
    # LLM_PRIMARY=Gemini (or Groq/Mistral/LLM/ProxyAPI) - try that provider FIRST
    primary = os.environ.get("LLM_PRIMARY", "").strip().lower()
    if primary:
        providers.sort(key=lambda p: 0 if p[0].lower() == primary else 1)
    print(f"      LLM providers: {', '.join(name for name, _ in providers)}", flush=True)
    errors: list[str] = []
    for name, fn in providers:
        try:
            return fn(prompt, transcript)
        except Exception as e:
            print(f"      {name} failed ({str(e)[:120]}), trying next provider...", flush=True)
            errors.append(f"{name}: {e}")
    raise RuntimeError("all LLM providers failed: " + "; ".join(errors)[:500])


def find_highlights(
    segments: list[Segment],
    max_clips: int = 6,
    min_len: int = 15,
    max_len: int = 60,
) -> list[dict]:
    if not segments:
        return []
    total = segments[-1].end - segments[0].start
    chunk_seconds = int(os.environ.get("CHUNK_MINUTES", "12")) * 60
    if total > 0:
        tokens_per_second = sum(len(s.text) for s in segments) / 2.0 / total
        if tokens_per_second > 0:
            adaptive = int(6500 / tokens_per_second)
            chunk_seconds = min(chunk_seconds, adaptive)

    if total <= chunk_seconds:
        prompt = SYSTEM_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len)
        transcript = "\n".join(f"[{s.start:.1f} - {s.end:.1f}] {s.text}" for s in segments)
        clips: list[dict] = []
        for retry in range(2):
            raw = _ask_llm(prompt, transcript)
            clips = _parse_raw(raw, min_len, max_len, max_clips)
            if clips:
                return clips
            print(f"      LLM returned 0 clips (reply: {raw[:120]!r}), retrying...", flush=True)
            prompt = SYSTEM_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len) + (
                "\n\nIMPORTANT: You MUST return at least 3 clips. An empty list is not acceptable."
            )
        return clips

    per_chunk = max(2, max_clips // 2)
    parallel = max(1, int(os.environ.get("CHUNK_PARALLEL", "3")))

    def analyze_part(i: int, chunk: list[Segment], n_parts: int) -> list[dict]:
        t0 = time.time()
        print(f"      part {i}/{n_parts}...", flush=True)
        prompt = SYSTEM_PROMPT.format(max_clips=per_chunk, min_len=min_len, max_len=max_len)
        transcript = "\n".join(f"[{s.start:.1f} - {s.end:.1f}] {s.text}" for s in chunk)
        try:
            clips = _parse_raw(_ask_llm(prompt, transcript), min_len, max_len, per_chunk)
        except Exception as e:
            if _is_daily_limit(e):
                raise
            print(f"      part {i} failed ({e}), skipping", flush=True)
            return []
        print(f"      part {i}/{n_parts} done in {time.time() - t0:.0f}s", flush=True)
        return clips

    def run_parts() -> list[dict]:
        parts = _split_chunks(segments, chunk_seconds)
        print(f"      long video ({int(total // 60)} min) -> analyzing in {len(parts)} parts ({parallel} at a time)")
        found: list[dict] = []
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = {pool.submit(analyze_part, i, chunk, len(parts)): i for i, chunk in enumerate(parts, start=1)}
            daily: Exception | None = None
            for fut in as_completed(futures):
                try:
                    found.extend(fut.result())
                except Exception as e:
                    if _is_daily_limit(e):
                        daily = e
                        break
                    print(f"      part {futures[fut]} failed ({e}), skipping", flush=True)
            if daily is not None:
                for fut in futures:
                    fut.cancel()
                raise daily
        return found

    candidates: list[dict] | None = None
    for attempt in range(2):
        try:
            if total <= chunk_seconds:
                prompt = SYSTEM_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len)
                transcript = "\n".join(f"[{s.start:.1f} - {s.end:.1f}] {s.text}" for s in segments)
                candidates = _parse_raw(_ask_llm(prompt, transcript), min_len, max_len, max_clips)
            else:
                candidates = run_parts()
            break
        except Exception as e:
            if attempt or not (_is_daily_limit(e) and os.environ.get("GEMINI_API_KEY")):
                raise
            print("      Groq daily limit reached -> switching to Gemini with bigger chunks", flush=True)
            os.environ.pop("GROQ_API_KEY", None)
            gemini_chunk = 1200
            if tokens_per_second > 0:
                gemini_chunk = min(gemini_chunk, int(100000 / tokens_per_second))
            chunk_seconds = max(600, gemini_chunk)
            print(f"      retrying with chunk size {chunk_seconds // 60} min", flush=True)

    assert candidates is not None
    print(f"      collected {len(candidates)} candidates")

    if not candidates:
        raise RuntimeError("LLM returned no candidates for any part")

    print(f"      final pick from {len(candidates)} candidates...")
    pick_prompt = PICK_PROMPT.format(max_clips=max_clips, min_len=min_len, max_len=max_len)
    try:
        raw = _ask_llm(pick_prompt, json.dumps(candidates, ensure_ascii=False))
        clips = _parse_raw(raw, min_len, max_len, max_clips)
    except Exception:
        clips = candidates
    strong = [c for c in clips if c.get("score", 8) >= int(os.environ.get("MIN_SCORE", "7"))]
    if strong:
        clips = strong
    return _drop_overlaps(clips)[:max_clips]
