# Our Photo & Video Rescue Story (Plain English Guide)

Imagine you have **16,904 family photos and videos** dumped into one giant digital shoebox. Some are precious memories, some are accidental duplicates, some are screenshots of tickets, and nothing has a clear label.

This is the story of how we organized every single one safely onto an external hard drive—without losing a single memory—and what we learned from the bumps along the way.

---

## What We Achieved at the End
- **Started with:** `16,904` mixed photos and videos (`14,224` photos + `2,680` videos) in one messy folder.
- **Duplicates safely caught:** `1,902` exact or near-identical copies were found and moved to the **macOS Trash** (never permanently erased, so nothing could be lost by mistake).
- **Safely organized & verified:** **`14,999 / 14,999` (100%)** of your unique files were copied onto your external hard drive (`/Volumes/Elements/Media_Archive`), each verified with a digital fingerprint (SHA-256) so we know not a single bit was corrupted.
- **Clean folder shelves:** Every file now lives in **`Year → Month → Photos / Screenshots / Videos`** (for example, `2025/Mar/Photos/` or `2025/Mar/Videos/`).
- **Searchable memory brain:** A portable search index (`.media_kb`) lives *inside* the external drive itself, with **`15,020`** indexed entries, so you can ask for *"top 5 best family photos"* or *"Durga Puja 2024"* anytime.

---

## Every Step We Took (Simple Walkthrough)

### Step 1: Practice on a Small Box First (20 & 50 Items)
Instead of risking thousands of family memories at once, we created a small practice folder (`test_photos`) and tested with 20 and then 50 files first. We built a **"Dry-Run Preview"** rule: *look at the plan on screen first; never copy or delete anything until a human clicks Confirm.*

### Step 2: Catch Twin & Burst Photos Before Copying
Phones often create identical copies or rapid-fire burst shots. Before copying anything, our tool checked:
1. **Exact twins:** Files that are 100% identical byte-for-byte.
2. **Near-twins:** Photos that look almost identical to the eye.
It placed the **Original** and the **Duplicate** side by side so you could double-check, rescue any photo with **"Keep Anyway"**, and safely send confirmed duplicates to the **Trash**.

### Step 3: Let a Local AI Helper Read & Label (100% Private)
We used a small AI model (`moondream`) running **locally on your own Mac** (nothing was ever uploaded to the internet).
- For photos, it looked at the picture.
- For videos, it grabbed **3 snapshots** (beginning, middle, end) to see what the video was about.
- It matched your **27 personal tags** (like `Kolkata`, `Piyush`, `Durga Puja 2024`, `TMTC`, `Bluemint`).
- **Ask When Unsure:** Whenever the AI saw people it couldn't name or wasn't sure, it raised a yellow **"Needs Your Input / Unsure"** flag so you could pick the right names before copying.

### Step 4: Sort Into Clear, Permanent Shelves
Every approved file was renamed cleanly (e.g., `2025-03-14_Family_Kolkata.jpg`) and placed into:
`Year / 3-Letter Month / Photos | Screenshots | Videos`
(For example: `2026 / Nov / Photos`, `2026 / Nov / Screenshots`, `2026 / Nov / Videos`).

### Step 5: Build a Portable Search Brain on the External Drive
We stored a local search database (`.media_kb`) directly inside `/Volumes/Elements/Media_Archive`. Because it uses **relative paths** (like `2026/Nov/Photos/...` instead of a computer-specific path), you can unplug the drive, plug it into another Mac later, and search it without broken links.

---

## What Went Wrong & How We Fixed Every Mistake

Real projects always hit surprises. Here are the 5 problems we ran into and how we fixed each one:

1. **External Drive Metadata Error (`Errno 22` on ExFAT)**
   - **What happened:** When we first tried copying files to your `Elements` external drive, the copy failed because macOS tried to attach Mac-only file tags to a Windows-compatible (ExFAT) drive.
   - **How we fixed it:** We changed the copy step to copy the pure file data first (`copyfile`) and treat Mac-only metadata as optional. Every file copied cleanly after that.

2. **16,904 Files Would Freeze the Web Browser**
   - **What happened:** When you dropped your full phone library (`16,904` items), loading all of them into one web page at once would have frozen the browser and taken 10+ hours in one sitting.
   - **How we fixed it:** We separated duplicate checking from AI labeling, ran duplicate checking across all 16,904 files in the background first, and split the remaining unique files into manageable **batches of 500** with a lightweight dropdown.

3. **5,141 Files Landed Flat in the Main Folder**
   - **What happened:** During the first big batch, `5,141` files ended up sitting directly inside `/Volumes/Elements/Media_Archive` without `Year/Month` subfolders, and screenshots were mixed in with camera photos.
   - **How we fixed it:** We wrote a strict sorting rule (`YYYY / Mon / Photos | Screenshots | Videos`), added a **hard safety lock** in the code that refuses to write any file directly into the root folder, and automatically moved all `5,141` misplaced files into their proper Year/Month/Category shelves.

4. **Database Lock Error on the External Drive**
   - **What happened:** Rebuilding the `.media_kb` search database directly on the ExFAT external drive triggered a read-only SQLite lock error.
   - **How we fixed it:** We built the search database on the fast internal Mac drive first, then copied the finished `.media_kb` folder cleanly onto the external drive.

5. **6 Missed Files Caught by Our Final Check**
   - **What happened:** When we thought all batches were done, we ran a final fingerprint check comparing every file in `test_photos` against the external drive—and caught **6 files** out of `14,999` that hadn't made it over yet.
   - **How we fixed it:** We immediately processed, copied, verified, and indexed those last 6 files to reach **14,999 / 14,999 (100%)**.
