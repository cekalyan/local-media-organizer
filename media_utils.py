from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import imagehash
import imageio_ffmpeg
from PIL import ExifTags, Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".heic",
    ".heif",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
    ".gif",
}

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".webm",
    ".3gp",
    ".mts",
    ".wmv",
}

ALL_MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

MONTH_NAMES = {
    "01": "Jan",
    "02": "Feb",
    "03": "Mar",
    "04": "Apr",
    "05": "May",
    "06": "Jun",
    "07": "Jul",
    "08": "Aug",
    "09": "Sep",
    "10": "Oct",
    "11": "Nov",
    "12": "Dec",
}

VALID_MONTHS = set(MONTH_NAMES.values()) | {"Unknown"}
VALID_CATEGORIES = {"Photos", "Screenshots", "Videos"}

SCREENSHOT_NAME_RE = re.compile(
    r"(screenshot|screen[\s_-]?shot|screencapture|rp_?replay)",
    re.IGNORECASE,
)

COMMON_SCREEN_DIMS = {
    (1170, 2532), (2532, 1170),
    (1179, 2556), (2556, 1179),
    (1290, 2796), (2796, 1290),
    (1284, 2778), (2778, 1284),
    (1125, 2436), (2436, 1125),
    (1242, 2688), (2688, 1242),
    (828, 1792), (1792, 828),
    (750, 1334), (1334, 750),
    (1080, 1920), (1920, 1080),
    (1440, 3200), (3200, 1440),
    (2560, 1600), (2880, 1800),
    (3024, 1964), (3456, 2234),
}

DATE_FILENAME_RE = re.compile(
    r"(?<!\d)(199\d|20[0-3]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)"
)

PHASH_THRESHOLD = 6


def get_ffmpeg_exe() -> str:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def get_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return "Video"
    return "Photo"


