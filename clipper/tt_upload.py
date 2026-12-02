"""TikTok upload via the official TikTok Content Posting API (v2).

Pure urllib (no extra pip dependencies), same style as yt_upload.py:
- OAuth 2.0 with a local loopback redirect: browser opens the TikTok login,
  TikTok redirects to http://localhost:8613/callback/ (registered in the
  developer portal), we catch the code and exchange it for tokens.
- Tokens stored in %LOCALAPPDATA%/clipper/tokens/tt_<account>.json and
  refreshed automatically (access token lives ~24 h).
- Upload: FILE_UPLOAD (chunked PUT, 8 MB chunks). Before the developer-app
  audit TikTok only allows SELF_ONLY (private) direct posts or drafts -
  this is a TikTok policy, not a limitation of this code.

Setup (once, in the TikTok developer portal):
  1. https://developers.tiktok.com -> app -> Products: Login Kit +
     Content Posting API (redirect URI http://localhost:8613/callback/).
  2. Copy Client key and Client secret into .env:
       TIKTOK_CLIENT_KEY=...
       TIKTOK_CLIENT_SECRET=...

Notes:
- TikTok API cannot schedule a future publish time; the queue uploads each
  clip when its scheduled time arrives (publish_due), while YouTube stores
  videos ahead of time with publishAt.
- privacy: env TIKTOK_PRIVACY (default SELF_ONLY). PUBLIC_TO_EVERYONE becomes
  possible only after TikTok approves the app audit.
- draft mode: env TIKTOK_DRAFT=1 uploads the video into the TikTok app drafts
  (the user publishes it from the phone).
- caption length: unaudited clients are limited to 90 characters
  (TIKTOK_TITLE_LIMIT env to override after the audit).
"""
import http.server
import json
import math
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

AUTH_URI = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URI = "https://open.tiktokapis.com/v2/oauth/token/"
INIT_URI = "https://open.tiktokapis.com/v2/post/publish/video/init/"
STATUS_URI = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
USER_URI = "https://open.tiktokapis.com/v2/user/info/"
SCOPE = "user.info.basic,video.publish,video.upload"
REDIRECT = "http://localhost:8613/callback/"  # must match the portal exactly
CHUNK = 8 * 1024 * 1024  # 8 MB per chunk


def tokens_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    d = Path(base) / "clipper" / "tokens"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _token_path(account_name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in account_name)
    return tokens_dir() / f"tt_{safe}.json"


def token_file(account_name: str) -> Path:
    """Path of the saved OAuth token (public helper for GUI)."""
    return _token_path(account_name)


def _client() -> tuple[str, str]:
    key = (os.environ.get("TIKTOK_CLIENT_KEY") or "").strip()
    secret = (os.environ.get("TIKTOK_CLIENT_SECRET") or "").strip()
    if not key or not secret:
        raise RuntimeError(
            "нет ключей TikTok - добавь в .env:\n"
            "TIKTOK_CLIENT_KEY=...\nTIKTOK_CLIENT_SECRET=...\n"
            "(developers.tiktok.com -> приложение clipper234 -> Client key/secret)"
        )
    return key, secret


def _post_form(url: str, fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def authorized(account_name: str) -> bool:
    tp = _token_path(account_name)
    if not tp.exists():
        return False
    try:
        tok = json.loads(tp.read_text(encoding="utf-8"))
        return bool(tok.get("refresh_token"))
    except Exception:
        return False


def forget(account_name: str) -> None:
    """Delete the stored OAuth token (used when re-linking or removing an account)."""
    tp = _token_path(account_name)
    if tp.exists():
        tp.unlink()


def _save_token(account_name: str, tok: dict) -> None:
    if tok.get("refresh_token"):
        old = {}
        tp = _token_path(account_name)
        if tp.exists():
            try:
                old = json.loads(tp.read_text(encoding="utf-8"))
            except Exception:
                pass
        tok.setdefault("refresh_token", old.get("refresh_token"))
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 86400)) - 600
    _token_path(account_name).write_text(json.dumps(tok), encoding="utf-8")


