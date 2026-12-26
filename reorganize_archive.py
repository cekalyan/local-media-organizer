from __future__ import annotations

import os
import shutil
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

import chromadb
import requests

sys.path.insert(0, str(Path(__file__).parent))
from ai_service import EMBED_MODEL, OLLAMA_URL, ensure_embed_model
from kb_service import COLLECTION_NAME
from media_utils import (
    ALL_MEDIA_EXTENSIONS,
    assert_valid_archive_target,
    compute_sha256,
    detect_media_category,
    extract_date_info,
    get_media_type,
    list_media_files,
    resolve_collision,
)

ARCHIVE_ROOT = Path("/Volumes/Elements/Media_Archive")


def load_existing_kb_by_sha(kb_dir: Path) -> Dict[str, dict]:
    by_sha: Dict[str, dict] = {}
    if not kb_dir.exists():
        return by_sha
    try:
        client = chromadb.PersistentClient(path=str(kb_dir))
        col = client.get_or_create_collection(name=COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
        res = col.get(include=["metadatas"])
        for meta in res.get("metadatas") or []:
            sha = meta.get("sha256")
            if sha:
                by_sha[sha] = meta
    except Exception as exc:
        print(f"Note: could not read prior KB: {exc}", flush=True)
    return by_sha


def embed_batch(texts: List[str]) -> List[List[float]]:
    resp = requests.post(
        f"{OLLAMA_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["embeddings"]


def classify_file_target(path: Path) -> dict:
    media_type = get_media_type(path)
    date_info = extract_date_info(path, media_type)
    category = detect_media_category(path, media_type)
    sha = compute_sha256(path)
    return {
        "src": path,
        "media_type": media_type,
        "year": date_info["year"],
        "month": date_info["month"],
        "date": date_info["date"],
        "category": category,
        "sha256": sha,
    }


def main():
    t0 = time.time()
    kb_dir = ARCHIVE_ROOT / ".media_kb"
    old_kb_by_sha = load_existing_kb_by_sha(kb_dir)
    print(f"Loaded {len(old_kb_by_sha)} existing KB records by SHA-256.", flush=True)

    # Collect all media files in ARCHIVE_ROOT (skipping .media_kb and hidden files)
    all_files: List[Path] = []
    for root, dirs, files in os.walk(ARCHIVE_ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "media_kb"]
        for fname in files:
            if fname.startswith("."):
                continue
            p = Path(root) / fname
            if p.suffix.lower() in ALL_MEDIA_EXTENSIONS:
                all_files.append(p)

    print(f"Found {len(all_files)} media files to organize into YYYY/Mon/Category...", flush=True)

    with ThreadPoolExecutor(max_workers=8) as pool:
        classified = list(pool.map(classify_file_target, all_files))

    moved_count = 0
    already_ok = 0
    tree_counts: Dict[tuple, int] = defaultdict(int)
    kb_items: List[dict] = []

    for idx, info in enumerate(classified, start=1):
        src: Path = info["src"]
        dst_dir = ARCHIVE_ROOT / info["year"] / info["month"] / info["category"]
        dst_dir.mkdir(parents=True, exist_ok=True)
        desired_dst = dst_dir / src.name

        if src.resolve() == desired_dst.resolve():
            final_dst = src
            already_ok += 1
        else:
            final_dst = resolve_collision(desired_dst)
            assert_valid_archive_target(ARCHIVE_ROOT, final_dst)
            shutil.move(str(src), str(final_dst))
            moved_count += 1

        rel_path = str(final_dst.relative_to(ARCHIVE_ROOT))
        tree_counts[(info["year"], info["month"], info["category"])] += 1

        prior = old_kb_by_sha.get(info["sha256"], {})
        kb_items.append(
            {
                "relative_path": rel_path,
                "filename": final_dst.name,
                "date": prior.get("date") or info["date"],
                "year": info["year"],
                "month": info["month"],
                "media_type": info["media_type"],
                "category": info["category"],
                "tags": prior.get("tags", ""),
                "description": prior.get("description") or f"{info['category']} item {final_dst.name} from {info['date']}",
                "quality_score": float(prior.get("quality_score", 7.0)),
                "sha256": info["sha256"],
            }
        )

        if idx % 1000 == 0:
            print(f"  Organized {idx}/{len(classified)} ({time.time() - t0:.1f}s)", flush=True)

    # Clean up empty old folders (like 2026/05_May..12_December) and root ._* AppleDouble files
    for root, dirs, files in os.walk(ARCHIVE_ROOT, topdown=False):
        rpath = Path(root)
        if ".media_kb" in rpath.parts:
            continue
        if rpath == ARCHIVE_ROOT:
            for f in files:
                if f.startswith("._"):
                    try:
                        (rpath / f).unlink()
                    except Exception:
                        pass
            continue
        if not any(rpath.iterdir()):
            try:
                rpath.rmdir()
            except Exception:
                pass

    print(f"Organized all {len(classified)} files (moved={moved_count}, already_in_place={already_ok}). Rebuilding .media_kb...", flush=True)

    # Rebuild ChromaDB cleanly so no stale flat/old relative paths remain
    if kb_dir.exists():
        shutil.rmtree(kb_dir)
    kb_dir.mkdir(parents=True, exist_ok=True)

    ok, msg = ensure_embed_model()
    if not ok:
        raise RuntimeError(msg)

    client = chromadb.PersistentClient(path=str(kb_dir))
    col = client.get_or_create_collection(name=COLLECTION_NAME, metadata={"hnsw:space": "cosine"})

    batch_size = 64
    for i in range(0, len(kb_items), batch_size):
        chunk = kb_items[i : i + batch_size]
        docs = [
            f"Date: {x['date']} | Type: {x['media_type']} | Category: {x['category']} | Tags: {x['tags']} | Filename: {x['filename']} | Description: {x['description']}"
            for x in chunk
        ]
        vecs = embed_batch(docs)
        col.upsert(
            ids=[x["relative_path"] for x in chunk],
            embeddings=vecs,
            documents=docs,
            metadatas=[
                {
                    "relative_path": x["relative_path"],
                    "filename": x["filename"],
                    "date": x["date"],
                    "year": x["year"],
                    "month": x["month"],
                    "media_type": x["media_type"],
                    "category": x["category"],
                    "tags": x["tags"],
                    "description": x["description"],
                    "quality_score": x["quality_score"],
                    "sha256": x["sha256"],
                }
                for x in chunk
            ],
        )

    loose_in_root = list_media_files(ARCHIVE_ROOT)
    print(f"REBUILD_DONE in {time.time() - t0:.1f}s | KB_COUNT={col.count()} | LOOSE_IN_ROOT={len(loose_in_root)}", flush=True)
    print("--- FOLDER_TREE ---", flush=True)
    for (yr, mo, cat), cnt in sorted(tree_counts.items()):
        print(f"  {yr}/{mo}/{cat}: {cnt}", flush=True)


if __name__ == "__main__":
    main()
