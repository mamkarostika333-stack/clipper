import argparse

from dotenv import load_dotenv

from .pipeline import run_pipeline


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Cut a video/stream recording into vertical short clips."
    )
    parser.add_argument("input", help="Path to source video (mp4/mkv/...)")
    parser.add_argument("-o", "--out", default="output", help="Output directory")
    parser.add_argument("--max-clips", type=int, default=6)
    parser.add_argument("--min-len", type=int, default=15, help="Minimum clip length, seconds")
    parser.add_argument("--max-len", type=int, default=60, help="Maximum clip length, seconds")
    parser.add_argument("--whisper-model", default="small")
    parser.add_argument("--language", default=None, help="Audio language code, e.g. ru")
    parser.add_argument("--no-subs", action="store_true", help="Do not burn subtitles")
    args = parser.parse_args()

    run_pipeline(
        src=args.input,
        out_dir=args.out,
        max_clips=args.max_clips,
        min_len=args.min_len,
        max_len=args.max_len,
        whisper_model=args.whisper_model,
        language=args.language,
        with_subs=not args.no_subs,
    )


if __name__ == "__main__":
    main()
