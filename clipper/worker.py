"""Background worker: download -> transcribe -> LLM analysis -> fragments in DB."""
import threading
import time
from pathlib import Path

from . import library, store
from .downloader import download_video, is_url
from .highlights import find_highlights
from .pipeline import (
    _load_segments, _probe_duration, resolve_video_id, resolve_webcam, url_video_id,
)
from .transcribe import Segment, transcribe

_STOPWORDS = {
    "это", "что", "как", "так", "все", "всё", "быть", "чтобы", "который",
    "которые", "когда", "там", "или", "если", "для", "его", "их", "ним",
    "она", "они", "тоже", "только", "очень", "теперь", "потом", "даже",
    "ведь", "вот", "меня", "тебя", "себя", "человек", "люди", "друзья",
    "the", "and", "that", "this", "with", "for", "you", "your", "have",
    "just", "like", "was", "were", "they", "them", "from", "what", "when",
    "will", "about", "would", "could", "there", "their", "going", "gonna",
}


def _keywords(text: str, n: int = 3) -> list[str]:
    """Top-n meaningful words of the text (stable order, no AI)."""
    import re as _re
    words = _re.findall(r"[а-яёa-z]{4,}", text.lower())
    counts: dict[str, int] = {}
    first: dict[str, int] = {}
    for i, w in enumerate(words):
        if w in _STOPWORDS:
            continue
        counts[w] = counts.get(w, 0) + 1
        first.setdefault(w, i)
    ranked = sorted(counts, key=lambda w: (-counts[w], first[w]))
    return ranked[:n]


def _caption_from_text(text: str) -> tuple[str, str]:
    """Build (caption, hashtags) from the real speech of a clip part."""
    import re as _re
    if not text:
        return "", ""
    text = _re.sub(r"\[[^\]]*\]", " ", text)  # [music], [applause]
    text = _re.sub(r"\s+", " ", text).strip()
    best = ""
    for part in _re.split(r"(?<=[.!?…])\s+", text):
        if len(part.split()) >= 4:  # first meaningful sentence
            best = part.strip()
            break
    if not best:
        best = text[:120].rsplit(" ", 1)[0] if len(text) > 120 else text
    if len(best) > 120:
        best = best[:120].rsplit(" ", 1)[0] + "…"
    tags = " ".join("#" + w for w in _keywords(text))
    tags = (tags + " #shorts").strip()
    return best, tags


def _write_caption_file(clip_path: Path, fragment: dict) -> None:
    """Save description + hashtags next to the clip for easy copy-paste when posting."""
    caption = (fragment.get("caption") or "").strip()
    hashtags = (fragment.get("hashtags") or "").strip()
    if not caption and not hashtags:
        return
    txt = clip_path.with_suffix(".txt")
    if txt.exists():
        return
    lines = []
    if caption:
        lines.append(caption)
    if hashtags:
        lines.append("")
        lines.append(hashtags)
    try:
        txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass


