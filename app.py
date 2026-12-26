from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from send2trash import send2trash

from ai_service import OLLAMA_URL, VISION_MODEL, analyze_media_with_moondream, check_ollama_status
from kb_service import get_kb_stats, search_media, upsert_media_items
from media_utils import (
    ALL_MEDIA_EXTENSIONS,
    VALID_CATEGORIES,
    VALID_MONTHS,
    assert_valid_archive_target,
    compute_sha256,
    copy_with_verify,
    detect_duplicates,
    detect_media_category,
    extract_date_info,
    get_media_type,
    inspect_file_for_dedup,
    list_media_files,
    make_thumbnail_bytes,
    sanitize_folder_part,
    sanitize_slug,
)
from tags_service import load_tags, save_tags

DEFAULT_SOURCE_DIR = Path("/Users/kalyansingharoy/Desktop/test_photos")
DEFAULT_ARCHIVE_DIR = Path("/Volumes/Elements/Media_Archive")
DEFAULT_FETCHED_DIR = Path("/Users/kalyansingharoy/Desktop/Fetched_Media")
DEDUP_MANIFEST_PATH = Path(__file__).parent / "dedup_manifest.json"

app = FastAPI(title="Local Media Organizer & Portable Knowledge Base")

STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class TagsUpdateRequest(BaseModel):
    tags: List[str]


class ArchiveCopyItem(BaseModel):
    filename: str
    proposed_filename: str
    year: str
    month: str
    date: str
    media_type: str
    category: Optional[str] = None
    tags: List[str] = []
    description: str
    quality_score: int = 7
    selected: bool = True


class ArchiveCopyRequest(BaseModel):
    source_dir: Optional[str] = None
    archive_dir: Optional[str] = None
    items: List[ArchiveCopyItem]


class TrashDuplicatesRequest(BaseModel):
    source_dir: Optional[str] = None
    archive_dir: Optional[str] = None
    filenames: List[str]


class SearchRequest(BaseModel):
    archive_dir: Optional[str] = None
    query: str
    top_k: Optional[int] = None


class FetchRequest(BaseModel):
    archive_dir: Optional[str] = None
    fetched_dir: Optional[str] = None
    relative_paths: List[str]


class TransferExternalRequest(BaseModel):
    source_archive_dir: Optional[str] = None
    external_dest_dir: str


class CleanupLocalRequest(BaseModel):
    local_archive_dir: str
    external_dest_dir: str


def _resolve_dir(raw: Optional[str], default: Path) -> Path:
    if raw and raw.strip():
        return Path(raw.strip()).expanduser()
    return default


def _safe_source_file(source_dir: Path, filename: str) -> Path:
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid filename")
    path = (source_dir / filename).resolve()
    if path.parent != source_dir.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {filename}")
    return path


def _safe_archive_file(archive_dir: Path, relative_path: str) -> Path:
    if not relative_path or relative_path.startswith("/") or ".." in Path(relative_path).parts:
        raise HTTPException(status_code=400, detail="Invalid relative path")
    root = archive_dir.resolve()
    path = (root / relative_path).resolve()
    if not str(path).startswith(str(root) + os.sep) or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Archive file not found: {relative_path}")
    return path


def _list_external_volumes() -> List[str]:
    vols_dir = Path("/Volumes")
    if not vols_dir.exists():
        return []
    result = []
    for p in sorted(vols_dir.iterdir(), key=lambda x: x.name.lower()):
        if p.name.startswith("."):
            continue
        try:
            if p.resolve() == Path("/"):
                continue
        except Exception:
            pass
        if p.is_dir():
            result.append(str(p))
    return result


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/tags")
def get_tags():
    return {"tags": load_tags()}


@app.post("/api/tags")
def update_tags(req: TagsUpdateRequest):
    saved = save_tags(req.tags)
    return {"tags": saved}


