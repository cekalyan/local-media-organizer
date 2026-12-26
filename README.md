# Local Media Organizer & Portable Knowledge Base

A privacy-first, local Python web application (FastAPI + Ollama + ChromaDB) that deduplicates, renames, organizes, and indexes large personal photo and video libraries onto external storage with **100% SHA-256 verification**.

## Key Features
- **Scale-Ready Deduplication:** Fast parallel SHA-256 exact match + `imagehash` perceptual burst detection across 16,000+ items, with paginated side-by-side **Duplicate Review** and safe removal via macOS Trash (`send2trash`).
- **Local AI Tagging & Video Support:** Uses local Ollama `moondream` (extracting 3 keyframes per video via FFmpeg) and a customizable **Master Tag Library** to generate searchable filenames (`YYYY-MM-DD_<Tags>_<Subject>.<ext>`).
- **Human-in-the-Loop ("Needs Your Input / Unsure"):** Flags low-confidence scenes or unidentified people in the mandatory **Dry-Run Preview** before any file is copied.
- **Strict Folder Hierarchy + Root-Write Guard:** Enforces `<Archive_Root>/<YYYY>/<Mon>/<Photos|Screenshots|Videos>/<Filename>` with a hard path assertion (`assert_valid_archive_target`) that blocks flat writes.
- **Portable Vector Knowledge Base (`.media_kb`):** Stores a ChromaDB index using `nomic-embed-text` and **relative paths** inside `<Archive_Root>/.media_kb/` so the drive can be searched anytime in the **Ask & Fetch** tab.
- **ExFAT-Safe Verified Transfers:** Uses `shutil.copyfile` + best-effort `copystat` and per-file SHA-256 verification.

## Architecture
- [app.py](app.py) — FastAPI server, SSE batch-of-500 streaming, archive copy, Ask & Fetch, and external transfer endpoints.
- [media_utils.py](media_utils.py) — EXIF/video date extraction, screenshot detection, SHA-256/pHash deduplication, and `assert_valid_archive_target` guard.
- [ai_service.py](ai_service.py) — Local Ollama `moondream` vision analysis (photos + 3-frame video storyboards) and `nomic-embed-text` embeddings.
- [kb_service.py](kb_service.py) — Portable ChromaDB vector store and natural-language + quality-ranked search.
- [tags_service.py](tags_service.py) — Customizable Master Tag Library persistence.
- [dedup_runner.py](dedup_runner.py) & [sync_remaining_manifest.py](sync_remaining_manifest.py) — Parallel batch deduplication and SHA-256 reconciliation scripts.
- [reorganize_archive.py](reorganize_archive.py) — Archive reorganization and `.media_kb` rebuild utility.
- [static/index.html](static/index.html) — Multi-tab browser UI (Dry-Run Preview, Duplicate Review, Ask & Fetch, External Drive Transfer).

## Documentation
- [Phase 1: Plain-English Story & Lessons Learned](docs/PHASE1_PLAIN_ENGLISH_STORY.md)
- [Phase 2: Reusable Prompt, Evals & Guardrails](docs/PHASE2_PROMPT_EVALS_GUARDRAILS.md)

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
ollama pull moondream
ollama pull nomic-embed-text
uvicorn app:app --host 127.0.0.1 --port 8765
```
Then open `http://127.0.0.1:8765` in your browser.