class SourceWorker:
    """Processes one source at a time. Cancel checks between stages."""

    def __init__(self, on_progress=None):
        self.on_progress = on_progress or (lambda msg: None)
        self.cancel_event = threading.Event()
        self.busy = threading.Lock()

    # ---- helpers ----

    def _cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def process(self, source_id: int) -> None:
        if not self.busy.acquire(blocking=False):
            self.on_progress("Уже идёт обработка другого видео — подожди.")
            return
        try:
            self._process(source_id)
        except Exception as e:
            msg = str(e)[:300]
            if "getaddrinfo" in msg:
                msg = "YouTube недоступен — включи v2rayN (VPN) и попробуй снова: " + msg
            if "no candidates" in msg:
                # transcript is ready and cached; only the LLM (interesting
                # moments) failed - simple cutting still works, don't block it
                store.set_status(source_id, "analyzed")
                self.on_progress("ИИ не нашёл интересные моменты (проверь ключи ИИ и VPN). Но нарезка работает: ✂ Создать клипы → НЕТ.")
            else:
                store.set_status(source_id, "error", msg)
                self.on_progress(f"Ошибка: {msg[:160]}")
        finally:
            self.busy.release()

    def _process(self, source_id: int) -> None:
        src_row = store.get_source(source_id)
        if not src_row:
            self.on_progress("Источник не найден.")
            return
        src, video_id = src_row["path"], ""
        out_path = Path("output")
        out_path.mkdir(parents=True, exist_ok=True)

        # ---- stage 0: download (for links) ----
        # legacy flat layout: the shared output/source.mp4 may hold a DIFFERENT
        # video than this row's url (a later download overwrote it) - detect via
        # the marker and re-download the right video
        if src and Path(src).exists() and Path(src).name == "source.mp4" and src_row["url"]:
            expected = url_video_id(src_row["url"])
            actual = resolve_video_id(src, "", out_path)
            if expected and actual != expected:
                self.on_progress(f"Файл на диске от другого ролика ({actual}) - перекачиваю правильный ({expected})...")
                src = ""
        if not src or not Path(src).exists():
            if not src_row["url"]:
                store.set_status(source_id, "error", "file not found and no url")
                self.on_progress("Файл не найден и ссылки нет.")
                return
            if self._cancelled():
                return
            store.set_status(source_id, "analyzing")
            self.on_progress("Скачивание видео...")
            src, video_id = download_video(src_row["url"], out_path)
            store.set_path(source_id, src)  # remember where the file landed

        path = Path(src)
        if video_id == "":
            video_id = resolve_video_id(str(path), "", out_path)

        # ---- stage 1: metadata (if unknown) + transcript ----
        if self._cancelled():
            store.set_status(source_id, "pending")
            return
        meta = library.ffprobe_meta(path)
        if meta:
            store.set_meta(
                source_id,
                duration=meta["duration"], width=meta["width"], height=meta["height"],
                fps=meta["fps"], audio_streams=meta["audio_streams"],
                title=src_row["title"] or meta["title"] or path.stem,
            )
        store.set_status(source_id, "analyzing")
        self.on_progress("Расшифровка речи (Whisper)...")

        cache_file = out_path / f"transcript_{video_id}.json"
        segments = _load_segments(cache_file, str(path))
        if segments is None:
            whisper_model = __import__("os").environ.get("WHISPER_MODEL", "small")
            language = __import__("os").environ.get("LANGUAGE", None) or "ru"
            segments = transcribe(str(path), model_size=whisper_model, language=language)
            cache_file.write_text(
                __import__("json").dumps(
                    [{"start": s.start, "end": s.end, "text": s.text} for s in segments],
                    ensure_ascii=False, indent=2,
                ),
                encoding="utf-8",
            )
        if not segments:
            store.set_status(source_id, "error", "empty transcript")
            self.on_progress("Расшифровка пуста — видео без речи?")
            return

        # ---- stage 2: LLM analysis ----
        if self._cancelled():
            store.set_status(source_id, "pending")
            return
        self.on_progress("ИИ ищет интересные моменты (может занять минуту)...")
        min_len = int(__import__("os").environ.get("MIN_LEN", "15"))
        max_len = int(__import__("os").environ.get("MAX_LEN", "60"))
        os_environ = __import__("os").environ
        max_clips = int(__import__("os").environ.get("MAX_CLIPS", "10"))
        try:
            clips = find_highlights(
                segments, max_clips=max_clips, min_len=min_len, max_len=max_len,
            )
        except RuntimeError as e:
            if "no candidates" not in str(e):
                raise
            self.on_progress("Запрос не влез в лимит — повтор с мелкими кусками...")
            saved = {k: os_environ.get(k) for k in ("CHUNK_MINUTES", "CHUNK_PARALLEL")}
            os_environ["CHUNK_MINUTES"] = "3"
            os_environ["CHUNK_PARALLEL"] = "1"
            try:
                clips = find_highlights(
                    segments, max_clips=max_clips, min_len=min_len, max_len=max_len,
                )
            finally:
                for k, v in saved.items():
                    if v is None:
                        os_environ.pop(k, None)
                    else:
                        os_environ[k] = v
        if self._cancelled():
            store.set_status(source_id, "pending")
            return

        # ---- stage 3: save fragments ----
        con_count = 0
        for c in clips:
            # skip near-duplicates from repeated analyses (LLM shifts starts a bit)
            if store.fragment_overlaps(source_id, c["start"], c["end"]):
                continue
            store.add_fragment(
                source_id,
                start=c["start"], end=c["end"], duration=round(c["end"] - c["start"], 2),
                description=f"{c.get('title', '')}: {c.get('reason', '')}".strip(": "),
                topic="", score=c.get("score", 0),
                caption=c.get("caption", ""),
                hashtags=" ".join("#" + t for t in c.get("tags", [])),
            )
            con_count += 1

        store.set_status(source_id, "analyzed")
        self.on_progress(f"Найдено фрагментов: {len(clips)} (новых: {con_count}) — нарезаю клипы...")
        # auto-cut right after analysis (env AUTO_CUT=0 to disable)
        if __import__("os").environ.get("AUTO_CUT", "1") != "0":
            try:
                self._generate_clips(source_id)  # same thread: busy lock is already held
            except Exception as e:
                msg = str(e)[:300]
                store.set_status(source_id, "error", msg)
                self.on_progress(f"Ошибка нарезки: {msg[:160]}")

    def start(self, source_id: int) -> threading.Thread:
        t = threading.Thread(target=self.process, args=(source_id,), daemon=True)
        t.start()
        return t

    def start_download(self, source_id: int) -> threading.Thread:
        t = threading.Thread(target=self.download_only, args=(source_id,), daemon=True)
        t.start()
        return t

    def download_only(self, source_id: int) -> None:
        """Download ONLY (with SponsorBlock ad-cut) - no Whisper, no AI, no cutting."""
        if not self.busy.acquire(blocking=False):
            self.on_progress("Уже идёт обработка другого видео — подожди.")
            return
        try:
            src_row = store.get_source(source_id)
            if not src_row:
                self.on_progress("Источник не найден.")
                return
            stale = False
            if src_row["path"] and Path(src_row["path"]).exists() and src_row["url"]:
                p = Path(src_row["path"])
                expected = url_video_id(src_row["url"])
                if expected and p.name == "source.mp4":
                    actual = resolve_video_id(str(p), "", Path("output"))
                    if actual != expected:
                        self.on_progress(f"Файл на диске от другого ролика ({actual}) - перекачиваю правильный ({expected})...")
                        stale = True
            if src_row["path"] and Path(src_row["path"]).exists() and not stale:
                store.set_status(source_id, "downloaded")
                self.on_progress("Видео уже скачано — нарезай через ✂ Создать клипы.")
                return
            if not src_row["url"]:
                self.on_progress("Это локальный файл — скачивать нечего.")
                return
            if self._cancelled():
                return
            store.set_status(source_id, "analyzing")
            self.on_progress("Скачиваю видео (только скачивание, без нарезки)...")
            src, video_id = download_video(src_row["url"], Path("output"))
            store.set_path(source_id, src)
            meta = library.ffprobe_meta(Path(src))
            if meta:
                store.set_meta(
                    source_id,
                    duration=meta["duration"], width=meta["width"], height=meta["height"],
                    fps=meta["fps"], audio_streams=meta["audio_streams"],
                    title=src_row["title"] or meta["title"] or Path(src).stem,
                )
            if self._cancelled():
                store.set_status(source_id, "downloaded")
                return
            store.set_status(source_id, "downloaded")
            self.on_progress("Готово: видео скачано (реклама вырезана). Нарезка НЕ запускалась.")
        except Exception as e:
            msg = str(e)[:300]
            if "getaddrinfo" in msg:
                msg = "YouTube недоступен — включи v2rayN (VPN) и попробуй снова: " + msg
            store.set_status(source_id, "error", msg)
            self.on_progress(f"Ошибка: {msg[:160]}")
        finally:
            self.busy.release()

    def cancel(self) -> None:
        self.cancel_event.set()


    # ---------- clip generation (stage: fragments -> vertical clips) ----------

    def generate_clips_async(self, source_id: int, want: int | None = None,
                             full: bool = False) -> threading.Thread:
        t = threading.Thread(target=self.generate_clips, args=(source_id, want, full), daemon=True)
        t.start()
        return t

    def generate_clips(self, source_id: int, want: int | None = None,
                       full: bool = False) -> None:
        import os
        if not self.busy.acquire(blocking=False):
            self.on_progress("Уже идёт обработка другого видео — подожди.")
            return
        try:
            self._generate_clips(source_id, want=want, full=full)
        except Exception as e:
            msg = str(e)[:300]
            store.set_status(source_id, "error", msg)
            self.on_progress(f"Ошибка нарезки: {msg[:160]}")
        finally:
            self.busy.release()

    def _extend_fragments(self, source_id: int, src: str, video_id: str, want: int) -> int:
        """Find MORE highlights with the LLM so the source reaches `want` clips.

        Re-runs the analysis with max_clips=want; near-duplicates of already
        stored fragments are skipped by fragment_overlaps. Returns added count.
        """
        import os
        from .highlights import find_highlights
        out_path = Path("output")
        cache_file = out_path / f"transcript_{video_id}.json"
        if not cache_file.exists():
            alt = out_path / f"transcript_{Path(src).stem}.json"
            if alt.exists():
                cache_file = alt
        segments = _load_segments(cache_file, src) or []
        if not segments:
            self.on_progress("Нет транскрипта в кэше - сначала Обработать это видео.")
            return 0
        have = len([f for f in store.list_fragments(source_id) if f["status"] == "found"])
        need = max(0, want - have)
        if need <= 0:
            return 0
        self.on_progress(f"Ищу ещё моменты (расширенный анализ до {want} клипов)...")
        min_len = int(os.environ.get("MIN_LEN", "15"))
        max_len = int(os.environ.get("MAX_LEN", "60"))
        try:
            clips = find_highlights(segments, max_clips=want, min_len=min_len, max_len=max_len)
        except Exception as e:
            self.on_progress(f"Расширенный анализ не удался: {str(e)[:140]}")
            return 0
        added = 0
        for c in clips:
            if store.fragment_overlaps(source_id, c["start"], c["end"]):
                continue
            store.add_fragment(
                source_id,
                start=c["start"], end=c["end"], duration=round(c["end"] - c["start"], 2),
                description=f"{c.get('title', '')}: {c.get('reason', '')}".strip(": "),
                topic="", score=c.get("score", 0),
                caption=c.get("caption", ""),
                hashtags=" ".join("#" + t for t in c.get("tags", [])),
            )
            added += 1
            if have + added >= want:
                break
        self.on_progress(f"Расширенный анализ: добавлено фрагментов: {added}.")
        return added

    def _unique_captions(self, source_id: int, fragments: list[dict],
                         segments: list) -> None:
        """Fill empty/template captions with UNIQUE text built from the real
        speech of each part (local transcript - no AI, no rate limits).
        Real AI captions are never touched."""
        import os
        import re as _re
        if not segments or os.environ.get("SIMPLE_SUBS", "1") != "1":
            return
        auto = _re.compile(r" - часть \d+ из \d+$")
        targets = [
            f for f in fragments
            if not (f.get("caption") or "").strip()
            or auto.search((f.get("caption") or "").strip())
        ]
        if not targets:
            return
        con = store.connect()
        try:
            for f in targets:
                a, b = float(f["start"]), float(f["end"])
                text = " ".join(
                    s.text for s in segments
                    if s.end > a + 0.5 and s.start < b - 0.5
                ).strip()
                cap, tags = _caption_from_text(text)
                if not cap:
                    continue
                f["caption"], f["hashtags"] = cap, tags
                con.execute(
                    "UPDATE fragments SET caption=?, hashtags=? WHERE id=?",
                    (cap, tags, f["id"]),
                )
            con.commit()
        finally:
            con.close()

    def _full_fragments(self, source_id: int, src: str,
                        parts: int | None = None) -> list[dict]:
        """Mode 'whole video': EXACTLY N sequential fragments, 0..end.

        Chunks are ~MAX_LEN (60s) long and always start at 0:00.
        parts=None -> the whole video; parts=N -> only the FIRST N clips
        (the rest of the video is not cut). The result is always exactly
        the new chunk list: old full fragments from previous runs that do not
        match the new chunks are removed (with their clip rows), matching ones
        that are already on disk are kept and just re-registered. Part 1
        always starts at 0 - the beginning is never skipped.
        """
        import os
        from .cutter import _safe_name
        dur = _probe_duration(src)
        if not dur or dur <= 0:
            return []
        max_len = int(os.environ.get("MAX_LEN", "60"))
        min_len = int(os.environ.get("MIN_LEN", "15"))
        # sequential ~max_len chunks FROM THE VERY START of the video;
        # parts=N limits it to the FIRST N clips (the rest is not cut)
        chunks: list[tuple[float, float]] = []
        t = 0.0
        while t < dur - 0.5:
            e = min(t + max_len, dur)
            if 0 < dur - e < min_len:
                e = dur  # don't leave a tiny tail clip
            chunks.append((round(t, 2), round(e, 2)))
            t = e
        if parts and parts > 0:
            chunks = chunks[:parts]
        total = len(chunks)
        srow = store.get_source(source_id) or {}
        stitle = (srow.get("title") or "").strip()

        def _auto_caption(i: int) -> str:
            base = stitle or "Видео"
            return f"{base} - часть {i} из {total}"

        auto_tags = "#shorts"
        out_dir = Path("output") / resolve_video_id(src, "", Path("output"))
        con = store.connect()
        try:
            used = [dict(r) for r in con.execute(
                "SELECT * FROM fragments WHERE source_id=? AND topic='full' AND status='used' ORDER BY start",
                (source_id,),
            )]
            keep_ids, drop_ids = [], []
            for f in used:
                name = _safe_name(f["description"] or f"clip_{f['id']}", f["id"])
                on_disk = (out_dir / f"{name}.mp4").exists()
                match = any(abs(f["start"] - a) < 1 and abs(f["end"] - b) < 1
                            for a, b in chunks)
                (keep_ids if (match and on_disk) else drop_ids).append(f["id"])
            # remove everything from previous full runs that the new chunk
            # plan replaces (stale 'found' ones and non-matching 'used' ones)
            if drop_ids:
                q = ",".join("?" for _ in drop_ids)
                con.execute(f"DELETE FROM fragments WHERE id IN ({q})", drop_ids)
                con.execute(
                    f"DELETE FROM clips WHERE source_id=? AND fragment_id IN ({q})",
                    [source_id] + drop_ids,
                )
            con.execute(
                "DELETE FROM fragments WHERE source_id=? AND topic='full' AND status='found'",
                (source_id,),
            )
            con.commit()
            kept = [dict(r) for r in con.execute(
                f"SELECT * FROM fragments WHERE id IN ({','.join('?' for _ in keep_ids)}) ORDER BY start",
                keep_ids,
            )] if keep_ids else []
        finally:
            con.close()
        # create fragments for chunks that are not already on disk
        backfill: list[tuple[int, str]] = []
        for i, (a, b) in enumerate(chunks, start=1):
            match = next(
                (k for k in kept if abs(k["start"] - a) < 1 and abs(k["end"] - b) < 1),
                None,
            )
            if match is not None:
                # this part is already cut - keep the existing one;
                # backfill an auto description if the fragment has none (no AI)
                if not (match.get("caption") or "").strip():
                    backfill.append((match["id"], _auto_caption(i)))
                continue
            store.add_fragment(
                source_id, start=a, end=b, duration=round(b - a, 2),
                description=f"Весь ролик часть {i}", topic="full", score=0,
                caption=_auto_caption(i), hashtags=auto_tags,
            )
        if backfill:
            con = store.connect()
            try:
                for fid, cap in backfill:
                    con.execute(
                        "UPDATE fragments SET caption=? WHERE id=?"
                        " AND (caption IS NULL OR caption='')",
                        (cap, fid),
                    )
                con.commit()
            finally:
                con.close()
        return [f for f in store.list_fragments(source_id) if f["topic"] == "full"]

    def _generate_clips(self, source_id: int, want: int | None = None,
                        full: bool = False) -> None:
        import os
        import json as _json
        from .cutter import build_srt, cut_vertical, pad_start, pad_end, _safe_name
        from . import qc

        row = store.get_source(source_id)
        if not row:
            self.on_progress("Источник не найден.")
            return
        src = row["path"]
        if not src or not Path(src).exists():
            # path lost (e.g. downloaded in a previous session) - re-download from url
            if row["url"]:
                self.on_progress("Файл не найден - скачиваю заново по ссылке...")
                from .downloader import download_video as _dl
                out_path = Path("output")
                out_path.mkdir(parents=True, exist_ok=True)
                src, video_id = _dl(row["url"], out_path)
                store.set_path(source_id, src)
            else:
                store.set_status(source_id, "error", "source file missing")
                self.on_progress("Файл видео не найден и ссылки нет.")
                return
        # 'downloaded' sources (Download-only button) are cuttable as-is:
        # full mode needs no transcript, AI mode just won't find segments
        if row["status"] not in ("analyzed", "processed", "downloaded"):
            self.on_progress("Сначала проанализируй видео (▶ Обработать).")
            return

        out_path = Path("output")
        video_id = resolve_video_id(src, "", out_path)
        out_dir = out_path / video_id
        out_dir.mkdir(parents=True, exist_ok=True)

        if full:
            # whole video, start to finish, sequential clips (want = user count)
            fragments = self._full_fragments(source_id, src, parts=want)
            if not fragments:
                self.on_progress("Не получилось определить длину видео.")
                return
            self.on_progress(f"Весь ролик: нарезаю {len(fragments)} клипов подряд...")
        else:
            # AI mode: never touch topic='full' parts (they belong to the
            # whole-video mode and are managed there exclusively)
            fragments = [f for f in store.list_fragments(source_id)
                         if f["status"] == "found" and (f.get("topic") or "") != "full"]
            # recovery: fragments already cut before - their files exist (just
            # re-register them) or were deleted (re-cut them)
            for f in store.list_fragments(source_id):
                if f["status"] == "used" and (f.get("topic") or "") != "full":
                    fragments.append(f)
            if not fragments and not want:
                self.on_progress("Нет фрагментов для нарезки.")
                return
            # the user asked for more clips than found - extended LLM analysis first
            if want and want > len(fragments):
                self._extend_fragments(source_id, src, video_id, want)
                fragments = [f for f in store.list_fragments(source_id)
                             if f["status"] == "found" and (f.get("topic") or "") != "full"]
                for f in store.list_fragments(source_id):
                    if f["status"] == "used" and (f.get("topic") or "") != "full":
                        fragments.append(f)
            if not fragments:
                self.on_progress("Фрагментов так и не нашлось - попробуй Обработать заново.")
                return
            # user asked for fewer clips than found - cut only the best ones
            if want and len(fragments) > want:
                top = sorted(fragments, key=lambda f: (-(f.get("score") or 0), f["start"]))[:want]
                fragments = top
            self.on_progress(f"Интересные моменты ИИ: нарезаю {len(fragments)} клипов"
                             + (f" (запрошено {want})" if want else "") + "...")
        cache_file = out_path / f"transcript_{video_id}.json"
        if not cache_file.exists():
            # older runs saved the cache under the file name (transcript_source.json)
            alt = out_path / f"transcript_{Path(src).stem}.json"
            if alt.exists():
                cache_file = alt
        segments = _load_segments(cache_file, src)
        if not segments and os.environ.get("SIMPLE_SUBS", "1") == "1":
            # no transcript yet - create one LOCALLY (Whisper, no API limits).
            # Needed for subtitles AND unique descriptions of simple clips.
            self.on_progress("Расшифровываю видео локально (Whisper) - нужно для субтитров и уникальных описаний, займёт пару минут...")
            try:
                segments = transcribe(
                    src, model_size=os.environ.get("WHISPER_MODEL", "small"),
                    language=os.environ.get("LANGUAGE") or None,
                )
                cache_file.write_text(
                    _json.dumps(
                        [{"start": s.start, "end": s.end, "text": s.text} for s in segments],
                        ensure_ascii=False, indent=2,
                    ),
                    encoding="utf-8",
                )
                self.on_progress(f"Расшифровка готова: {len(segments)} фрагментов речи.")
            except Exception as e:
                print(f"      transcription failed: {e}", flush=True)
                segments = []
        segments = segments or []

        webcam = resolve_webcam(src, video_id, out_path)
        if webcam:
            os.environ["WEBCAM_CROP"] = webcam

        min_len = int(os.environ.get("MIN_LEN", "15"))
        max_len = int(os.environ.get("MAX_LEN", "60"))
        store.set_status(source_id, "analyzing")

        # unique descriptions + hashtags from the real speech of each part
        # (AI clips keep their own texts - only EMPTY captions are filled)
        try:
            self._unique_captions(source_id, fragments, segments)
        except Exception as e:
            print(f"      unique captions failed: {e}", flush=True)

        total, done, failed = len(fragments), 0, 0
        print(f"      cutting {total} clips (subs: {'yes' if segments else 'NO - transcript not loaded!'}, webcam: {'yes' if webcam else 'no'})", flush=True)
        prev_end = None  # end of the previous (by time) rendered clip - clips must not share content
        for idx, f in enumerate(sorted(fragments, key=lambda x: (x["start"], x["id"])), start=1):
            if self._cancelled():
                store.set_status(source_id, "analyzed")
                self.on_progress("Нарезка остановлена.")
                return
            name = _safe_name(f["description"] or f"clip_{f['id']}", f["id"])  # stable name across runs
            clip_path = out_path / video_id / f"{name}.mp4"
            if clip_path.exists():
                # file already rendered - register in DB if missing, then skip
                existing = store.add_clip(
                    path=str(clip_path), source_id=source_id, fragment_id=f["id"],
                    category=row["category"] or "",
                    caption=f.get("caption", ""), hashtags=f.get("hashtags", ""),
                )
                if existing:
                    store.set_clip_status(existing, "pending_review")
                _write_caption_file(clip_path, f)
                done += 1
                continue
            if full:
                # whole-video mode: the chunk IS the clip - exact boundaries,
                # no lead-in padding and no max_len cap (parts can be minutes long)
                eff_start, eff_end = f["start"], f["end"]
            else:
                eff_start = pad_start(f["start"], f["end"], max_len=max_len, segments=segments)
                # lead-in must not reach into the previous clip's content
                if prev_end is not None and eff_start < prev_end:
                    if f["end"] - prev_end >= min_len:
                        eff_start = prev_end
                    else:
                        prev_end = f["end"]
                        done += 1
                        continue  # fragment sits inside the previous clip - skip
                eff_end = pad_end(f["end"], segments, max_end=eff_start + max_len)
            prev_end = eff_end
            print(f"      clip {idx}: {eff_start:.1f}s - {eff_end:.1f}s of the video", flush=True)
            srt = build_srt(segments, eff_start, eff_end, out_dir / f"{name}.srt") if segments else None
            if segments and srt is None:
                print(f"      clip {idx}: no cues in time range {eff_start:.0f}-{eff_end:.0f} - subs skipped", flush=True)
            try:
                cut_vertical(src, clip_path, eff_start, eff_end, srt)
            except Exception as e:
                failed += 1
                self.on_progress(f"Клип {idx}/{total} не удался: {str(e)[:120]}")
                continue
            meta = library.ffprobe_meta(clip_path)
            ok, reasons = qc.check_clip(clip_path, meta, min_len=min_len,
                                        max_len=max(max_len, eff_end - eff_start + 1))
            cid = store.add_clip(
                path=str(clip_path), source_id=source_id, fragment_id=f["id"],
                duration=(meta or {}).get("duration"),
                width=(meta or {}).get("width"), height=(meta or {}).get("height"),
                category=row["category"] or "",
                caption=f.get("caption", ""), hashtags=f.get("hashtags", ""),
            )
            if cid:
                store.set_clip_status(cid, "pending_review" if ok else "needs_fix")
            _write_caption_file(clip_path, f)
            done += 1
            warn = "" if ok else " (QC: " + "; ".join(reasons)[:80] + ")"
            self.on_progress(f"Клип {idx}/{total} готов{warn}.")
            if f["status"] == "found":
                con = store.connect()
                try:
                    con.execute("UPDATE fragments SET status='used' WHERE id=?", (f["id"],))
                    con.commit()
                finally:
                    con.close()

        store.set_status(source_id, "processed", "" if not failed else f"{failed} clips failed")
        self.on_progress(f"Готово: клипов {done}/{total}" + (f", не удалось {failed}." if failed else "."))
