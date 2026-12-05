"""SQLite storage for Source Manager: sources, fragments, clips, themes."""
import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS themes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  target_weekly INTEGER NOT NULL DEFAULT 5
);
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT NOT NULL DEFAULT '',
  url TEXT,
  title TEXT DEFAULT '',
  duration REAL,
  width INTEGER,
  height INTEGER,
  fps REAL,
  audio_streams INTEGER,
  category TEXT,
  rights_confirmed INTEGER NOT NULL DEFAULT 0,
  license_note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'added',
  error TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(path, url)
);
CREATE TABLE IF NOT EXISTS fragments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  start REAL, end REAL, duration REAL,
  description TEXT DEFAULT '',
  topic TEXT DEFAULT '',
  has_quote INTEGER NOT NULL DEFAULT 0,
  emotion TEXT DEFAULT '',
  hook TEXT DEFAULT '',
  appeal TEXT DEFAULT '',
  caption TEXT DEFAULT '',
  hashtags TEXT DEFAULT '',
  score INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'found'
);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  name TEXT NOT NULL,
  category TEXT DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,
  notes TEXT DEFAULT '',
  UNIQUE(platform, name)
);
CREATE TABLE IF NOT EXISTS publications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  clip_id INTEGER NOT NULL REFERENCES clips(id),
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  scheduled_at TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  error TEXT DEFAULT '',
  remote_id TEXT DEFAULT '',
  published_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(clip_id, account_id)
);
CREATE TABLE IF NOT EXISTS clips(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER REFERENCES sources(id),
  fragment_id INTEGER REFERENCES fragments(id),
  path TEXT NOT NULL,
  duration REAL, width INTEGER, height INTEGER,
  category TEXT DEFAULT '',
  caption TEXT DEFAULT '',
  hashtags TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'created',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(path)
);
"""

DEFAULT_THEMES = ["Gaming Clips", "Podcast Moments", "Creator Moments"]

SOURCE_STATUSES = ["added", "pending", "analyzing", "downloaded", "analyzed", "processed", "error", "archived"]
CLIP_STATUSES = ["created", "pending_review", "approved", "needs_fix", "rejected"]
PUB_STATUSES = ["pending", "scheduled", "uploading", "published", "error", "manual"]
PUB_STATUS_RU = {
    "pending": "Ожидает",
    "scheduled": "Запланировано",
    "uploading": "Загружается",
    "published": "Опубликовано",
    "error": "Ошибка",
    "manual": "Ручная публикация",
}


def db_path() -> Path:
    return Path(os.environ.get("SM_DB", "source_manager.db")).resolve()


def _migrate(con: sqlite3.Connection) -> None:
    """Add columns that appeared after the DB was created (old databases)."""
    for table in ("fragments", "clips"):
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for col in ("caption", "hashtags"):
            if col not in cols:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT DEFAULT ''")
    # one-time repair: sources stuck in status 'error' only because the LLM
    # (interesting moments) failed - their transcript is cached and simple
    # cutting works fine, so unblock them
    con.execute(
        "UPDATE sources SET status='analyzed', error='' "
        "WHERE status='error' AND error LIKE '%no candidates%'"
    )


def connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    _migrate(con)
    for name in DEFAULT_THEMES:
        con.execute("INSERT OR IGNORE INTO themes(name) VALUES(?)", (name,))
    con.commit()
    return con


# ---------- sources ----------

def add_source(path: str = "", url: str = "", title: str = "") -> int | None:
    con = connect()
    try:
        cur = con.execute(
            "INSERT OR IGNORE INTO sources(path, url, title) VALUES(?,?,?)",
            (path, url, title),
        )
        con.commit()
        if cur.lastrowid:
            return cur.lastrowid
        row = con.execute(
            "SELECT id FROM sources WHERE path=? AND COALESCE(url,'')=?",
            (path, url),
        ).fetchone()
        return row["id"] if row else None
    finally:
        con.close()


def list_sources() -> list[dict]:
    con = connect()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM sources ORDER BY id DESC")]
    finally:
        con.close()


def get_source(source_id: int) -> dict | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def set_meta(source_id: int, **meta) -> None:
    allowed = ("duration", "width", "height", "fps", "audio_streams", "title")
    fields = {k: v for k, v in meta.items() if k in allowed}
    if not fields:
        return
    con = connect()
    try:
        sets = ", ".join(f"{k}=?" for k in fields)
        con.execute(
            f"UPDATE sources SET {sets} WHERE id=?",
            (*fields.values(), source_id),
        )
        con.commit()
    finally:
        con.close()


def set_path(source_id: int, path: str) -> None:
    con = connect()
    try:
        con.execute("UPDATE sources SET path=? WHERE id=?", (path, source_id))
        con.commit()
    finally:
        con.close()


def set_status(source_id: int, status: str, error: str = "") -> None:
    if status not in SOURCE_STATUSES:
        raise ValueError(f"unknown source status: {status}")
    con = connect()
    try:
        con.execute(
            "UPDATE sources SET status=?, error=? WHERE id=?",
            (status, error, source_id),
        )
        con.commit()
    finally:
        con.close()


def set_category(source_id: int, category: str) -> None:
    con = connect()
    try:
        con.execute("UPDATE sources SET category=? WHERE id=?", (category, source_id))
        con.commit()
    finally:
        con.close()


def set_rights(source_id: int, confirmed: bool, note: str = "") -> None:
    con = connect()
    try:
        con.execute(
            "UPDATE sources SET rights_confirmed=?, license_note=? WHERE id=?",
            (1 if confirmed else 0, note, source_id),
        )
        con.commit()
    finally:
        con.close()


def delete_source(source_id: int) -> None:
    con = connect()
    try:
        con.execute("DELETE FROM fragments WHERE source_id=?", (source_id,))
        con.execute("DELETE FROM clips WHERE source_id=?", (source_id,))
        con.execute("DELETE FROM sources WHERE id=?", (source_id,))
        con.commit()
    finally:
        con.close()


# ---------- fragments ----------

def add_fragment(source_id: int, **f) -> int:
    con = connect()
    try:
        cur = con.execute(
            "INSERT INTO fragments(source_id, start, end, duration, description, topic,"
            " has_quote, emotion, hook, appeal, caption, hashtags, score) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                source_id, f.get("start"), f.get("end"), f.get("duration"),
                f.get("description", ""), f.get("topic", ""),
                int(f.get("has_quote", 0)), f.get("emotion", ""),
                f.get("hook", ""), f.get("appeal", ""),
                f.get("caption", ""), f.get("hashtags", ""),
                int(f.get("score", 0)),
            ),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def fragment_overlaps(source_id: int, start: float, end: float, thresh: float = 0.5) -> bool:
    """True if an existing fragment overlaps this one by more than thresh of the shorter."""
    con = connect()
    try:
        rows = con.execute(
            "SELECT start, end FROM fragments WHERE source_id=?", (source_id,)
        ).fetchall()
    finally:
        con.close()
    for r in rows:
        s, e = r["start"] or 0.0, r["end"] or 0.0
        overlap = min(e, end) - max(s, start)
        if overlap <= 0:
            continue
        shorter = min(e - s, end - start)
        if shorter > 0 and overlap / shorter > thresh:
            return True
    return False


def list_fragments(source_id: int | None = None) -> list[dict]:
    con = connect()
    try:
        if source_id is None:
            rows = con.execute("SELECT * FROM fragments ORDER BY id DESC")
        else:
            rows = con.execute("SELECT * FROM fragments WHERE source_id=? ORDER BY score DESC", (source_id,))
        return [dict(r) for r in rows]
    finally:
        con.close()


# ---------- clips ----------

def add_clip(path: str, source_id: int | None = None, fragment_id: int | None = None,
             duration: float | None = None, width: int | None = None,
             height: int | None = None, category: str = "",
             caption: str = "", hashtags: str = "") -> int | None:
    con = connect()
    try:
        cur = con.execute(
            "INSERT OR IGNORE INTO clips(path, source_id, fragment_id, duration, width, height, category, caption, hashtags)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (path, source_id, fragment_id, duration, width, height, category, caption, hashtags),
        )
        con.commit()
        return cur.lastrowid if cur.lastrowid else None
    finally:
        con.close()


def list_clips(status: str | None = None) -> list[dict]:
    con = connect()
    try:
        if status:
            rows = con.execute("SELECT * FROM clips WHERE status=? ORDER BY id DESC", (status,))
        else:
            rows = con.execute("SELECT * FROM clips ORDER BY id DESC")
        return [dict(r) for r in rows]
    finally:
        con.close()


def delete_clip(clip_id: int) -> None:
    con = connect()
    try:
        con.execute("DELETE FROM clips WHERE id=?", (clip_id,))
        con.commit()
    finally:
        con.close()


def set_clip_status(clip_id: int, status: str) -> None:
    if status not in CLIP_STATUSES:
        raise ValueError(f"unknown clip status: {status}")
    con = connect()
    try:
        con.execute("UPDATE clips SET status=? WHERE id=?", (status, clip_id))
        if status == "approved":
            # a clip without its own theme inherits the source's theme on approval,
            # so the queue puts it on the right accounts instead of every account
            con.execute(
                "UPDATE clips SET category=(SELECT category FROM sources WHERE sources.id=clips.source_id) "
                "WHERE id=? AND (category IS NULL OR category='')",
                (clip_id,),
            )
        con.commit()
    finally:
        con.close()


def set_clip_category(clip_id: int, category: str) -> None:
    con = connect()
    try:
        con.execute("UPDATE clips SET category=? WHERE id=?", (category, clip_id))
        con.commit()
    finally:
        con.close()


def set_clip_caption(clip_id: int, caption: str, hashtags: str) -> None:
    con = connect()
    try:
        con.execute("UPDATE clips SET caption=?, hashtags=? WHERE id=?",
                    (caption, hashtags, clip_id))
        con.commit()
    finally:
        con.close()


def get_clip(clip_id: int) -> dict | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def get_fragment(fragment_id: int) -> dict | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM fragments WHERE id=?", (fragment_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


# ---------- accounts ----------

def list_accounts(platform: str | None = None) -> list[dict]:
    con = connect()
    try:
        if platform:
            rows = con.execute("SELECT * FROM accounts WHERE platform=? ORDER BY id", (platform,))
        else:
            rows = con.execute("SELECT * FROM accounts ORDER BY id")
        return [dict(r) for r in rows]
    finally:
        con.close()


def add_account(platform: str, name: str, category: str = "") -> int | None:
    con = connect()
    try:
        cur = con.execute(
            "INSERT OR IGNORE INTO accounts(platform, name, category) VALUES(?,?,?)",
            (platform, name, category),
        )
        con.commit()
        return cur.lastrowid if cur.lastrowid else None
    finally:
        con.close()


def delete_account(account_id: int) -> None:
    con = connect()
    try:
        con.execute("DELETE FROM publications WHERE account_id=?", (account_id,))
        con.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        con.commit()
    finally:
        con.close()


def set_account_category(account_id: int, category: str) -> None:
    con = connect()
    try:
        con.execute("UPDATE accounts SET category=? WHERE id=?", (category, account_id))
        con.commit()
    finally:
        con.close()


# ---------- publications ----------

def enqueue_publication(clip_id: int, account_id: int, scheduled_at: str | None = None) -> int | None:
    """Queue a clip for an account. Returns None if already queued (no double upload)."""
    con = connect()
    try:
        cur = con.execute(
            "INSERT OR IGNORE INTO publications(clip_id, account_id, scheduled_at, status)"
            " VALUES(?,?,?,'pending')",
            (clip_id, account_id, scheduled_at),
        )
        con.commit()
        return cur.lastrowid if cur.lastrowid else None
    finally:
        con.close()


def list_publications(status: str | None = None) -> list[dict]:
    con = connect()
    try:
        q = (
            "SELECT p.*, c.path AS clip_path, c.caption, c.hashtags, c.category AS clip_category,"
            " c.fragment_id, a.platform, a.name AS account_name, a.category AS account_category"
            " FROM publications p JOIN clips c ON c.id=p.clip_id"
            " JOIN accounts a ON a.id=p.account_id"
        )
        args: tuple = ()
        if status:
            q += " WHERE p.status=?"
            args = (status,)
        q += " ORDER BY p.scheduled_at IS NULL, p.scheduled_at, p.id"
        return [dict(r) for r in con.execute(q, args)]
    finally:
        con.close()


def set_pub_status(pub_id: int, status: str, error: str = "", remote_id: str = "") -> None:
    if status not in PUB_STATUSES:
        raise ValueError(f"unknown publication status: {status}")
    con = connect()
    try:
        if status == "published":
            con.execute(
                "UPDATE publications SET status=?, error='', remote_id=?, published_at=CURRENT_TIMESTAMP"
                ", attempts=attempts+1 WHERE id=?",
                (status, remote_id, pub_id),
            )
        else:
            con.execute(
                "UPDATE publications SET status=?, error=?, attempts=attempts+1 WHERE id=?",
                (status, error, pub_id),
            )
        con.commit()
    finally:
        con.close()


def retry_publication(pub_id: int, scheduled_at: str | None = None) -> None:
    con = connect()
    try:
        if scheduled_at is not None:
            con.execute(
                "UPDATE publications SET status='pending', error='', scheduled_at=? WHERE id=?",
                (scheduled_at, pub_id),
            )
        else:
            con.execute(
                "UPDATE publications SET status='pending', error='' WHERE id=?", (pub_id,)
            )
        con.commit()
    finally:
        con.close()


def delete_publication(pub_id: int) -> None:
    con = connect()
    try:
        con.execute("DELETE FROM publications WHERE id=?", (pub_id,))
        con.commit()
    finally:
        con.close()


def get_publication(pub_id: int) -> dict | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM publications WHERE id=?", (pub_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


# ---------- themes / stats ----------

def list_themes() -> list[dict]:
    con = connect()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM themes ORDER BY id")]
    finally:
        con.close()


def set_target_weekly(theme_name: str, target: int) -> None:
    con = connect()
    try:
        con.execute("UPDATE themes SET target_weekly=? WHERE name=?", (target, theme_name))
        con.commit()
    finally:
        con.close()


def stats() -> dict:
    con = connect()
    try:
        q = lambda sql, *a: con.execute(sql, a).fetchone()[0]  # noqa: E731
        out = {
            "sources_total": q("SELECT COUNT(*) FROM sources"),
            "sources_analyzed": q("SELECT COUNT(*) FROM sources WHERE status IN ('analyzed','processed')"),
            "sources_error": q("SELECT COUNT(*) FROM sources WHERE status='error'"),
            "fragments_total": q("SELECT COUNT(*) FROM fragments"),
            "clips_total": q("SELECT COUNT(*) FROM clips"),
            "clips_approved": q("SELECT COUNT(*) FROM clips WHERE status='approved'"),
            "clips_rejected": q("SELECT COUNT(*) FROM clips WHERE status='rejected'"),
        }
        out["avg_fragments_per_source"] = (
            round(out["fragments_total"] / out["sources_analyzed"], 1)
            if out["sources_analyzed"] else 0.0
        )
        by_theme = {}
        for t in con.execute("SELECT name, target_weekly FROM themes ORDER BY id"):
            name, target = t["name"], t["target_weekly"]
            ready = con.execute(
                "SELECT COUNT(*) FROM clips WHERE category=? AND status='approved'",
                (name,),
            ).fetchone()[0]
            by_theme[name] = {"target_weekly": target, "approved_ready": ready}
        out["by_theme"] = by_theme
        return out
    finally:
        con.close()
