from __future__ import annotations

import base64
import io
import os
import re
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

import requests
from PIL import Image, ImageOps

from media_utils import extract_video_keyframes, sanitize_slug

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
VISION_MODEL = os.environ.get("OLLAMA_MODEL", "moondream")
EMBED_MODEL = os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text")

PEOPLE_HINTS = (
    "person",
    "people",
    "man",
    "woman",
    "boy",
    "girl",
    "child",
    "children",
    "kid",
    "kids",
    "family",
    "selfie",
    "portrait",
    "group",
    "couple",
    "baby",
    "son",
    "daughter",
    "friend",
)

IDENTITY_TAGS = {
    "papai",
    "piyush",
    "rik",
    "chiku",
    "parents",
    "parents-in-law",
    "parents with us",
    "rimpa",
    "rimpa & rik",
    "me & rimpa",
    "my photo",
    "my selfie",
    "fun with piyush",
    "fun with family",
}


def check_ollama_status() -> dict:
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=3)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
        has_vision = any(m == VISION_MODEL or m.startswith(f"{VISION_MODEL}:") for m in models)
        has_embed = any(m == EMBED_MODEL or m.startswith(f"{EMBED_MODEL}:") for m in models)
        return {
            "reachable": True,
            "has_moondream": has_vision,
            "has_embed": has_embed,
            "models": models,
            "error": None,
        }
    except Exception as exc:
        return {
            "reachable": False,
            "has_moondream": False,
            "has_embed": False,
            "models": [],
            "error": str(exc),
        }


def ensure_embed_model() -> Tuple[bool, str]:
    status = check_ollama_status()
    if not status["reachable"]:
        return False, "Ollama is not reachable at http://localhost:11434"
    if status["has_embed"]:
        return True, f"{EMBED_MODEL} is ready"
    try:
        proc = subprocess.run(
            ["ollama", "pull", EMBED_MODEL],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=300,
        )
        if proc.returncode == 0:
            return True, f"Pulled {EMBED_MODEL}"
        return False, proc.stderr or proc.stdout or "Failed to pull model"
    except Exception as exc:
        return False, str(exc)


def _encode_image(path: Path, max_size: int = 640) -> str:
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_size, max_size))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _encode_video_storyboard(path: Path) -> Optional[str]:
    frames = extract_video_keyframes(path, num_frames=3)
    if not frames:
        return None
    thumb_w, thumb_h = 320, 240
    resized = []
    for f in frames:
        im = f.copy()
        im.thumbnail((thumb_w, thumb_h))
        canvas = Image.new("RGB", (thumb_w, thumb_h), (18, 24, 38))
        x = (thumb_w - im.width) // 2
        y = (thumb_h - im.height) // 2
        canvas.paste(im, (x, y))
        resized.append(canvas)

    gap = 6
    total_w = len(resized) * thumb_w + (len(resized) - 1) * gap
    board = Image.new("RGB", (total_w, thumb_h), (10, 14, 23))
    for i, tile in enumerate(resized):
        board.paste(tile, (i * (thumb_w + gap), 0))

    buf = io.BytesIO()
    board.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _is_numeric_garbage(text: str) -> bool:
    return bool(re.fullmatch(r"[\d\W_]+", (text or "").strip()))


def _match_tags(raw_tags: str, master_tags: List[str], description: str) -> List[str]:
    master_by_lower = {t.lower(): t for t in master_tags}
    matched: List[str] = []

    if raw_tags and raw_tags.lower() not in ("none", "n/a", "unsure", "unknown"):
        for part in re.split(r"[,;|]+", raw_tags):
            p = part.strip()
            if not p:
                continue
            if p.lower() in master_by_lower:
                canon = master_by_lower[p.lower()]
                if canon not in matched:
                    matched.append(canon)
            else:
                # Partial match against master tags
                for m_low, m_canon in master_by_lower.items():
                    if m_low in p.lower() and m_canon not in matched:
                        matched.append(m_canon)

    # Also check if description explicitly mentions any tag
    desc_low = (description or "").lower()
    for m_low, m_canon in master_by_lower.items():
        if re.search(rf"\b{re.escape(m_low)}\b", desc_low) and m_canon not in matched:
            matched.append(m_canon)

    return matched