def _refresh(account_name: str, key: str, secret: str, refresh_token: str) -> dict:
    tok = _post_form(TOKEN_URI, {
        "client_key": key,
        "client_secret": secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })
    if not tok.get("access_token"):
        raise RuntimeError(f"TikTok token refresh failed: {json.dumps(tok)[:300]}")
    tok["refresh_token"] = refresh_token
    _save_token(account_name, tok)
    return tok


def _access(account_name: str) -> tuple[str, str]:
    """Valid (access_token, open_id); refreshes transparently."""
    key, secret = _client()
    tp = _token_path(account_name)
    if not tp.exists():
        raise RuntimeError(f"нет токена TikTok для '{account_name}' - нажми «Подключить TikTok»")
    tok = json.loads(tp.read_text(encoding="utf-8"))
    if tok.get("access_token") and time.time() < tok.get("expires_at", 0):
        return tok["access_token"], tok.get("open_id", "")
    if not tok.get("refresh_token"):
        raise RuntimeError("нет refresh token - подключи аккаунт заново")
    tok = _refresh(account_name, key, secret, tok["refresh_token"])
    return tok["access_token"], tok.get("open_id", "")


def _api(method: str, url: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode() if method == "POST" else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"TikTok API error {e.code}: {detail}") from e


def user_info(account_name: str) -> dict:
    """Ask TikTok which user the stored token belongs to: {"open_id", "display_name"}."""
    access, _ = _access(account_name)
    url = USER_URI + "?" + urllib.parse.urlencode({
        "fields": "open_id,display_name",
    })
    data = _api("GET", url, access)
    err = data.get("error") or {}
    if err.get("code") not in (None, "", "ok"):
        raise RuntimeError(f"TikTok error {err.get('code')}: {err.get('message')}"[:300])
    u = (data.get("data") or {}).get("user") or {}
    return {"open_id": u.get("open_id", ""), "display_name": u.get("display_name", "?")}


