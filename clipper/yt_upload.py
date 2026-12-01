"""YouTube Shorts upload via the official YouTube Data API v3.

Pure urllib (no extra pip dependencies):
- OAuth 2.0 installed-app flow with a local loopback redirect (browser opens,
  Google redirects to http://localhost:PORT, we catch the code).
- Access tokens refreshed automatically; stored in %LOCALAPPDATA%/clipper/tokens.
- Resumable upload (uploadType=resumable), supports publishAt scheduling.

Setup (once per Google account):
  1. https://console.cloud.google.com -> create a project.
  2. APIs & Services -> Library -> enable "YouTube Data API v3".
  3. APIs & Services -> OAuth consent screen -> External -> add yourself as test user.
  4. Credentials -> Create credentials -> OAuth client ID -> Desktop app ->
     download JSON, save as yt_client_secret_<account>.json next to the program
     (or put the path in YT_CLIENT_SECRET_<ACCOUNT> env / pick it in the GUI).
"""
import http.server
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

# upload + readonly: readonly lets us verify which channel the token belongs to
SCOPE = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
UPLOAD_URI = "https://www.googleapis.com/upload/youtube/v3/videos"
CHANNELS_URI = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
CHUNK = 8 * 1024 * 1024  # 8 MB per resumable chunk


def tokens_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    d = Path(base) / "clipper" / "tokens"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _client_secret_path(account_name: str) -> Path | None:
    """Find the OAuth client secret for an account."""
    candidates = [
        Path(os.environ.get(f"YT_CLIENT_SECRET_{account_name.upper().replace(' ', '_')}", "")),
        Path.cwd() / f"yt_client_secret_{account_name}.json",
        Path.cwd() / f"yt_client_secret.json",
        tokens_dir() / f"yt_client_secret_{account_name}.json",
        tokens_dir() / "yt_client_secret.json",
    ]
    for p in candidates:
        try:
            if p.name and p.exists():
                return p
        except OSError:
            continue
    return None


def token_file(account_name: str) -> Path:
    """Path of the saved OAuth token for an account (public helper for GUI)."""
    return _token_path(account_name)


def _token_path(account_name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in account_name)
    return tokens_dir() / f"yt_{safe}.json"