def list_media_files(folder: Path, limit: Optional[int] = None) -> List[Path]:
    if not folder.exists() or not folder.is_dir():
        return []
    files = [
        p
        for p in sorted(folder.iterdir(), key=lambda x: x.name.lower())
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in ALL_MEDIA_EXTENSIONS
    ]
    if limit is not None and limit > 0:
        return files[:limit]
    return files


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def sanitize_folder_part(value: str, fallback: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", (value or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:60] if cleaned else fallback


def sanitize_slug(value: str, fallback: str = "Media-Item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\s\-_]+", " ", (value or "").strip())
    words = [w for w in re.split(r"[\s_\-]+", cleaned) if w]
    if not words:
        return fallback
    slug = "-".join(words[:7])
    return slug[:60]


def format_month_folder(month_num: str) -> str:
    m = month_num.zfill(2)
    return MONTH_NAMES.get(m, "Unknown")


def detect_media_category(path: Path, media_type: str) -> str:
    """Routes every file strictly into Photos, Screenshots, or Videos."""
    if media_type == "Video":
        return "Videos"
    if SCREENSHOT_NAME_RE.search(path.name):
        return "Screenshots"
    if path.suffix.lower() == ".png":
        try:
            with Image.open(path) as img:
                exif = img.getexif()
                has_camera = bool(exif and (271 in exif or 272 in exif))  # Make / Model
                software = str(exif.get(305, "")) if exif else ""
                if "screenshot" in software.lower():
                    return "Screenshots"
                if not has_camera and (img.width, img.height) in COMMON_SCREEN_DIMS:
                    return "Screenshots"
        except Exception:
            pass
    return "Photos"


def assert_valid_archive_target(archive_root: Path, target_path: Path) -> None:
    """Hard guard: refuses to write any media file directly into archive_root or outside YYYY/Mon/Category."""
    rel = target_path.resolve().relative_to(archive_root.resolve())
    parts = rel.parts
    if len(parts) != 4:
        raise ValueError(
            f"Refusing flat/invalid archive path '{rel}'. Must be <YYYY>/<Mon>/<Photos|Screenshots|Videos>/<filename>."
        )
    year_part, month_part, cat_part, _ = parts
    if not (re.fullmatch(r"\d{4}", year_part) or year_part == "Unknown"):
        raise ValueError(f"Invalid year folder '{year_part}' in '{rel}'")
    if month_part not in VALID_MONTHS:
        raise ValueError(f"Invalid month folder '{month_part}' in '{rel}'")
    if cat_part not in VALID_CATEGORIES:
        raise ValueError(f"Invalid category folder '{cat_part}' in '{rel}'")


def resolve_collision(target_path: Path) -> Path:
    if not target_path.exists():
        return target_path
    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_dup{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def copy_with_verify(src: Path, dst: Path, allow_collision_rename: bool = True) -> Tuple[Path, str]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    final_dst = resolve_collision(dst) if allow_collision_rename else dst
    src_hash = compute_sha256(src)
    shutil.copyfile(src, final_dst)
    try:
        shutil.copystat(src, final_dst)
    except OSError:
        pass
    dst_hash = compute_sha256(final_dst)
    if src_hash != dst_hash:
        try:
            final_dst.unlink()
        except Exception:
            pass
        raise IOError(f"SHA-256 verification failed for {src.name}")
    return final_dst, dst_hash


def extract_exif_date(img: Image.Image) -> Optional[datetime]:
    try:
        exif = img.getexif()
        if not exif:
            return None
        candidates = []
        if hasattr(exif, "get_ifd"):
            try:
                exif_ifd = exif.get_ifd(0x8769)
                for tag_id in (36867, 36868, 306):
                    if tag_id in exif_ifd:
                        candidates.append(exif_ifd[tag_id])
            except Exception:
                pass
        for tag_id in (36867, 36868, 306):
            if tag_id in exif:
                candidates.append(exif[tag_id])
        tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
        for name in ("DateTimeOriginal", "DateTimeDigitized", "DateTime"):
            if name in tag_map:
                candidates.append(tag_map[name])
        for raw in candidates:
            if not raw:
                continue
            text = str(raw).strip()
            for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
                try:
                    return datetime.strptime(text[:19], fmt)
                except ValueError:
                    continue
    except Exception:
        return None
    return None


def probe_video_metadata(path: Path) -> dict:
    """Uses ffmpeg -i stderr output to get duration, resolution, and creation_time."""
    ffmpeg = get_ffmpeg_exe()
    info = {"duration": 0.0, "resolution": "Unknown", "creation_time": None}
    try:
        proc = subprocess.run(
            [ffmpeg, "-i", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        stderr = proc.stderr or ""

        dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
        if dur_match:
            h, m, s = dur_match.groups()
            info["duration"] = int(h) * 3600 + int(m) * 60 + float(s)

        res_match = re.search(r"Video:.*?(\d{2,5}x\d{2,5})", stderr)
        if res_match:
            info["resolution"] = res_match.group(1)

        ct_match = re.search(r"creation_time\s*:\s*(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2})", stderr)
        if ct_match:
            raw_dt = ct_match.group(1).replace("T", " ")
            try:
                info["creation_time"] = datetime.strptime(raw_dt, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
    except Exception:
        pass
    return info


def extract_video_keyframes(path: Path, num_frames: int = 3) -> List[Image.Image]:
    ffmpeg = get_ffmpeg_exe()
    meta = probe_video_metadata(path)
    duration = meta.get("duration", 0.0)

    if duration > 1.0:
        fractions = [0.15, 0.50, 0.85] if num_frames == 3 else [i / (num_frames + 1) for i in range(1, num_frames + 1)]
        timestamps = [max(0.1, duration * f) for f in fractions]
    else:
        timestamps = [0.0]

    frames: List[Image.Image] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, ts in enumerate(timestamps):
            out_file = Path(tmpdir) / f"frame_{idx}.jpg"
            try:
                subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-ss",
                        f"{ts:.2f}",
                        "-i",
                        str(path),
                        "-frames:v",
                        "1",
                        "-q:v",
                        "3",
                        str(out_file),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=20,
                )
                if out_file.exists() and out_file.stat().st_size > 0:
                    with Image.open(out_file) as im:
                        frames.append(im.convert("RGB").copy())
            except Exception:
                continue
    return frames


def extract_date_info(path: Path, media_type: str, video_meta: Optional[dict] = None) -> dict:
    # 1. EXIF or Video creation_time
    if media_type == "Photo":
        try:
            with Image.open(path) as img:
                dt = extract_exif_date(img)
                if dt:
                    return {
                        "year": str(dt.year),
                        "month": format_month_folder(dt.strftime("%m")),
                        "date": dt.strftime("%Y-%m-%d"),
                        "date_source": "EXIF",
                    }
        except Exception:
            pass
    else:
        meta = video_meta if video_meta is not None else probe_video_metadata(path)
        dt = meta.get("creation_time")
        if dt:
            return {
                "year": str(dt.year),
                "month": format_month_folder(dt.strftime("%m")),
                "date": dt.strftime("%Y-%m-%d"),
                "date_source": "Video Metadata",
            }

    # 2. Filename pattern
    match = DATE_FILENAME_RE.search(path.name)
    if match:
        y, m, d = match.groups()
        return {
            "year": y,
            "month": format_month_folder(m),
            "date": f"{y}-{m}-{d}",
            "date_source": "Filename",
        }

    # 3. File modified time
    mtime = datetime.fromtimestamp(path.stat().st_mtime)
    return {
        "year": str(mtime.year),
        "month": format_month_folder(mtime.strftime("%m")),
        "date": mtime.strftime("%Y-%m-%d"),
        "date_source": "File Modified",
    }


def make_thumbnail_bytes(path: Path, media_type: str, size: int = 180) -> bytes:
    if media_type == "Photo":
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((size, size))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            return buf.getvalue()
    else:
        frames = extract_video_keyframes(path, num_frames=1)
        if frames:
            im = frames[0]
            im.thumbnail((size, size))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=80)
            return buf.getvalue()
        # Blank fallback if ffmpeg fails
        im = Image.new("RGB", (size, size), color=(30, 41, 59))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80)
        return buf.getvalue()


def inspect_file_for_dedup(path: Path) -> dict:
    media_type = get_media_type(path)
    size_bytes = path.stat().st_size
    sha256 = compute_sha256(path)
    resolution = "Unknown"
    phash_obj = None
    video_meta = None

    if media_type == "Photo":
        try:
            with Image.open(path) as img:
                img_t = ImageOps.exif_transpose(img)
                resolution = f"{img_t.width}x{img_t.height}"
                phash_obj = imagehash.phash(img_t.convert("RGB"))
        except Exception:
            pass
    else:
        video_meta = probe_video_metadata(path)
        resolution = video_meta.get("resolution", "Unknown")

    return {
        "path": path,
        "filename": path.name,
        "media_type": media_type,
        "size_bytes": size_bytes,
        "size_human": format_size(size_bytes),
        "resolution": resolution,
        "sha256": sha256,
        "phash": phash_obj,
        "video_meta": video_meta,
    }


def list_archive_media_files(archive_root: Path) -> List[Path]:
    """Recursively lists media files in an existing archive, skipping .media_kb and hidden dirs."""
    if not archive_root.exists() or not archive_root.is_dir():
        return []
    found: List[Path] = []
    for root, dirs, filenames in os.walk(archive_root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fname in filenames:
            if fname.startswith("."):
                continue
            p = Path(root) / fname
            if p.suffix.lower() in ALL_MEDIA_EXTENSIONS:
                found.append(p)
    return found


def detect_duplicates(
    files: List[Path],
    archive_dirs: Optional[List[Path]] = None,
    phash_threshold: int = PHASH_THRESHOLD,
) -> Tuple[List[dict], List[dict]]:
    # 1. Index existing archive files (if any) so we catch duplicates against older sorted media
    archive_entries: List[dict] = []
    archive_sha: Dict[str, dict] = {}
    seen_archive_paths = set()

    for arch_dir in archive_dirs or []:
        if not arch_dir or not arch_dir.exists():
            continue
        for arch_file in list_archive_media_files(arch_dir):
            resolved = str(arch_file.resolve())
            if resolved in seen_archive_paths:
                continue
            seen_archive_paths.add(resolved)
            meta = inspect_file_for_dedup(arch_file)
            meta["source_origin"] = "Existing Archive"
            try:
                meta["display_location"] = str(arch_file.relative_to(arch_dir))
            except Exception:
                meta["display_location"] = str(arch_file)
            archive_entries.append(meta)
            archive_sha[meta["sha256"]] = meta

    # 2. Inspect current batch
    inspected = [inspect_file_for_dedup(p) for p in files]
    kept_originals: List[dict] = []
    flagged_duplicates: List[dict] = []
    seen_sha: Dict[str, dict] = {}

    for item in inspected:
        item["source_origin"] = "Current Batch"
        item["display_location"] = item["filename"]
        sha = item["sha256"]

        # Exact SHA-256 against existing archive first
        if sha in archive_sha:
            orig = archive_sha[sha]
            flagged_duplicates.append(
                {
                    "duplicate": _public_meta(item),
                    "original": _public_meta(orig),
                    "match_scope": "Existing Archive",
                    "reason": "Exact SHA-256 match (Existing Archive)",
                    "phash_distance": 0,
                }
            )
            continue

        # Exact SHA-256 against current batch
        if sha in seen_sha:
            orig = seen_sha[sha]
            flagged_duplicates.append(
                {
                    "duplicate": _public_meta(item),
                    "original": _public_meta(orig),
                    "match_scope": "Current Batch",
                    "reason": "Exact SHA-256 match (Current Batch)",
                    "phash_distance": 0,
                }
            )
            continue

        # Near-duplicate perceptual hash against existing archive photos first, then current batch
        matched_orig = None
        min_dist = None
        match_scope = "Current Batch"

        if item["media_type"] == "Photo" and item["phash"] is not None:
            for orig in archive_entries:
                if orig["media_type"] == "Photo" and orig["phash"] is not None:
                    dist = int(item["phash"] - orig["phash"])
                    if dist <= phash_threshold and (min_dist is None or dist < min_dist):
                        min_dist = dist
                        matched_orig = orig
                        match_scope = "Existing Archive"

            for orig in kept_originals:
                if orig["media_type"] == "Photo" and orig["phash"] is not None:
                    dist = int(item["phash"] - orig["phash"])
                    if dist <= phash_threshold and (min_dist is None or dist < min_dist):
                        min_dist = dist
                        matched_orig = orig
                        match_scope = "Current Batch"

        if matched_orig is not None:
            flagged_duplicates.append(
                {
                    "duplicate": _public_meta(item),
                    "original": _public_meta(matched_orig),
                    "match_scope": match_scope,
                    "reason": f"Near-duplicate / burst ({match_scope}, pHash diff: {min_dist})",
                    "phash_distance": min_dist,
                }
            )
            continue

        seen_sha[sha] = item
        kept_originals.append(item)

    return kept_originals, flagged_duplicates


def _public_meta(item: dict) -> dict:
    return {
        "filename": item["filename"],
        "full_path": str(item["path"]),
        "source_origin": item.get("source_origin", "Current Batch"),
        "display_location": item.get("display_location", item["filename"]),
        "media_type": item["media_type"],
        "size_bytes": item["size_bytes"],
        "size_human": item["size_human"],
        "resolution": item["resolution"],
        "sha256": item["sha256"],
    }