@app.get("/api/status")
def get_status(
    source_dir: Optional[str] = Query(None),
    archive_dir: Optional[str] = Query(None),
):
    src = _resolve_dir(source_dir, DEFAULT_SOURCE_DIR)
    arch = _resolve_dir(archive_dir, DEFAULT_ARCHIVE_DIR)
    if src == DEFAULT_SOURCE_DIR:
        src.mkdir(parents=True, exist_ok=True)

    files = list_media_files(src)
    photos = sum(1 for f in files if get_media_type(f) == "Photo")
    videos = len(files) - photos

    return {
        "source_dir": str(src),
        "default_archive_dir": str(DEFAULT_ARCHIVE_DIR),
        "archive_dir": str(arch),
        "default_fetched_dir": str(DEFAULT_FETCHED_DIR),
        "total_count": len(files),
        "photo_count": photos,
        "video_count": videos,
        "volumes": _list_external_volumes(),
        "ollama": check_ollama_status(),
        "ollama_url": OLLAMA_URL,
        "vision_model": VISION_MODEL,
        "kb_stats": get_kb_stats(arch),
        "tags": load_tags(),
    }


@app.get("/api/thumbnail")
def get_source_thumbnail(
    filename: str = Query(...),
    source_dir: Optional[str] = Query(None),
):
    src = _resolve_dir(source_dir, DEFAULT_SOURCE_DIR)
    path = _safe_source_file(src, filename)
    media_type = get_media_type(path)
    try:
        data = make_thumbnail_bytes(path, media_type)
        return Response(content=data, media_type="image/jpeg")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Thumbnail error: {exc}")


@app.get("/api/existing-thumbnail")
def get_existing_thumbnail(full_path: str = Query(...)):
    p = Path(full_path).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() not in ALL_MEDIA_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Media file not found")
    media_type = get_media_type(p)
    try:
        data = make_thumbnail_bytes(p, media_type)
        return Response(content=data, media_type="image/jpeg")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Thumbnail error: {exc}")


@app.get("/api/archive-thumbnail")
def get_archive_thumbnail(
    relative_path: str = Query(...),
    archive_dir: Optional[str] = Query(None),
):
    arch = _resolve_dir(archive_dir, DEFAULT_ARCHIVE_DIR)
    path = _safe_archive_file(arch, relative_path)
    media_type = get_media_type(path)
    try:
        data = make_thumbnail_bytes(path, media_type)
        return Response(content=data, media_type="image/jpeg")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Thumbnail error: {exc}")


def _build_proposed_filename(date_str: str, tags: List[str], subject_slug: str, ext: str) -> str:
    tag_part = "_".join(sanitize_slug(t, fallback=t.replace(" ", "_")) for t in tags if t.strip())
    subj_part = sanitize_slug(subject_slug, fallback="Media-Moment")
    if tag_part:
        return f"{date_str}_{tag_part}_{subj_part}{ext}"
    return f"{date_str}_Untagged_{subj_part}{ext}"


def _build_preview_item(path: Path, master_tags: List[str], video_meta: Optional[dict] = None) -> dict:
    media_type = get_media_type(path)
    date_info = extract_date_info(path, media_type, video_meta=video_meta)
    ai_info = analyze_media_with_moondream(path, media_type, master_tags)

    year = sanitize_folder_part(date_info["year"], "Unknown")
    month = sanitize_folder_part(date_info["month"], "Unknown")
    if month not in VALID_MONTHS:
        month = "Unknown"
    date_str = date_info["date"]
    ext = path.suffix.lower() or ".jpg"
    tags = ai_info["tags"]
    subject_slug = ai_info["subject_slug"]
    proposed_filename = _build_proposed_filename(date_str, tags, subject_slug, ext)
    category = detect_media_category(path, media_type)
    proposed_rel_path = f"{year}/{month}/{category}/{proposed_filename}"

    return {
        "filename": path.name,
        "ext": ext,
        "media_type": media_type,
        "category": category,
        "date": date_str,
        "year": year,
        "month": month,
        "date_source": date_info["date_source"],
        "tags": tags,
        "subject_slug": subject_slug,
        "proposed_filename": proposed_filename,
        "proposed_path": proposed_rel_path,
        "description": ai_info["description"],
        "quality_score": ai_info["quality_score"],
        "needs_input": ai_info["needs_input"],
        "confusion_reason": ai_info["confusion_reason"],
        "ai_best_guess": ai_info["ai_best_guess"],
        "warning": ai_info.get("warning"),
    }


@app.get("/api/dedup-manifest")
def get_dedup_manifest(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    if not DEDUP_MANIFEST_PATH.exists():
        return {"exists": False, "total_scanned": 0, "kept_count": 0, "duplicate_count": 0, "duplicates": []}
    data = json.loads(DEDUP_MANIFEST_PATH.read_text(encoding="utf-8"))
    dups = data.get("duplicates", [])
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "exists": True,
        "source_dir": data.get("source_dir"),
        "external_archive_dir": data.get("external_archive_dir"),
        "total_scanned": data.get("total_scanned", 0),
        "kept_count": data.get("kept_count", 0),
        "duplicate_count": len(dups),
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (len(dups) + page_size - 1) // page_size),
        "duplicates": dups[start:end],
    }