class _LoopbackHandler(http.server.BaseHTTPRequestHandler):
    code: str | None = None
    state: str | None = None

    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _LoopbackHandler.code = (q.get("code") or [None])[0]
        _LoopbackHandler.state = (q.get("state") or [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        ok = "OK" if _LoopbackHandler.code else "FAILED - no code in redirect"
        self.wfile.write(f"<h2>{ok}</h2><p>Можно закрыть эту вкладку и вернуться в программу.</p>".encode())

    def log_message(self, *args):  # silence
        pass


def authorize(account_name: str, port: int = 8613) -> bool:
    """Run the TikTok OAuth flow; opens the browser, returns True on success.

    Uses the redirect URI registered in the developer portal
    (http://localhost:8613/callback/). The loopback server accepts the
    redirect on any path, so both /callback/ and / work.
    """
    key, secret = _client()
    state = secrets.token_urlsafe(16)
    # redirect must match the portal string exactly (with trailing slash)
    redirect = os.environ.get("TIKTOK_REDIRECT", REDIRECT)
    if f":{port}/" not in redirect:
        redirect = f"http://localhost:{port}/callback/"
    params = {
        "client_key": key,
        "scope": SCOPE,
        "response_type": "code",
        "redirect_uri": redirect,
        "state": state,
    }
    auth_url = AUTH_URI + "?" + urllib.parse.urlencode(params)

    _LoopbackHandler.code = None
    _LoopbackHandler.state = None
    server = http.server.HTTPServer(("localhost", port), _LoopbackHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        print(f"      opening browser for TikTok login ({account_name})...", flush=True)
        webbrowser.open(auth_url)
        print(f"      if nothing opened, paste this URL into the browser:\n      {auth_url}", flush=True)
        deadline = time.time() + 600
        while time.time() < deadline and _LoopbackHandler.code is None:
            time.sleep(0.3)
        code = _LoopbackHandler.code
        got_state = _LoopbackHandler.state
    finally:
        server.shutdown()
        server.server_close()
    if not code:
        raise RuntimeError("вход TikTok отменён - код не получен за 10 минут")
    if got_state and state and got_state != state:
        raise RuntimeError("OAuth state mismatch - начни подключение заново")

    tok = _post_form(TOKEN_URI, {
        "client_key": key,
        "client_secret": secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect,
    })
    if not tok.get("access_token"):
        raise RuntimeError(f"TikTok не выдал токен: {json.dumps(tok)[:300]}")
    _save_token(account_name, tok)
    return True


def caption_text(title: str, tags: list[str] | None = None) -> str:
    """Build the TikTok caption within the title limit.

    Unaudited clients allow only 90 characters (TIKTOK_TITLE_LIMIT env
    overrides after the audit). Hashtags are appended while they fit.
    """
    limit = int(os.environ.get("TIKTOK_TITLE_LIMIT", "90"))
    text = (title or "").strip()
    tag_str = " ".join("#" + t for t in (tags or []) if t)
    if tag_str:
        if len(text) + len(tag_str) + 1 <= limit:
            text = text + " " + tag_str
        else:
            text = text[:limit]
    return text[:limit]


def upload_video(
    account_name: str,
    file_path: str | Path,
    title: str,
    tags: list[str] | None = None,
    privacy: str | None = None,
    draft: bool | None = None,
    progress_cb=None,
) -> str:
    """Upload an mp4 via the Content Posting API. Returns the publish_id.

    privacy: default env TIKTOK_PRIVACY (SELF_ONLY before the audit).
    draft:   default env TIKTOK_DRAFT=1 -> video goes to TikTok app drafts.
    TikTok has no server-side schedule - the queue calls this at publish time.
    """
    f = Path(file_path)
    if not f.exists():
        raise RuntimeError(f"file not found: {f}")
    key, secret = _client()
    access, _open_id = _access(account_name)

    if draft is None:
        draft = os.environ.get("TIKTOK_DRAFT", "0") == "1"
    if privacy is None:
        privacy = os.environ.get("TIKTOK_PRIVACY", "SELF_ONLY")

    total = f.stat().st_size
    chunks = max(1, math.ceil(total / CHUNK))
    post_info: dict = {"title": caption_text(title, tags)}
    if draft:
        post_info["draft"] = True
    else:
        post_info["privacy_level"] = privacy
        # unaudited clients must disable interactions on SELF_ONLY posts
        post_info["disable_duet"] = True
        post_info["disable_comment"] = True
        post_info["disable_stitch"] = True
    body = {
        "post_info": post_info,
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": total,
            "chunk_size": CHUNK,
            "total_chunk_count": chunks,
        },
    }
    data = _api("POST", INIT_URI, access, body)
    err = data.get("error") or {}
    if err.get("code") not in (None, "", "ok"):
        raise RuntimeError(f"TikTok init error {err.get('code')}: {err.get('message')}"[:400])
    pub_id = (data.get("data") or {}).get("publish_id")
    upload_url = (data.get("data") or {}).get("upload_url")
    if not pub_id or not upload_url:
        raise RuntimeError(f"TikTok init: no upload_url in response: {json.dumps(data)[:300]}")

    with open(f, "rb") as fh:
        for i in range(chunks):
            chunk = fh.read(CHUNK)
            start = i * CHUNK
            end = start + len(chunk) - 1
            creq = urllib.request.Request(upload_url, data=chunk, method="PUT", headers={
                "Content-Range": f"bytes {start}-{end}/{total}",
                "Content-Type": "video/mp4",
                "Content-Length": str(len(chunk)),
            })
            try:
                with urllib.request.urlopen(creq, timeout=600) as resp:
                    resp.read()
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"TikTok upload error {e.code}: {detail}") from e
            if progress_cb:
                progress_cb(round((i + 1) * 100 / chunks))

    # check the publish status for a bit (PUBLISH_COMPLETE / SEND_TO_TIKTOK_SUCCESS)
    deadline = time.time() + 60
    last = ""
    while time.time() < deadline:
        try:
            st = _api("POST", STATUS_URI, access, {"publish_id": pub_id})
            d = st.get("data") or {}
            last = d.get("status", "")
            if last in ("PUBLISH_COMPLETE", "SEND_TO_TIKTOK_SUCCESS"):
                break
            if last in ("PUBLISH_FAILED", "FAILED"):
                raise RuntimeError(
                    f"TikTok отклонил видео: {d.get('fail_reason') or d.get('errmsg') or last}"
                )
        except RuntimeError:
            raise
        except Exception:
            pass  # network hiccup - retry until the deadline
        time.sleep(5)
    # PENDING after 60 s is not fatal: the video is uploaded, TikTok processes it
    return pub_id
