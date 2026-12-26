from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

import chromadb

from ai_service import embed_text, ensure_embed_model

COLLECTION_NAME = "media_archive"


def get_kb_dir(archive_root: Path) -> Path:
    return archive_root / ".media_kb"


def get_kb_stats(archive_root: Path) -> dict:
    kb_dir = get_kb_dir(archive_root)
    if not kb_dir.exists():
        return {"exists": False, "count": 0, "kb_dir": str(kb_dir)}
    try:
        client = chromadb.PersistentClient(path=str(kb_dir))
        col = client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        return {"exists": True, "count": col.count(), "kb_dir": str(kb_dir)}
    except Exception as exc:
        return {"exists": True, "count": 0, "kb_dir": str(kb_dir), "error": str(exc)}


def upsert_media_items(archive_root: Path, items: List[dict]) -> dict:
    if not items:
        return {"indexed": 0, "errors": []}

    ok, msg = ensure_embed_model()
    if not ok:
        return {"indexed": 0, "errors": [msg]}

    kb_dir = get_kb_dir(archive_root)
    kb_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(kb_dir))
    col = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    indexed = 0
    errors = []
    for item in items:
        try:
            rel_path = item["relative_path"]
            tags_list = item.get("tags") or []
            tags_str = ", ".join(tags_list)
            doc_text = (
                f"Date: {item['date']} | Type: {item['media_type']} | "
                f"Tags: {tags_str} | Filename: {item['filename']} | "
                f"Description: {item['description']}"
            )
            vec = embed_text(doc_text)
            col.upsert(
                ids=[rel_path],
                embeddings=[vec],
                documents=[doc_text],
                metadatas=[
                    {
                        "relative_path": rel_path,
                        "filename": item["filename"],
                        "date": item["date"],
                        "year": item["year"],
                        "month": item["month"],
                        "media_type": item["media_type"],
                        "tags": tags_str,
                        "description": item["description"],
                        "quality_score": float(item["quality_score"]),
                        "sha256": item["sha256"],
                    }
                ],
            )
            indexed += 1
        except Exception as exc:
            errors.append(f"{item.get('filename', '?')}: {exc}")

    return {"indexed": indexed, "errors": errors}


def _parse_query_intent(query: str, default_k: int = 10) -> dict:
    q = query.lower()
    top_k = default_k
    m = re.search(r"\b(?:top|best|first)\s+(\d{1,2})\b", q)
    if m:
        top_k = max(1, min(50, int(m.group(1))))

    wants_photo = bool(re.search(r"\b(?:photo|photos|picture|pictures|image|images|pic|pics)\b", q))
    wants_video = bool(re.search(r"\b(?:video|videos|clip|clips|movie|movies|footage)\b", q))

    media_filter: Optional[str] = None
    if wants_photo and not wants_video:
        media_filter = "Photo"
    elif wants_video and not wants_photo:
        media_filter = "Video"

    quality_boost = bool(re.search(r"\b(?:best|top|highest|sharp|sharpest|quality|favorite|favourite)\b", q))
    return {
        "top_k": top_k,
        "media_filter": media_filter,
        "quality_boost": quality_boost,
    }


def search_media(archive_root: Path, query: str, top_k: Optional[int] = None) -> dict:
    kb_dir = get_kb_dir(archive_root)
    if not kb_dir.exists():
        return {"results": [], "error": f"No knowledge base (.media_kb) found at {archive_root}"}

    ok, msg = ensure_embed_model()
    if not ok:
        return {"results": [], "error": msg}

    client = chromadb.PersistentClient(path=str(kb_dir))
    col = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )
    total_count = col.count()
    if total_count == 0:
        return {"results": [], "error": None}

    intent = _parse_query_intent(query, default_k=top_k or 10)
    k = top_k if top_k is not None else intent["top_k"]

    query_vec = embed_text(query)
    where_clause: Optional[Dict[str, str]] = (
        {"media_type": intent["media_filter"]} if intent["media_filter"] else None
    )

    fetch_n = min(total_count, max(k * 3, 20))
    res = col.query(
        query_embeddings=[query_vec],
        n_results=fetch_n,
        where=where_clause,
        include=["metadatas", "distances", "documents"],
    )

    metadatas = (res.get("metadatas") or [[]])[0]
    distances = (res.get("distances") or [[]])[0]

    ranked = []
    for meta, dist in zip(metadatas, distances):
        # Cosine distance in [0, 2]; similarity in [0, 1]
        similarity = max(0.0, min(1.0, 1.0 - float(dist)))
        q_score = float(meta.get("quality_score", 5.0))
        q_norm = max(0.0, min(1.0, q_score / 10.0))

        if intent["quality_boost"]:
            combined = 0.55 * similarity + 0.45 * q_norm
        else:
            combined = 0.72 * similarity + 0.28 * q_norm

        rel_path = meta["relative_path"]
        full_path = archive_root / rel_path
        ranked.append(
            {
                "relative_path": rel_path,
                "full_path": str(full_path),
                "exists": full_path.exists(),
                "filename": meta.get("filename", Path(rel_path).name),
                "date": meta.get("date", ""),
                "year": meta.get("year", ""),
                "month": meta.get("month", ""),
                "media_type": meta.get("media_type", "Photo"),
                "tags": meta.get("tags", ""),
                "description": meta.get("description", ""),
                "quality_score": int(round(q_score)),
                "similarity": round(similarity, 3),
                "combined_score": round(combined, 3),
            }
        )

    ranked.sort(key=lambda x: x["combined_score"], reverse=True)
    return {"results": ranked[:k], "error": None, "intent": intent}
