# Fresh-Chat Instructions: Phase 2 — Maths Chapter 1 (`Relations and Functions`)

> **Updated for Budget & 720p Speed:** This file now delegates to the generic multi-chapter playbook **[`START_PHASE2_INSTRUCTIONS.md`](./START_PHASE2_INSTRUCTIONS.md)**, which applies across all 13 chapters (`ch01`–`ch13`) and all 4 mark bands at **720p (`1280×720`)** with **local zero-credit prep & rendering**.
>
> **How to run the remaining Chapter 1 batches (or any future chapter `ch02`–`ch13`):**
> 1. **Run locally (0 credits, ~3 sec):**
>    ```powershell
>    python Source\engine\prep_batch.py --chapter ch01 --marks 2 --out Output\PYQ\Maths\ch01_Relations_and_Functions\part2_2marks
>    ```
> 2. **Open a fresh chat** and say:
>    *"Follow `START_PHASE2_INSTRUCTIONS.md` for `ch01` `part2_2marks`. Stop after `--validate-only` passes."*
> 3. **Render & merge locally (0 credits, ~5–10 min at 720p):**
>    ```powershell
>    python Source\engine\video_engine.py --scenes Output\PYQ\Maths\ch01_Relations_and_Functions\part2_2marks\scenes.json --lang en --skip-existing --workers 3 --merge
>    python Source\engine\prep_batch.py --cleanup --out Output\PYQ\Maths\ch01_Relations_and_Functions\part2_2marks
>    ```

---

## Chapter 1 Progress Tracker

| Batch | Scope | Target Output Folder | Status |
|---|---|---|---|
| **Batch 1** | All **1-Mark MCQs & Assertion-Reason** (24 unique Qs / 43 occurrences) | `Output\PYQ\Maths\ch01_Relations_and_Functions\part1_mcqs\` | **DONE** (`ch01_part1_mcqs.mp4`, 28 clips, 1080p) |
| **Batch 2** | All **2-Mark VSA** (`--marks 2`) | `Output\PYQ\Maths\ch01_Relations_and_Functions\part2_2marks\` | Pending (720p) |
| **Batch 3** | All **3-Mark SA & 4-Mark Case Study** (`--marks 3,4`) | `Output\PYQ\Maths\ch01_Relations_and_Functions\part3_3_4marks\` | Pending (720p) |
| **Batch 4** | All **5-Mark Long Answer** (`--marks 5`) | `Output\PYQ\Maths\ch01_Relations_and_Functions\part4_5marks\` | Pending (720p) |

See [`START_PHASE2_INSTRUCTIONS.md`](./START_PHASE2_INSTRUCTIONS.md) for the complete chapter table (`ch01`–`ch13`), locked 720p standards, voice profile, and compact diagram schema cheat-sheet.