def _load_secret(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "installed" in data:
        return data["installed"]
    if "web" in data:  # works too, but redirect must be loopback
        return data["web"]
    raise ValueError(f"{path}: not an OAuth client secret JSON")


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
    """Delete the stored OAuth token (used when re-linking an account)."""
    tp = _token_path(account_name)
    if tp.exists():
        tp.unlink()


def channel_info(account_name: str) -> dict:
    """Ask YouTube which channel the stored token ACTUALLY belongs to.

    Returns {"id", "title"}. Catches the classic mistake: two YouTube
    channels on one Google account - picking an email in OAuth does not
    pick the CHANNEL; Google may silently issue the token for the other
    (default/brand) channel.
    """
    secret_path = _client_secret_path(account_name)
    if not secret_path:
        raise RuntimeError("no OAuth client secret for this account")
    access = _valid_access_token(account_name, _load_secret(secret_path))
    req = urllib.request.Request(CHANNELS_URI, headers={"Authorization": f"Bearer {access}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:200]
        if e.code == 403 and "scope" in detail.lower():
            raise RuntimeError(
                "token was issued without read access - press 'Подключить YouTube' "
                "for this account again to grant it"
            ) from e
        raise RuntimeError(f"YouTube API error {e.code}: {detail}") from e
    items = data.get("items") or []
    if not items:
        raise RuntimeError("token has no YouTube channel (this Google account has no channel)")
    it = items[0]
    return {"id": it["id"], "title": it.get("snippet", {}).get("title", "?")}


def _refresh(account_name: str, secret: dict, refresh_token: str) -> dict:
    tok = _post_form(TOKEN_URI, {
        "client_id": secret["client_id"],
        "client_secret": secret["client_secret"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    })
    tok["refresh_token"] = refresh_token
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 120
    _token_path(account_name).write_text(json.dumps(tok), encoding="utf-8")
    return tok


def _valid_access_token(account_name: str, secret: dict) -> str:
    tp = _token_path(account_name)
    tok = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else {}
    if tok.get("access_token") and time.time() < tok.get("expires_at", 0):
        return tok["access_token"]
    if not tok.get("refresh_token"):
        raise RuntimeError("no refresh token - authorize this account first")
    tok = _refresh(account_name, secret, tok["refresh_token"])
    return tok["access_token"]


class _LoopbackHandler(http.server.BaseHTTPRequestHandler):
    code: str | None = None

    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _LoopbackHandler.code = (q.get("code") or [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        ok = "OK" if _LoopbackHandler.code else "FAILED - no code in redirect"
        self.wfile.write(f"<h2>{ok}</h2><p>You can close this tab and return to the app.</p>".encode())

    def log_message(self, *args):  # silence
        pass


def authorize(account_name: str, client_secret: Path | None = None, port: int = 8613) -> bool:
    """Run the OAuth flow; opens the browser, returns True on success."""
    secret_path = client_secret or _client_secret_path(account_name)
    if not secret_path:
        raise RuntimeError(
            f"no OAuth client secret for '{account_name}'. Create one in Google Cloud Console "
            "(Desktop app) and save as yt_client_secret.json in the program folder"
        )
    secret = _load_secret(secret_path)
    redirect = f"http://localhost:{port}/"
    params = {
        "client_id": secret["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = AUTH_URI + "?" + urllib.parse.urlencode(params)

    _LoopbackHandler.code = None
    server = http.server.HTTPServer(("localhost", port), _LoopbackHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        print(f"      opening browser for Google login ({account_name})...", flush=True)
        webbrowser.open(auth_url)
        print(f"      if nothing opened, paste this URL into the browser:\n      {auth_url}", flush=True)
        deadline = time.time() + 600
        while time.time() < deadline and _LoopbackHandler.code is None:
            time.sleep(0.3)
        code = _LoopbackHandler.code
    finally:
        server.shutdown()
        server.server_close()
    if not code:
        raise RuntimeError("OAuth cancelled - no code received within 10 minutes")

    tok = _post_form(TOKEN_URI, {
        "client_id": secret["client_id"],
        "client_secret": secret["client_secret"],
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect,
    })
    if not tok.get("refresh_token"):
        raise RuntimeError("Google did not return a refresh_token (revoke the app in "
                           "https://myaccount.google.com/permissions and try again)")
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 120
    _token_path(account_name).write_text(json.dumps(tok), encoding="utf-8")
    return True


def _iso_utc(dt_text: str) -> str:
    """Convert 'YYYY-MM-DD HH:MM' (in the publish timezone) to RFC3339 UTC.

    The publish timezone is PUB_TZ hours east of UTC (default 3 = Moscow/MSK),
    so scheduled times mean MSK regardless of the PC timezone or VPN.
    """
    import calendar
    import datetime as dt
    if "T" in dt_text and dt_text.endswith("Z"):
        return dt_text
    dt_text = dt_text.strip().replace("T", " ")
    local = dt.datetime.strptime(dt_text[:16], "%Y-%m-%d %H:%M")
    off = float(os.environ.get("PUB_TZ", "3"))
    ts = calendar.timegm(local.timetuple()) - int(off * 3600)
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def upload_video(
    account_name: str,
    file_path: str | Path,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    publish_at: str | None = None,
    privacy: str = "private",
    progress_cb=None,
) -> str:
    """Upload a video. Returns the YouTube video id.

    publish_at: 'YYYY-MM-DD HH:MM' local time -> video goes public at that moment
    (privacy stays private until then). Raises RuntimeError on API errors.
    """
    f = Path(file_path)
    if not f.exists():
        raise RuntimeError(f"file not found: {f}")
    secret_path = _client_secret_path(account_name)
    if not secret_path:
        raise RuntimeError(f"no OAuth client secret for '{account_name}'")
    secret = _load_secret(secret_path)
    access = _valid_access_token(account_name, secret)

    meta = {
        "snippet": {
            "title": title[:100],
            "description": (description or "")[:5000],
            "tags": [t for t in (tags or []) if t][:30],
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }
    if publish_at:
        meta["status"]["privacyStatus"] = "private"
        meta["status"]["publishAt"] = _iso_utc(publish_at)

    body = json.dumps(meta).encode()
    url = UPLOAD_URI + "?" + urllib.parse.urlencode({
        "uploadType": "resumable", "part": "snippet,status",
    })
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {access}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": str(f.stat().st_size),
        "X-Upload-Content-Type": "video/mp4",
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            location = resp.headers["Location"]
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"YouTube API error {e.code}: {detail}") from e

    total = f.stat().st_size
    with open(f, "rb") as fh:
        offset = 0
        while offset < total:
            chunk = fh.read(CHUNK)
            end = offset + len(chunk) - 1
            creq = urllib.request.Request(location, data=chunk, method="PUT", headers={
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end}/{total}",
            })
            try:
                with urllib.request.urlopen(creq, timeout=600) as resp:
                    if resp.status in (200, 201):
                        result = json.loads(resp.read().decode())
                        if progress_cb:
                            progress_cb(100)
                        return result["id"]
            except urllib.error.HTTPError as e:
                if e.code == 308:
                    # 308 = chunk received, keep sending (resumable protocol).
                    # urllib raises it as an exception when no Location header.
                    rng = e.headers.get("Range", "") if e.headers else ""
                    acked = end + 1  # trust our own Content-Range by default
                    if rng.startswith("bytes=") and "-" in rng:
                        try:
                            acked = max(acked, int(rng.rsplit("-", 1)[1]) + 1)
                        except ValueError:
                            pass
                    offset = acked
                    fh.seek(offset)
                    if progress_cb:
                        progress_cb(round(offset * 100 / total))
                    continue
                detail = e.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"YouTube upload error {e.code}: {detail}") from e
            offset = end + 1
            if progress_cb:
                progress_cb(round(offset * 100 / total))
            # 308 means "continue" - urlopen only returns on final response
    raise RuntimeError("upload finished without a final response from YouTube")
