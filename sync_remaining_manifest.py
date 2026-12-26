from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Set

sys.path.insert(0, str(Path(__file__).parent))
from media_utils import ALL_MEDIA_EXTENSIONS, compute_sha256, list_media_files

SOURCE_DIR = Path("/Users/kalyansingharoy/Desktop/test_photos")
ARCHIVE_DIR = Path("/Volumes/Elements/Media_Archive")
MANIFEST_PATH = Path(__file__).parent / "dedup_manifest.json"


def hash_path(p: Path) -> tuple[str, str]:
    return str(p), compute_sha256(p)


def main():
    t0 = time.time()
    arch_files = []
    for root, dirs, files in os.walk(ARCHIVE_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "media_kb"]
        for fname in files:
            if not fname.startswith(".") and Path(fname).suffix.lower() in ALL_MEDIA_EXTENSIONS:
                arch_files.append(Path(root) / fname)

    print(f"Hashing {len(arch_files)} already-archived files in {ARCHIVE_DIR}...", flush=True)
    arch_hashes: Set[str] = set()
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _, sha in pool.map(hash_path, arch_files):
            arch_hashes.add(sha)
    print(f"Archive hashes ready ({len(arch_hashes)} unique) in {time.time() - t0:.1f}s.", flush=True)

    src_files = list_media_files(SOURCE_DIR)
    print(f"Hashing {len(src_files)} files in {SOURCE_DIR}...", flush=True)
    remaining_files = []
    already_copied = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, (p_str, sha) in enumerate(pool.map(hash_path, src_files), start=1):
            if sha in arch_hashes:
                already_copied += 1
            else:
                remaining_files.append(Path(p_str).name)
            if i % 3000 == 0 or i == len(src_files):
                print(f"  Checked {i}/{len(src_files)} (remaining={len(remaining_files)}, already_copied={already_copied})", flush=True)

    manifest = {
        "source_dir": str(SOURCE_DIR),
        "external_archive_dir": str(ARCHIVE_DIR),
        "total_scanned": len(src_files),
        "kept_count": len(remaining_files),
        "duplicate_count": 0,
        "kept_files": remaining_files,
        "duplicates": [],
    }
    MANIFEST_PATH.write_text(json.dumps(manifest), encoding="utf-8")
    print(f"DONE in {time.time() - t0:.1f}s: ALREADY_COPIED={already_copied} | REMAINING_UNCOPIED={len(remaining_files)}", flush=True)


if __name__ == "__main__":
    main()
