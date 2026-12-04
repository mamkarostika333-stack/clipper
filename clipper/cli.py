import argparse
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv

from .pipeline import run_pipeline

BUILD = "2026-12-01-sm36h"


def main() -> None:
    load_dotenv()
    print(f"clipper build: {BUILD}")
    parser = argparse.ArgumentParser(
        description="Cut a video/stream recording into vertical short clips."
    )
    parser.add_argument("input", nargs="?", default=None, help="Path to source video (mp4/mkv/...), or use --gui")
    parser.add_argument("-o", "--out", default="output", help="Output directory")
    parser.add_argument("--max-clips", type=int, default=10)
    parser.add_argument("--min-len", type=int, default=int(os.environ.get("MIN_LEN", "15")), help="Minimum clip length, seconds")
    parser.add_argument("--max-len", type=int, default=int(os.environ.get("MAX_LEN", "60")), help="Maximum clip length, seconds")
    parser.add_argument("--whisper-model", default=None, help="Overrides WHISPER_MODEL from .env")
    parser.add_argument("--language", default=None, help="Audio language code, e.g. ru")
    parser.add_argument("--no-subs", action="store_true", help="Do not burn subtitles")
    parser.add_argument("--gui", action="store_true", help="Open Source Manager window")
    args = parser.parse_args()

    if args.gui:
        from .gui import run_gui
        run_gui()
        return
    if not args.input:
        parser.error("the following arguments are required: input (or use --gui)")

    run_pipeline(
        src=args.input,
        out_dir=args.out,
        max_clips=args.max_clips,
        min_len=args.min_len,
        max_len=args.max_len,
        whisper_model=args.whisper_model or os.environ.get("WHISPER_MODEL", "small"),
        language=args.language,
        with_subs=not args.no_subs,
    )


if __name__ == "__main__":
    main()