@app.post("/api/trash-all-manifest-duplicates")
def trash_all_manifest_duplicates(req: TrashDuplicatesRequest):
    if not DEDUP_MANIFEST_PATH.exists():
        raise HTTPException(status_code=404, detail="No dedup manifest found")
    data = json.loads(DEDUP_MANIFEST_PATH.read_text(encoding="utf-8"))
    dups = data.get("duplicates", [])
    src = _resolve_dir(req.source_dir, DEFAULT_SOURCE_DIR)
    arch = _resolve_dir(req.archive_dir, DEFAULT_ARCHIVE_DIR)
    log_dir = arch / ".media_kb"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "trash_log.jsonl"

    trashed = []
    errors = []
    exclude_set = set(req.filenames)  # filenames user unchecked / wants to skip
    remaining_dups = []

    for pair in dups:
        fname = pair["duplicate"]["filename"]
        if fname in exclude_set:
            remaining_dups.append(pair)
            continue
        try:
            path = _safe_source_file(src, fname)
            sha = compute_sha256(path)
            send2trash(str(path))
            entry = {
                "timestamp": datetime.now().isoformat(),
                "action": "send2trash",
                "filename": fname,
                "original_path": str(path),
                "sha256": sha,
            }
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(json.dumps(entry) + "\n")
            trashed.append(fname)
        except Exception as exc:
            errors.append({"filename": fname, "error": str(exc)})
            remaining_dups.append(pair)

    data["duplicates"] = remaining_dups
    data["duplicate_count"] = len(remaining_dups)
    DEDUP_MANIFEST_PATH.write_text(json.dumps(data), encoding="utf-8")
    return {
        "trashed_count": len(trashed),
        "remaining_duplicates": len(remaining_dups),
        "errors": errors,
        "log_path": str(log_path),
    }


@app.get("/api/scan-stream")
def scan_stream(
    source_dir: Optional[str] = Query(None),
    archive_dir: Optional[str] = Query(None),
    external_archive_dir: Optional[str] = Query(None),
    test_limit: int = Query(50),
    offset: int = Query(0, ge=0),
    batch_size: int = Query(500, ge=1, le=1000),
):
    src = _resolve_dir(source_dir, DEFAULT_SOURCE_DIR)
    arch = _resolve_dir(archive_dir, DEFAULT_ARCHIVE_DIR)
    archive_dirs = [arch]
    if external_archive_dir and external_archive_dir.strip():
        archive_dirs.append(Path(external_archive_dir.strip()).expanduser())

    master_tags = load_tags()
    use_manifest = False
    kept_from_manifest: List[Path] = []
    manifest_dups: List[dict] = []

    if DEDUP_MANIFEST_PATH.exists():
        try:
            mdata = json.loads(DEDUP_MANIFEST_PATH.read_text(encoding="utf-8"))
            if Path(mdata.get("source_dir", "")).resolve() == src.resolve():
                use_manifest = True
                kept_from_manifest = [src / fn for fn in mdata.get("kept_files", []) if (src / fn).is_file()]
                manifest_dups = mdata.get("duplicates", [])
        except Exception:
            use_manifest = False

    if use_manifest:
        effective_limit = test_limit if test_limit and test_limit > 0 else batch_size
        batch_files = kept_from_manifest[offset : offset + effective_limit]
        total_available = len(kept_from_manifest)
    else:
        all_files = list_media_files(src)
        effective_limit = test_limit if test_limit and test_limit > 0 else batch_size
        batch_files = all_files[offset : offset + effective_limit]
        total_available = len(all_files)

    def event_generator():
        yield f"data: {json.dumps({'type': 'start', 'total_in_folder': total_available, 'batch_total': len(batch_files), 'offset': offset, 'used_manifest': use_manifest})}\n\n"
        if not batch_files:
            yield f"data: {json.dumps({'type': 'done', 'kept_total': 0, 'duplicate_total': len(manifest_dups) if use_manifest else 0})}\n\n"
            return

        if use_manifest:
            kept_items = [inspect_file_for_dedup(p) for p in batch_files]
            duplicates = manifest_dups[:50]  # UI shows paginated manifest in Duplicate Review tab
            yield f"data: {json.dumps({'type': 'duplicates', 'duplicates': duplicates, 'kept_total': len(kept_items), 'duplicate_total': len(manifest_dups), 'from_manifest': True})}\n\n"
        else:
            yield f"data: {json.dumps({'type': 'phase', 'message': f'Checking {len(batch_files)} items for duplicates...'})}\n\n"
            kept_items, duplicates = detect_duplicates(batch_files, archive_dirs=archive_dirs)
            yield f"data: {json.dumps({'type': 'duplicates', 'duplicates': duplicates, 'kept_total': len(kept_items), 'duplicate_total': len(duplicates), 'from_manifest': False})}\n\n"

        for idx, entry in enumerate(kept_items, start=1):
            path: Path = entry["path"]
            preview_item = _build_preview_item(path, master_tags, video_meta=entry.get("video_meta"))
            preview_item["size_human"] = entry["size_human"]
            preview_item["resolution"] = entry["resolution"]
            payload = {
                "type": "item",
                "index": idx,
                "total": len(kept_items),
                "item": preview_item,
            }
            yield f"data: {json.dumps(payload)}\n\n"

        yield f"data: {json.dumps({'type': 'done', 'kept_total': len(kept_items), 'duplicate_total': len(manifest_dups) if use_manifest else len(duplicates)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/analyze-single")
