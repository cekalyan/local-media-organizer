from __future__ import annotations

import json
from pathlib import Path
from typing import List

TAGS_FILE = Path(__file__).parent / "tags.json"

DEFAULT_TAGS: List[str] = [
    "Kolkata",
    "Bangalore",
    "Cricket",
    "School",
    "Certificate",
    "Road_Trip",
    "Fun with Piyush",
    "Fun with family",
    "Durga Puja 2022",
    "Durga Puja 2023",
    "Durga Puja 2024",
    "Durga Puja 2025",
    "Durga Puja 2026",
    "Papai",
    "Piyush",
    "Rik",
    "Chiku",
    "Parents",
    "Parents-in-law",
    "Parents with Us",
    "Rimpa",
    "Rimpa & Rik",
    "Me & Rimpa",
    "My photo",
    "My Selfie",
    "TMTC",
    "Bluemint",
]


def load_tags() -> List[str]:
    if not TAGS_FILE.exists():
        save_tags(DEFAULT_TAGS)
        return list(DEFAULT_TAGS)
    try:
        data = json.loads(TAGS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            cleaned = [str(t).strip() for t in data if str(t).strip()]
            return cleaned if cleaned else list(DEFAULT_TAGS)
    except Exception:
        pass
    return list(DEFAULT_TAGS)


def save_tags(tags: List[str]) -> List[str]:
    seen = set()
    unique: List[str] = []
    for t in tags:
        val = str(t).strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            unique.append(val)
    TAGS_FILE.write_text(json.dumps(unique, indent=2), encoding="utf-8")
    return unique
