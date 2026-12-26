from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

import imagehash
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).parent))
from media_utils import (
    PHASH_THRESHOLD,
    compute_sha256,
    format_size,
    get_media_type,
    list_archive_media_files,
    list_media_files,
)

SOURCE_DIR = Path("/Users/kalyansingharoy/Desktop/test_photos")
EXT_ARCHIVE_DIR = Path("/Volumes/Elements/Media_Archive")
MANIFEST_PATH = Path(__file__).parent / "dedup_manifest.json"


def fast_inspect(path: Path) -> dict:
    media_type = get_media_type(path)
    size_bytes = path.stat().st_size
    sha256 = compute_sha256(path)
    resolution = "Video" if media_type == "Video" else "Unknown"
    phash_str = None

    if media_type == "Photo":
        try:
            with Image.open(path) as img:
                img_t = ImageOps.exif_transpose(img)
                resolution = f"{img_t.width}x{img_t.height}"
                phash_str = str(imagehash.phash(img_t.convert("RGB")))
        except Exception:
            pass

    return {
        "path": str(path),
        "filename": path.name,
        "media_type": media_type,
        "size_bytes": size_bytes,
        "size_human": format_size(size_bytes),
        "resolution": resolution,
        "sha256": sha256,
        "phash_str": phash_str,
    }


def main():
    t0 = time.time()
    print("Listing archive files in", EXT_ARCHIVE_DIR, flush=True)
    arch_files = list_archive_media_files(EXT_ARCHIVE_DIR)
    print(f"Found {len(arch_files)} existing archive files.", flush=True)

    with ThreadPoolExecutor(max_workers=8) as pool:
        arch_entries = list(pool.map(fast_inspect, arch_files))

    archive_sha: Dict[str, dict] = {}
    archive_photos: List[tuple] = []
    for entry in arch_entries:
        entry["source_origin"] = "Existing Archive"
        try:
            entry["display_location"] = str(Path(entry["path"]).relative_to(EXT_ARCHIVE_DIR))
        except Exception:
            entry["display_location"] = entry["filename"]
        archive_sha[entry["sha256"]] = entry
        if entry["phash_str"]:
            archive_photos.append((entry, imagehash.hex_to_hash(entry["phash_str"])))

    print("Listing source files in", SOURCE_DIR, flush=True)
    src_files = list_media_files(SOURCE_DIR)
    total_src = len(src_files)
    print(f"Inspecting {total_src} source files (SHA-256 + pHash)...", flush=True)

    src_entries: List[dict] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, res in enumerate(pool.map(fast_inspect, src_files), start=1):
            src_entries.append(res)
            if i % 1000 == 0 or i == total_src:
                print(f"  Hashed {i}/{total_src} ({time.time() - t0:.1f}s)", flush=True)

    print("Comparing hashes & perceptual similarity...", flush=True)
    kept_files: List[str] = []
    duplicates: List[dict] = []
    seen_sha: Dict[str, dict] = {}
    # Bucket pHashes by first 2 hex chars (or compare against list; 14k is fast if we only compare or use BK-tree/exact+prefix)
    kept_photos: List[tuple] = []

    def public_meta(item: dict) -> dict:
        return {
            "filename": item["filename"],
            "full_path": item["path"],
            "source_origin": item.get("source_origin", "Current Batch"),
            "display_location": item.get("display_location", item["filename"]),
            "media_type": item["media_type"],
            "size_bytes": item["size_bytes"],
            "size_human": item["size_human"],
            "resolution": item["resolution"],
            "sha256": item["sha256"],
        }

    for idx, item in enumerate(src_entries, start=1):
        item["source_origin"] = "Current Batch"
        item["display_location"] = item["filename"]
        sha = item["sha256"]

        if sha in archive_sha:
            orig = archive_sha[sha]
            duplicates.append(
                {
                    "duplicate": public_meta(item),
                    "original": public_meta(orig),
                    "match_scope": "Existing Archive",
                    "reason": "Exact SHA-256 match (Existing Archive)",
                    "phash_distance": 0,
                }
            )
            continue

        if sha in seen_sha:
            orig = seen_sha[sha]
            duplicates.append(
                {
                    "duplicate": public_meta(item),
                    "original": public_meta(orig),
                    "match_scope": "Current Batch",
                    "reason": "Exact SHA-256 match (Current Batch)",
                    "phash_distance": 0,
                }
            )
            continue

        matched_orig = None
        min_dist = None
        match_scope = "Current Batch"

        if item["phash_str"]:
            ph = imagehash.hex_to_hash(item["phash_str"])
            for orig, orig_ph in archive_photos:
                dist = int(ph - orig_ph)
                if dist <= PHASH_THRESHOLD and (min_dist is None or dist < min_dist):
                    min_dist = dist
                    matched_orig = orig
                    match_scope = "Existing Archive"

            if matched_orig is None:
                for orig, orig_ph in kept_photos:
                    dist = int(ph - orig_ph)
                    if dist <= PHASH_THRESHOLD and (min_dist is None or dist < min_dist):
                        min_dist = dist
                        matched_orig = orig
                        match_scope = "Current Batch"
                        if dist == 0:
                            break

        if matched_orig is not None:
            duplicates.append(
                {
                    "duplicate": public_meta(item),
                    "original": public_meta(matched_orig),
                    "match_scope": match_scope,
                    "reason": f"Near-duplicate / burst ({match_scope}, pHash diff: {min_dist})",
                    "phash_distance": min_dist,
                }
            )
            continue

        seen_sha[sha] = item
        kept_files.append(item["filename"])
        if item["phash_str"]:
            kept_photos.append((item, imagehash.hex_to_hash(item["phash_str"])))

        if idx % 2000 == 0:
            print(f"  Compared {idx}/{total_src} ({len(duplicates)} dups so far)", flush=True)

    manifest = {
        "source_dir": str(SOURCE_DIR),
        "external_archive_dir": str(EXT_ARCHIVE_DIR),
        "total_scanned": total_src,
        "kept_count": len(kept_files),
        "duplicate_count": len(duplicates),
        "kept_files": kept_files,
        "duplicates": duplicates,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest), encoding="utf-8")
    print(
        f"DONE in {time.time() - t0:.1f}s: TOTAL={total_src}, UNIQUE={len(kept_files)}, DUPLICATES={len(duplicates)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