def analyze_single(
    filename: str = Query(...),
    source_dir: Optional[str] = Query(None),
):
    src = _resolve_dir(source_dir, DEFAULT_SOURCE_DIR)
    path = _safe_source_file(src, filename)
    entry = inspect_file_for_dedup(path)
    master_tags = load_tags()
    item = _build_preview_item(path, master_tags, video_meta=entry.get("video_meta"))
    item["size_human"] = entry["size_human"]
    item["resolution"] = entry["resolution"]
    return item


@app.post("/api/trash-duplicates")
def trash_duplicates(req: TrashDuplicatesRequest):
    src = _resolve_dir(req.source_dir, DEFAULT_SOURCE_DIR)
    arch = _resolve_dir(req.archive_dir, DEFAULT_ARCHIVE_DIR)
    trashed = []
    errors = []

    log_dir = arch / ".media_kb"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "trash_log.jsonl"

    for fname in req.filenames:
        try:
            path = _safe_source_file(src, fname)
            sha = compute_sha256(path)
            send2trash(str(path))
            entry = {
                "timestamp": datetime.now().isoformat(),
                "action": "send2trash",
                "filename": fname,
                "original_path": str(path),
                "sha256": sha,
            }
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(json.dumps(entry) + "\n")
            trashed.append(fname)
        except Exception as exc:
            errors.append({"filename": fname, "error": str(exc)})

    return {
        "trashed_count": len(trashed),
        "trashed": trashed,
        "errors": errors,
        "log_path": str(log_path),
    }


@app.post("/api/copy-archive")
def copy_to_archive(req: ArchiveCopyRequest):
    src_dir = _resolve_dir(req.source_dir, DEFAULT_SOURCE_DIR)
    arch_dir = _resolve_dir(req.archive_dir, DEFAULT_ARCHIVE_DIR)
    arch_dir.mkdir(parents=True, exist_ok=True)

    copied = []
    skipped = []
    errors = []
    kb_records = []

    for item in req.items:
        if not item.selected:
            skipped.append({"filename": item.filename, "reason": "Unchecked"})
            continue

        try:
            src_path = _safe_source_file(src_dir, item.filename)
            year_dir = sanitize_folder_part(item.year, "Unknown")
            month_dir = sanitize_folder_part(item.month, "Unknown")
            if month_dir not in VALID_MONTHS:
                month_dir = "Unknown"
            cat_dir = item.category if item.category in VALID_CATEGORIES else detect_media_category(src_path, item.media_type)

            clean_name = sanitize_folder_part(item.proposed_filename, src_path.name)
            if "." not in clean_name:
                clean_name = f"{clean_name}{src_path.suffix.lower()}"

            dst_path = arch_dir / year_dir / month_dir / cat_dir / clean_name
            assert_valid_archive_target(arch_dir, dst_path)
            final_dst, sha = copy_with_verify(src_path, dst_path, allow_collision_rename=True)
            rel_path = str(final_dst.relative_to(arch_dir))

            copied.append(
                {
                    "source": item.filename,
                    "destination": str(final_dst),
                    "relative_path": rel_path,
                    "sha256": sha,
                }
            )
            kb_records.append(
                {
                    "relative_path": rel_path,
                    "filename": final_dst.name,
                    "date": item.date,
                    "year": year_dir,
                    "month": month_dir,
                    "media_type": item.media_type,
                    "tags": item.tags,
                    "description": item.description,
                    "quality_score": item.quality_score,
                    "sha256": sha,
                }
            )
        except Exception as exc:
            errors.append({"filename": item.filename, "error": str(exc)})

    kb_result = upsert_media_items(arch_dir, kb_records)
    return JSONResponse(
        {
            "archive_dir": str(arch_dir),
            "copied_count": len(copied),
            "skipped_count": len(skipped),
            "error_count": len(errors),
            "kb_indexed": kb_result.get("indexed", 0),
            "kb_errors": kb_result.get("errors", []),
            "copied": copied,
            "errors": errors,
        }
    )


