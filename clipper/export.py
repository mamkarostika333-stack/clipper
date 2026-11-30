"""Export approved clips to the publish folder with a manifest for Account Manager."""
import json
import shutil
import time
from pathlib import Path

from . import store


def accounts_for(category: str) -> list[str]:
    return [f"TikTok - {category}", f"YouTube Shorts - {category}"]


def export_approved(export_dir: str | Path = "publish") -> tuple[list[dict], list[str]]:
    """Copy approved clips (only with confirmed rights) to export_dir.

    Returns (exported_entries, skipped_notes).
    """
    dest_root = Path(export_dir)
    dest_root.mkdir(parents=True, exist_ok=True)
    manifest_path = dest_root / "manifest.json"

    manifest = []
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = []
    exported_names = {Path(m["file"]).name for m in manifest}

    exported, skipped = [], []
    for clip in store.list_clips(status="approved"):
        src_row = store.get_source(clip["source_id"]) if clip["source_id"] else None
        if not src_row or not src_row["rights_confirmed"]:
            skipped.append(f"clip {clip['id']}: rights not confirmed - publication blocked")
            continue
        category = clip.get("category") or (src_row.get("category") or "Uncategorized")
        src_file = Path(clip["path"])
        if not src_file.exists():
            skipped.append(f"clip {clip['id']}: file missing ({src_file.name})")
            continue
        dest_dir = dest_root / category
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src_file.name
        if src_file.name not in exported_names:
            shutil.copy2(src_file, dest)
            caption = clip.get("caption") or ""
            hashtags = clip.get("hashtags") or ""
            if not caption or not hashtags:
                frag = store.get_fragment(clip["fragment_id"]) if clip.get("fragment_id") else None
                if frag:
                    caption = caption or frag.get("caption", "")
                    hashtags = hashtags or frag.get("hashtags", "")
            entry = {
                "file": str(dest),
                "category": category,
                "accounts": accounts_for(category),
                "source_url": src_row.get("url") or src_row.get("path"),
                "source_title": src_row.get("title"),
                "duration": clip.get("duration"),
                "description": caption,
                "hashtags": hashtags,
                "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            manifest.append(entry)
            exported.append(entry)
            exported_names.add(src_file.name)

    if exported:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return exported, skipped
