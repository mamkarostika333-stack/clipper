import os
import re
from pathlib import Path


def is_url(src: str) -> bool:
    return bool(re.match(r"^https?://", src.strip(), flags=re.IGNORECASE)) or src.strip().startswith("www.")


def download_video(src: str, out_dir: Path) -> tuple[str, str]:
    import yt_dlp

    max_height = int(os.environ.get("DOWNLOAD_HEIGHT", "1080"))

    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "format": (
            f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/"
            f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
        ),
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "no_warnings": True,
        "concurrent_fragment_downloads": 8,
        "retries": 3,
    }
    # YouTube 'Sign in to confirm you're not a bot' workaround:
    # 1) a cookies.txt file in the program folder (exported via a browser
    #    extension like 'Get cookies.txt LOCALLY'), or
    # 2) DOWNLOAD_COOKIES=chrome / firefox / edge -> read cookies from the browser
    cookies_file = Path("cookies.txt")
    browser_cookies = os.environ.get("DOWNLOAD_COOKIES", "").strip()
    if cookies_file.exists():
        opts["cookiefile"] = str(cookies_file)
        print("      using cookies from cookies.txt")
    elif browser_cookies and browser_cookies.lower() != "off":
        opts["cookiesfrombrowser"] = (browser_cookies, None, None, None)
        print(f"      using cookies from browser: {browser_cookies}")
    # SponsorBlock: cut EMBEDDED ads (sponsor segments, intros, 'like and
    # subscribe' reminders) out of the downloaded video using crowd-sourced
    # markers. Works for YouTube videos; disable with SPONSORBLOCK=0.
    if os.environ.get("SPONSORBLOCK", "1") != "0":
        cats = [c.strip() for c in os.environ.get(
            "SPONSORBLOCK_CATS", "sponsor,selfpromo,interaction,intro,outro,preview"
        ).split(",") if c.strip()]
        if cats:
            # force_keyframes=True makes yt-dlp re-encode the WHOLE video (100% CPU
            # for minutes); False = stream copy, instant and near-zero CPU, but cut
            # boundaries snap to keyframes (may drift by a couple of seconds).
            accurate = os.environ.get("SPONSORBLOCK_ACCURATE", "0") == "1"
            opts["postprocessors"] = [
                {"key": "SponsorBlock", "when": "after_filter"},
                {"key": "ModifyChapters", "remove_sponsor_segments": cats,
                 "force_keyframes": accurate},
            ]
            mode = "accurate (re-encodes the video once, high CPU)" if accurate else "fast (no CPU load, boundaries may drift ~1-2s)"
            print(f"      SponsorBlock: embedded ads will be cut if markers exist ({','.join(cats)}; {mode})")
    sb_wanted = bool(opts.get("postprocessors"))
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(src, download=False)
    video_id = info.get("id", "video")
    title = info.get("title", "video")
    duration = info.get("duration")

    # each video gets its OWN folder (output/<video_id>/) so one download can
    # never overwrite another video's source.mp4 (previously everything was
    # written to output/source.mp4 and the last download clobbered the rest)
    final_dir = Path(out_dir) / video_id
    final_dir.mkdir(parents=True, exist_ok=True)
    opts["outtmpl"] = str(final_dir / "source.%(ext)s")

    marker = final_dir / "source_id.txt"
    sb_marker = final_dir / "source_sb.txt"
    path = final_dir / "source.mp4"
    reuse = path.exists() and marker.exists() and marker.read_text(encoding="utf-8").strip() == video_id
    if reuse and sb_wanted and not sb_marker.exists():
        # the file on disk was downloaded BEFORE SponsorBlock cutting existed
        # (or with it disabled) - re-download once so embedded ads are cut
        print("      source.mp4 was downloaded WITHOUT ad-cutting - re-downloading with SponsorBlock")
        reuse = False
    if reuse:
        print("      source.mp4 already downloaded for this video - reusing")
    else:
        for old in out_dir.glob("source.*"):
            old.unlink()
        sb_marker.unlink(missing_ok=True)
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(src, download=True)
        marker.write_text(video_id, encoding="utf-8")
        if sb_wanted:
            sb_marker.write_text(video_id, encoding="utf-8")

    if not path.exists():
        candidates = sorted(out_dir.glob("source.*"))
        if not candidates:
            raise RuntimeError(f"Downloaded file not found in {out_dir}")
        path = candidates[0]

    if duration:
        print(f"      downloaded: {path.name} ({int(duration) // 60} min {int(duration) % 60} sec) [{title}]")
    else:
        print(f"      downloaded: {path.name} [{title}]")
    return str(path), video_id