@app.post("/api/kb/search")
def kb_search(req: SearchRequest):
    arch = _resolve_dir(req.archive_dir, DEFAULT_ARCHIVE_DIR)
    if not req.query.strip():
        return {"results": [], "error": "Please enter a search query"}
    return search_media(arch, req.query.strip(), top_k=req.top_k)


@app.post("/api/kb/fetch")
def kb_fetch(req: FetchRequest):
    arch = _resolve_dir(req.archive_dir, DEFAULT_ARCHIVE_DIR)
    fetched_dir = _resolve_dir(req.fetched_dir, DEFAULT_FETCHED_DIR)
    fetched_dir.mkdir(parents=True, exist_ok=True)

    copied = []
    errors = []
    for rel in req.relative_paths:
        try:
            src_path = _safe_archive_file(arch, rel)
            dst_path = fetched_dir / src_path.name
            final_dst, sha = copy_with_verify(src_path, dst_path, allow_collision_rename=True)
            copied.append({"relative_path": rel, "destination": str(final_dst), "sha256": sha})
        except Exception as exc:
            errors.append({"relative_path": rel, "error": str(exc)})

    return {
        "fetched_dir": str(fetched_dir),
        "copied_count": len(copied),
        "error_count": len(errors),
        "copied": copied,
        "errors": errors,
    }


@app.post("/api/transfer-external")
def transfer_to_external(req: TransferExternalRequest):
    src_root = _resolve_dir(req.source_archive_dir, DEFAULT_ARCHIVE_DIR).resolve()
    dst_root = Path(req.external_dest_dir).expanduser().resolve()

    if not src_root.exists() or not src_root.is_dir():
        raise HTTPException(status_code=404, detail=f"Local archive not found: {src_root}")
    if src_root == dst_root:
        raise HTTPException(status_code=400, detail="Destination must be different from local archive")

    dst_root.mkdir(parents=True, exist_ok=True)

    total_files = 0
    verified_files = 0
    failed_files = []

    for root, _, filenames in os.walk(src_root):
        rel_dir = Path(root).relative_to(src_root)
        for fname in filenames:
            src_file = Path(root) / fname
            dst_file = dst_root / rel_dir / fname
            total_files += 1
            try:
                copy_with_verify(src_file, dst_file, allow_collision_rename=False)
                verified_files += 1
            except Exception as exc:
                failed_files.append({"file": str(rel_dir / fname), "error": str(exc)})

    return {
        "source_archive_dir": str(src_root),
        "external_dest_dir": str(dst_root),
        "total_files": total_files,
        "verified_files": verified_files,
        "failed_count": len(failed_files),
        "failed_files": failed_files,
        "verified_ok": total_files > 0 and len(failed_files) == 0,
    }


@app.post("/api/cleanup-local")
def cleanup_local_archive(req: CleanupLocalRequest):
    local_root = Path(req.local_archive_dir).expanduser().resolve()
    ext_root = Path(req.external_dest_dir).expanduser().resolve()

    if not local_root.exists():
        raise HTTPException(status_code=404, detail="Local archive folder does not exist")
    if not ext_root.exists() or not (ext_root / ".media_kb").exists():
        raise HTTPException(
            status_code=400,
            detail="External archive verification failed (.media_kb not found at destination). Refusing to clean up local copy.",
        )

    send2trash(str(local_root))
    return {
        "cleaned_up": str(local_root),
        "method": "Moved safely to macOS Trash",
    }