def _parse_moondream_response(raw: str, fallback_stem: str, master_tags: List[str]) -> dict:
    raw_tags = ""
    subject = ""
    description = ""
    quality = 7
    confidence = "High"
    reason = ""

    tags_m = re.search(r"TAGS\s*:\s*(.+)", raw, re.IGNORECASE)
    subj_m = re.search(r"SUBJECT\s*:\s*(.+)", raw, re.IGNORECASE)
    desc_m = re.search(
        r"DESCRIPTION\s*:\s*(.+?)(?=\n(?:QUALITY|CONFIDENCE|REASON)\s*:|$)",
        raw,
        re.IGNORECASE | re.DOTALL,
    )
    qual_m = re.search(r"QUALITY\s*:\s*(\d{1,2})", raw, re.IGNORECASE)
    conf_m = re.search(r"CONFIDENCE\s*:\s*(High|Low|Medium|Unsure)", raw, re.IGNORECASE)
    reason_m = re.search(r"REASON\s*:\s*(.+)", raw, re.IGNORECASE)

    if tags_m:
        raw_tags = tags_m.group(1).strip()
    if subj_m:
        subject = subj_m.group(1).strip()
    if desc_m:
        description = re.sub(r"\s+", " ", desc_m.group(1)).strip()
    if qual_m:
        try:
            quality = max(1, min(10, int(qual_m.group(1))))
        except ValueError:
            quality = 7
    if conf_m:
        confidence = conf_m.group(1).strip().title()
    if reason_m:
        r_val = reason_m.group(1).strip()
        if r_val.lower() not in ("none", "n/a", "-"):
            reason = r_val

    if not description:
        description = re.sub(r"\s+", " ", raw).strip() or f"Media file {fallback_stem}"

    # Ensure subject is human-readable and never numeric codes like 1-0-0
    if not subject or _is_numeric_garbage(subject):
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9]*", description)][:5]
        subject = " ".join(words) if words else "Media-Moment"

    subject_slug = sanitize_slug(subject, fallback="Media-Moment")
    if _is_numeric_garbage(subject_slug):
        subject_slug = "Media-Moment"

    assigned_tags = _match_tags(raw_tags, master_tags, description)

    # Confusion detection: low confidence, no tags matched, or people detected without identity tag
    desc_low = description.lower()
    has_people = any(re.search(rf"\b{w}\b", desc_low) for w in PEOPLE_HINTS)
    has_identity_tag = any(t.lower() in IDENTITY_TAGS for t in assigned_tags)

    needs_input = False
    confusion_reasons: List[str] = []

    if confidence in ("Low", "Unsure"):
        needs_input = True
        confusion_reasons.append(reason or "AI reported low confidence on scene/tags")
    if not assigned_tags:
        needs_input = True
        confusion_reasons.append("No confident tag matched from your Master Tag Library")
    if has_people and not has_identity_tag:
        needs_input = True
        confusion_reasons.append(
            "People detected — AI cannot tell who is in this photo/video (pick names like Papai, Piyush, Rik, Rimpa, Parents)"
        )

    return {
        "tags": assigned_tags,
        "subject_slug": subject_slug,
        "description": description[:500],
        "quality_score": quality,
        "needs_input": needs_input,
        "confusion_reason": " • ".join(dict.fromkeys(confusion_reasons)) if confusion_reasons else None,
        "ai_best_guess": ", ".join(assigned_tags) if assigned_tags else subject_slug.replace("-", " "),
    }


def analyze_media_with_moondream(path: Path, media_type: str, master_tags: List[str]) -> dict:
    if media_type == "Video":
        image_b64 = _encode_video_storyboard(path)
        context_note = "These 3 side-by-side frames are from a video."
    else:
        try:
            image_b64 = _encode_image(path)
        except Exception as exc:
            return {
                "tags": [],
                "subject_slug": "Unreadable-Image",
                "description": f"Could not decode image: {exc}",
                "quality_score": 5,
                "needs_input": True,
                "confusion_reason": f"Image decode issue: {exc}",
                "ai_best_guess": "Unreadable Image",
                "warning": str(exc),
            }
        context_note = "Look at this photo."

    if not image_b64:
        return {
            "tags": [],
            "subject_slug": "Video-Clip",
            "description": f"Video file {path.name}",
            "quality_score": 6,
            "needs_input": True,
            "confusion_reason": "Could not extract video keyframes for AI inspection",
            "ai_best_guess": "Video Clip",
            "warning": "Could not extract video keyframes",
        }

    tags_str = ", ".join(master_tags)
    prompt = (
        f"{context_note}\n"
        f"Available tags: {tags_str}\n"
        "Reply in exactly these 6 lines:\n"
        "TAGS: <comma-separated matching tags from the list above, or None if unsure>\n"
        "SUBJECT: <3 to 5 words describing the scene or activity, using words not numbers>\n"
        "DESCRIPTION: <1 to 2 clear sentences describing people, setting, objects, and activity>\n"
        "QUALITY: <integer 1 to 10 rating sharpness, lighting, and framing>\n"
        "CONFIDENCE: <High or Low>\n"
        "REASON: <if Low confidence or unsure who/where this is, explain briefly; otherwise None>"
    )

    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={
                "model": VISION_MODEL,
                "prompt": prompt,
                "images": [image_b64],
                "stream": False,
                "options": {"temperature": 0.1},
            },
            timeout=120,
        )
        resp.raise_for_status()
        raw = (resp.json().get("response") or "").strip()
        parsed = _parse_moondream_response(raw, path.stem, master_tags)
        parsed["warning"] = None
        return parsed
    except requests.RequestException as exc:
        return {
            "tags": [],
            "subject_slug": "Media-Moment",
            "description": f"{media_type} file {path.name}",
            "quality_score": 5,
            "needs_input": True,
            "confusion_reason": f"Ollama error: {exc}",
            "ai_best_guess": "Media Moment",
            "warning": f"Ollama error: {exc}",
        }
    except Exception as exc:
        return {
            "tags": [],
            "subject_slug": "Media-Moment",
            "description": f"{media_type} file {path.name}",
            "quality_score": 5,
            "needs_input": True,
            "confusion_reason": str(exc),
            "ai_best_guess": "Media Moment",
            "warning": str(exc),
        }


def embed_text(text: str) -> List[float]:
    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/embed",
            json={"model": EMBED_MODEL, "input": text},
            timeout=30,
        )
        if resp.status_code == 200:
            data = resp.json()
            embeddings = data.get("embeddings")
            if embeddings and isinstance(embeddings, list):
                return embeddings[0]
    except Exception:
        pass

    resp = requests.post(
        f"{OLLAMA_URL}/api/embeddings",
        json={"model": EMBED_MODEL, "prompt": text},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]
