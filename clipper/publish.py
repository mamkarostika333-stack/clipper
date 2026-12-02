"""Publication queue: approved clips -> accounts.

YouTube: official YouTube Data API v3 (see yt_upload.py).
TikTok: official Content Posting API (see tt_upload.py) when the account is
linked (TikTok login, token in %LOCALAPPDATA%/clipper/tokens); before the
developer-app audit TikTok only allows SELF_ONLY (private) posts or drafts.
Accounts without a TikTok token run in manual-queue mode: the app copies
title/description/hashtags to the clipboard and opens tiktok.com/upload.
Nothing is faked - statuses and scheduling are real.
"""
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import store


def _pub_now() -> datetime:
    """Current time in the publish timezone (PUB_TZ hours east of UTC, default 3 = MSK).

    All schedule times entered by the user mean this timezone, independent of
    the PC timezone (VPN, travel, etc.).
    """
    off = float(os.environ.get("PUB_TZ", "3"))
    return datetime.utcnow() + timedelta(hours=off)


def enqueue_approved(category: str | None = None, accounts: list[dict] | None = None,
                     start_hour: int = 18, per_day: int = 2,
                     days: int = 7) -> list[str]:
    """Queue all approved clips for the given accounts with an even schedule.

    Returns notes (skipped reasons). Clips already queued for an account are skipped.
    """
    notes = []
    accs = accounts or store.list_accounts()
    if not accs:
        return ["Нет аккаунтов - сначала добавьте их на вкладке «Публикации»."]
    base = _pub_now().replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if base < _pub_now():
        base += timedelta(days=1)
    day_slots = max(1, per_day)
    times: list[datetime] = []
    seen: set[str] = set()
    for d in range(days + 1):
        for s in range(day_slots):
            when = base + timedelta(days=d, hours=s * (12 // day_slots))
            key = when.strftime("%Y-%m-%d %H:%M")
            if key not in seen:
                seen.add(key)
                times.append(when)
    times.sort()
    slots = [(acc, t) for acc in accs for t in times]

    clips = [c for c in store.list_clips(status="approved") if Path(c["path"]).exists()]
    if category:
        clips = [c for c in clips if (c.get("category") or "") == category]
    if not clips:
        return ["Нет одобренных клипов с существующими файлами."]

    already = {(p["clip_id"], p["account_id"]) for p in store.list_publications()}
    used_slots = {p["scheduled_at"] for p in store.list_publications() if p["scheduled_at"]}
    free_slots = [s for _, s in slots if s.strftime("%Y-%m-%d %H:%M") not in used_slots]
    extra = len(used_slots) // max(1, per_day)

    n = 0
    for clip in clips:
        cat = clip.get("category") or clip.get("clip_category") or ""
        fit = [a for a in accs if (a.get("category") or "") == cat] or accs
        for acc in fit:
            if (clip["id"], acc["id"]) in already:
                notes.append(f"клип {clip['id']} уже в очереди для {acc['name']} - пропущен (нет дублей)")
                continue
            if free_slots:
                slot = free_slots.pop(0)
            else:
                slot = base + timedelta(days=days + extra)
                extra += 1
            when = slot.strftime("%Y-%m-%d %H:%M")
            store.enqueue_publication(clip["id"], acc["id"], when)
            already.add((clip["id"], acc["id"]))
            n += 1
    notes.insert(0, f"Добавлено в очередь публикаций: {n}.")
    return notes


def clip_title(clip: dict) -> str:
    """A short title from the AI caption (first sentence, <=90 chars, no hashtags)."""
    caption = (clip.get("caption") or "").strip()
    if not caption:
        frag = None
        if clip.get("fragment_id"):
            frag = store.get_fragment(clip["fragment_id"])
        caption = (frag or {}).get("description", "") or Path(clip.get("clip_path") or clip.get("path", "")).stem
    cap = re.sub(r"#\S+", "", caption)  # never put hashtags in the title
    m = re.match(r"(.+?[.!?])(\s|$)", cap.strip())  # end at . ! or ?
    first = (m.group(1) if m else cap).strip()
    return first.rstrip(". \t").strip()[:90] or "Shorts"  # keep ? and !


def clip_description(clip: dict) -> str:
    parts = [(clip.get("caption") or "").strip()]
    tags = (clip.get("hashtags") or "").strip()
    if tags:
        parts.append(tags)
    return "\n".join(x for x in parts if x)


def clip_tags(clip: dict) -> list[str]:
    raw = (clip.get("hashtags") or "").replace(",", " ").split()
    out: list[str] = []
    for t in raw:
        t = t.lstrip("#").strip()
        if t and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out[:15]


def upload_one(pub_id: int, progress_cb=None) -> None:
    """Upload one publication (YouTube). Sets status/error in DB."""
    pub = store.get_publication(pub_id)
    if not pub:
        raise RuntimeError(f"publication {pub_id} not found")
    if pub["status"] == "published":
        return
    clip = store.get_clip(pub["clip_id"])
    acc = next((a for a in store.list_accounts() if a["id"] == pub["account_id"]), None)
    if not clip or not acc:
        store.set_pub_status(pub_id, "error", error="clip or account deleted")
        raise RuntimeError("clip or account deleted")
    file_path = clip["path"]
    if not Path(file_path).exists():
        store.set_pub_status(pub_id, "error", error="clip file missing")
        raise RuntimeError(f"clip file missing: {file_path}")

    if acc["platform"].lower() == "youtube":
        from . import yt_upload
        store.set_pub_status(pub_id, "uploading")
        sched = pub.get("scheduled_at") or ""
        past = False
        if sched:
            try:
                past = datetime.strptime(sched, "%Y-%m-%d %H:%M") <= _pub_now()
            except ValueError:
                past = False
        try:
            vid = yt_upload.upload_video(
                acc["name"], file_path,
                title=clip_title(clip),
                description=(clip_description(clip) + "\n#Shorts").strip(),
                tags=clip_tags(clip),
                publish_at=None if past else (sched or None),
                privacy="public" if past else "private",
                progress_cb=progress_cb,
            )
            store.set_pub_status(pub_id, "published", remote_id=vid)
        except Exception as e:
            store.set_pub_status(pub_id, "error", error=str(e)[:400])
            raise
    else:
        # TikTok: with the official app link - real upload (SELF_ONLY/draft,
        # see tt_upload.py); without a token - manual queue as before.
        from . import tt_upload
        if tt_upload.authorized(acc["name"]):
            store.set_pub_status(pub_id, "uploading")
            try:
                pid = tt_upload.upload_video(
                    acc["name"], file_path,
                    title=clip_title(clip),
                    tags=clip_tags(clip),
                    progress_cb=progress_cb,
                )
                store.set_pub_status(pub_id, "published", remote_id=pid)
            except Exception as e:
                store.set_pub_status(pub_id, "error", error=str(e)[:400])
                raise
        else:
            store.set_pub_status(pub_id, "manual", error="")
            _prepare_manual(clip)
            return


def _prepare_manual(clip: dict) -> None:
    text = clip_description(clip) or clip_title(clip)
    try:
        subprocess.run(["clip.exe"], input=text.encode("utf-16-le"), check=True)
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            os.startfile("https://www.tiktok.com/upload")  # noqa: S606
        else:
            webbrowser_open("https://www.tiktok.com/upload")
    except Exception:
        pass


def webbrowser_open(url: str) -> None:
    import webbrowser
    webbrowser.open(url)


def publish_due(progress_cb=None) -> list[str]:
    """Upload everything whose time has come (YouTube only; TikTok -> manual)."""
    log = []
    now = _pub_now()
    for pub in store.list_publications():
        if pub["status"] not in ("pending", "scheduled", "manual"):
            continue
        sched = pub.get("scheduled_at")
        if sched:
            try:
                dt = datetime.strptime(sched, "%Y-%m-%d %H:%M")
            except ValueError:
                dt = None
            if dt and dt > now:
                # upload ahead of time: YouTube stores it privately and publishes
                # itself at publishAt - no need to keep the program open.
                if pub.get("platform", "").lower() == "youtube" and dt <= now + timedelta(hours=24):
                    pass
                else:
                    continue
        try:
            upload_one(pub["id"], progress_cb=progress_cb)
            log.append(f"#{pub['id']} {pub['account_name']}: OK")
        except Exception as e:
            log.append(f"#{pub['id']} {pub['account_name']}: ОШИБКА {str(e)[:120]}")
        time.sleep(2)
    return log
