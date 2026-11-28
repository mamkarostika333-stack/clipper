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
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(src, download=True)
        video_id = info.get("id", "video")
        title = info.get("title", "video")
        duration = info.get("duration")
        path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")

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
