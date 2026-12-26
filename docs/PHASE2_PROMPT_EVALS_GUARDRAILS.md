# Phase 2: Reusable Prompt, Evals & Guardrails Blueprint

Use this phase-wise prompt and verification suite if you ever rebuild or run a large local media organization pipeline again. It encodes every lesson learned so none of the 5 failures we hit can repeat.

---

## Reusable Master Prompt

> Build a local-first Python web app (FastAPI) that organizes mixed photos and videos using local Ollama (`moondream` for vision, `nomic-embed-text` for embeddings) and ChromaDB, enforcing the following phases, guardrails, and evals:
>
> 1. **Pre-Flight & Filesystem Guardrail:** Verify `ffmpeg` (or `imageio-ffmpeg`), Ollama models, and target drive filesystem (`ExFAT`/`APFS`). Use `shutil.copyfile` + best-effort `copystat` so ExFAT external drives never fail with `Errno 22`. Build/rebuild SQLite/ChromaDB databases on local APFS temp storage before copying to ExFAT.
> 2. **Scale-Aware Batching:** Count source files first. If >100 items, decouple fast parallel SHA-256 + perceptual hash (`imagehash`) deduplication from VLM inference, persist a `dedup_manifest.json`, and process AI tagging in resumable **batches of 500** with lightweight DOM controls (`<datalist>`).
> 3. **Mandatory Dry-Run & Safe Trash:** Never copy, move, or delete any file until the user reviews the Dry-Run Preview / Duplicate Review and clicks an explicit confirmation button. Use `send2trash` (macOS Trash) for duplicate removal and log every removal.
> 4. **Strict Folder Hierarchy & Root-Write Lock:** Route every file strictly to `<Archive_Root>/<YYYY>/<Mon>/<Photos|Screenshots|Videos>/<YYYY-MM-DD>_<Tags>_<Subject>.<ext>`, where `<Mon>` is 3-letter (`Jan`..`Dec`). Enforce `assert_valid_archive_target()` before every write—refusing any flat write into `<Archive_Root>` root.
> 5. **Human-in-the-Loop Tagging:** Load a customizable Master Tag Library. Flag low-confidence or unidentified-people items as **Needs Your Input / Unsure** with the AI's best guess and reason. Never emit numeric-only filenames like `1-0-0`.
> 6. **Portable KB & Final Reconciliation:** Store `.media_kb` inside `<Archive_Root>` using relative paths and `quality_score` (1–10). After all batches finish, run a full SHA-256 reconciliation check between Source and Target until `MISSING == 0`.

---

## Phase-Wise Guardrails

| Phase | Guardrail | What It Prevents |
| :--- | :--- | :--- |
| **Phase 0: Environment** | `shutil.copyfile` + `try/except OSError` around `copystat` | `Errno 22: Invalid argument` on ExFAT external drives |
| **Phase 0: Database** | Build ChromaDB SQLite on local APFS, then copy to external drive | `attempt to write a readonly database` on ExFAT/USB drives |
| **Phase 1: Scale** | Hard cap of `500` items per UI scan batch + persisted `dedup_manifest.json` | Browser tab freeze and lost progress on 10,000+ item libraries |
| **Phase 2: Safety** | Mandatory Dry-Run Preview + `send2trash` only after explicit click | Accidental permanent deletion of photos or videos |
| **Phase 3: Routing** | `assert_valid_archive_target()` checks `len(rel.parts) == 4`, valid `YYYY`, `Mon` in `Jan..Dec`, `Category` in `Photos|Screenshots|Videos` | Files landing flat in `<Archive_Root>` or wrong folder depth |
| **Phase 4: Naming** | `_is_numeric_garbage()` check + fallback to description words | Numeric-only filenames like `1-0-0.jpg` |
| **Phase 5: Integrity** | `copy_with_verify()` compares `sha256(src) == sha256(dst)` on every copy | Silent USB transfer corruption |

---

## Automated Evals (Run Before Calling Any Batch "Done")

### Eval 1: Pre-Copy Path Guardrail Unit Check
- **Pass criteria:** Calling `assert_valid_archive_target(root, root / "photo.jpg")` raises `ValueError`; calling `assert_valid_archive_target(root, root / "2026/Nov/Photos/2026-11-14_TMTC_Team.jpg")` succeeds.

### Eval 2: Zero Loose Files & Depth Check
- **Command:** Walk `<Archive_Root>` (excluding `.media_kb`).
- **Pass criteria:**
  - `LOOSE_IN_ROOT == 0`
  - `INVALID_DEPTH_PATHS == 0` (every media file has relative path depth `4`: `YYYY/Mon/Category/Filename`).

### Eval 3: Source-to-Target SHA-256 Reconciliation
- **Command:** Compute SHA-256 of every file in `<Source>` and `<Archive_Root>`.
- **Pass criteria:**
  - `MISSING_FROM_TARGET == 0` (100% of unique source files exist in target with matching SHA-256).

### Eval 4: Portable Knowledge Base Sync
- **Command:** Query ChromaDB `.media_kb` count and test a sample search (`"family"`).
- **Pass criteria:**
  - `KB_COUNT >= UNIQUE_TARGET_FILES`
  - Search returns valid `relative_path` values that exist on disk under `<Archive_Root>`.
