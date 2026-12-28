# CBSE-Videos — Track A Animated Video Production Plan (Phases 1 to 3)

## 1. Repository Architecture (Multi-Subject, Multi-Language, Modular Clips)

The Track A Canvas2D + Edge TTS + FFmpeg pipeline is subject-agnostic and supports **Mathematics, Physics, and Chemistry** for both **PYQ solutions** and **Textbook Chapter Explanations**.

```text
CBSE-Videos/
├── PLAN.md                              # Master Phase 1–3 roadmap & credit budget (this file)
├── INSTRUCTIONS.md                      # Engine, narration/translation, clip-review & merge guide
├── START_PHASE2_CH01_INSTRUCTIONS.md    # Ready-to-use fresh-chat prompt to start Phase 2 (Maths Ch 01)
├── Source/
│   └── engine/
│       ├── video_engine.py              # Reusable Track A renderer (1080p/720p, per-clip MP4, decoupled narration)
│       ├── merge_videos.py              # Lossless MP4 concat + chapter markers + year/marks/chapter regrouping
│       └── test_video_engine.py         # Automated engine & merge regression tests
├── Output/
│   ├── PYQ/
│   │   ├── Maths/                       # Maths PYQ videos by chapter -> clips/<lang>/*.mp4 + merged MP4
│   │   ├── Physics/                     # Physics PYQ videos by chapter
│   │   └── Chemistry/                   # Chemistry PYQ videos by chapter
│   └── textbook/
│       ├── Maths/                       # Maths textbook chapter explanation videos & narrations
│       ├── Physics/                     # Physics textbook chapter explanation videos & narrations
│       └── Chemistry/                   # Chemistry textbook chapter explanation videos & narrations
└── docs/
    └── PYQ/
        └── Maths/database/cleaned/      # Source-verified cleaned JSON (13 chapters, 2,604 occurrences, 0 unclassified)
```

### Core Design Principles
- **One clip per section / question / concept:** Every intro, section divider, question, concept segment, and outro renders to its own standalone `.mp4` under `clips/<lang>/` so you can review, edit, and re-render a single item in seconds (`--only <clip_id>`), then combine them via `Source\engine\merge_videos.py`.
- **Separated narration & voice instructions (`narration.<lang>.json`):** Visual animations live in `scenes.json`; all spoken text, `voice_profile`, `voice_instructions`, and `pronunciation_glossary` live in `narration.<lang>.json`. Translating to Hindi, Tamil, Telugu, etc. requires translating only the narration file—zero animation edits.
- **Full repeat-question provenance:** Every repeated board question keeps all exam years, full paper codes, sets, and question numbers in `scenes.json` and `manifest.<lang>.json`.
- **Local rendering = 0 LLM credits:** Chrome Canvas2D, Edge TTS, studio SFX, mastering (`-16 LUFS`), and FFmpeg merging all run locally.

---

## 2. Phase 1 — Universal Reusable Engine & Diagram Library (1 Fresh Chat)

**Goal:** Upgrade `Source\engine\video_engine.py` once so all 13 Maths chapters (and Physics/Chemistry PYQ & Textbook chapters) are driven purely by JSON—zero per-question Python code.

### Deliverables
1. **Expand `Source\engine\video_engine.py` diagram library** (parameterized via JSON):
   - `function_graph` — curves, asymptotes, horizontal/vertical line test, shaded definite-integral areas, tangents/normals (Maths Ch 1, 2, 5, 6, 8; Physics kinematics/IV curves; Chemistry kinetics plots).
   - `set_relation_graph` — nodes, self-loops, directed arrows, singleton bubbles, domain→codomain mappings (Maths Ch 1).
   - `matrix_grid` — animated row×column multiplication highlights, transpose flips, determinant expansion minors (Maths Ch 3, 4).
   - `number_line_sign` — critical points, sign charts (`+ / −`), domain/range intervals (Maths Ch 2, 5, 6).
   - `vector_3d` — 2D/3D vector arrows, projections, parallelogram area, parallel/skew lines, free-body/field diagrams (Maths Ch 10, 11; Physics fields/forces).
   - `lpp_region` — constraint lines, shaded feasible polygon, corner-point evaluation table (Maths Ch 12).
   - `prob_visual` — Bayes tree, Venn diagram, probability distribution bar chart (Maths Ch 13).
   - `equation_transform` — step-by-step algebra/integration/differential equation & chemical equation highlights (Maths Ch 5, 7, 9; Chemistry/Physics derivations).
2. **Full Question & Textbook Scene Layouts:**
   - PYQ: `mcq` (1M with 3s radial timer + reveal), `assertion_reason` (1M with Statement A / Reason R cards + paper-specific option D), `subjective` (2M, 3M, 4M Case Study, 5M Long Answer with official marking-scheme step badges).
   - Textbook: `concept` (definition/theorem/law/reaction + animated diagram + worked example).
3. **Speed & Multi-Paper Polish:**
   - 2-worker parallel clip rendering in `video_engine.py` (~2× faster local render).
   - Full repeat-paper badge rendering for multi-set repeats.

**Estimated Credit Budget (Phase 1):** `150 – 280 credits` (one-time investment).

---

## 3. Phase 2 — Complete Chapter 1 Maths (`Relations and Functions`) End-to-End

**Goal:** Produce the complete, reviewed Chapter 1 PYQ video suite under `Output\PYQ\Maths\ch01_Relations_and_Functions\` using `START_PHASE2_CH01_INSTRUCTIONS.md`.

### Workflow (Run in Fresh Chats of 20–25 Questions Each)
1. **Batch 0 — Visual Deduplication & Plan (`ch01.json`):**
   - Start from `docs\PYQ\Maths\database\cleaned\chapters\ch01.json` (101 groups / 118 occurrences; 9 already source-checked in `docs\PYQ\Maths\PYQ\ppt\reviewed-content.json`).
   - Visually collapse remaining Set 1/2/3 repeats (~101 → ~80–85 unique questions), preserving all source paper details in every group.
   - Order strictly: **MCQs (1M)** → **2M** → **3M** → **4M Case Studies** → **5M**.
2. **Batches 1–4 — Author `scenes.json` + `narration.en.json` (~20–25 Qs per fresh chat):**
   - Inspect 6-crop contact sheets for OCR formula/answer verification (never guess unreadable formulas or missing MCQ keys).
   - Write crisp `en-US-AndrewMultilingualNeural` (`+8%`) narration with voice notes in `narration.en.json`.
   - Render standalone clips locally: `python Source\engine\video_engine.py --scenes ... --lang en --skip-existing`.
3. **Review, Edit & Merge:**
   - Review individual clips in `clips\en\`. Re-render any edited question with `--only <clip_id>`.
   - Merge into episode(s) (e.g., Part 1: MCQs + 2M, Part 2: 3M–5M, or full chapter) with `Source\engine\merge_videos.py`.

**Estimated Credit Budget (Phase 2 — Rest of Ch 01, ~75–85 Qs):**
- `neon` only: `220 – 360 credits`
- Hybrid (fast model for MCQs/JSON, `neon` for 3–5M proofs): `85 – 150 credits`
- Local video rendering & merging: `0 credits`

---

## 4. Phase 3 — Scale Chapters 2–13 Maths + Physics/Chemistry & Multi-Language

### 3A. Maths Chapters 2–13 (`Output\PYQ\Maths\ch02_...` through `ch13_...`)
- Reuse the locked Phase 2 fresh-chat batch loop (20–25 questions/chat, 0 Python changes).
- Choose scope based on budget:
  - **High-Yield Track (~50 most-repeated / representative Qs per chapter = ~650 Qs total):**
    - `neon`: `1,700 – 2,900 credits` | Hybrid: `650 – 1,200 credits`
  - **Complete 5-Year Archive (~1,750 unique Qs after visual Set 1/2/3 dedup):**
    - `neon`: `4,500 – 7,800 credits` | Hybrid: `1,750 – 3,200 credits`
- Use `Source\engine\merge_videos.py` to also publish cross-chapter playlists (e.g., *All 2026 Board MCQs*, *5-Mark Revision Marathon*) directly from manifests with 0 re-rendering.

### 3B. Physics & Chemistry PYQ (`Output\PYQ\Physics\`, `Output\PYQ\Chemistry\`)
- Same `video_engine.py` with `"subject": "Physics"` (cyan/amber palette) or `"subject": "Chemistry"` (emerald/pink palette).

### 3C. Textbook Chapter Explanations (`Output\textbook\<Subject>\`)
- Prep PDF text, figures, and exercise answers with `Source\engine\prep_textbook.py` (0 credits).
- Author energetic chapter concept clips (`kind: "concept"` with `hook_mode`, `beat.diagram` visual swaps, `table_panel`, royalty-free PD/CC0 web photos + NCERT figure crops, and `⚡ EXAM TIP` / `⚡ BOARD TRAP` beats).
- Put **every exact verbatim Intext & Back Exercise on its own single page** (`layout: "single_page_exercise"`) with a step-by-step solution (total chapter runtime ≤ 60 minutes).
- Validate & render with `--mode textbook --subject <Subject> --chapter <chXX> --skip-existing --workers 3 --merge` (see `START_PHASE2_INSTRUCTIONS.md` §6).

### 3D. Multi-Language Localization & YouTube Multi-Language Audio (MLA)

#### Option 1 — Separate Video per Language (Available Now)
- Copy `narration.en.json` → `narration.hi.json` (or `narration.ta.json`), translate only `segments.*.text` following `voice_instructions.localization_instructions`, update `voice_profile.voice`, and run:
  ```powershell
  python Source\engine\video_engine.py --scenes <scenes.json> --lang hi --merge
  ```
- Reuses identical visual layouts and generates separate `clips\hi\*.mp4` + merged Hindi video with minimal credits (~0.3–0.6 credits/question for pure text translation).

#### Option 2 — Single YouTube Video with 4–5 Language Audio Tracks (Planned)
- **YouTube Requirement:** YouTube drops extra muxed audio streams inside `.mp4` uploads and ingests only the primary audio track. To offer 4–5 switchable languages on one YouTube URL via **YouTube Studio → Languages → Add language → Dub → Add**, upload **one primary `.mp4`** plus **separate audio-only dubs** (`.m4a` / `.wav` / `.mp3`, AAC 192 kbps, 48 kHz stereo) whose lengths match the primary video's duration.
- **Engine & Merge Implementation Plan (to build later):**
  1. **Cross-language TTS timing alignment (`video_engine.py`):** Add a `--sync-langs en,ta,hi,...` (and `--audio-only`) mode that pre-synthesizes TTS across all target languages and sets every clip/beat/reveal timing slot to `max(duration across languages) + pause`, guaranteeing identical timestamps and exact `total_duration` across all tracks.
  2. **Single video render + per-language audio export:** Render the video once with the primary language (`en` → `.mp4`) and export one `-16 LUFS` loudness-normalized audio-only file per additional language (`<out>.<lang>.m4a`).
  3. **Chapter-level lockstep audio merge (`merge_videos.py`):** Concatenate each language's aligned clip audio tracks in lockstep with the merged video (including per-language `Output\common\ThankYou.<lang>.m4a` bookends) so full 20–60 min chapters stay sample-accurate end to end.
- **First Direct-to-YouTube Trial (`Output\common\ThankYou.mp4` with `en`, `ta`, `hi`):**
  1. Add `Output\common\narration.ta.json` (`ta-IN-ValluvarNeural` / `ta-IN-PallaviNeural`) and `Output\common\narration.hi.json` (`hi-IN-MadhurNeural` / `hi-IN-SwaraNeural`) alongside `Output\common\narration.en.json` (ensuring non-`MultilingualNeural` voices per `validate_narration`).
  2. Export `ThankYou.mp4` (`en` primary) plus `ThankYou.ta.m4a` and `ThankYou.hi.m4a` with synchronized duration.
  3. Upload `ThankYou.mp4` as an unlisted test video on YouTube and attach `ThankYou.ta.m4a` and `ThankYou.hi.m4a` directly in **YouTube Studio → Languages** to verify YouTube MLA ingestion and sync before scaling to full chapters.

---

## 5. Credit-Saving Rules (Always Follow)
1. **Start a fresh chat every 20–25 questions** so long conversation history is never re-sent.
2. **Deduplicate Set 1 / Set 2 / Set 3 repeats first** before authoring scripts (~25% savings).
3. **Never write custom Python per question**—only output compact `scenes.json` + `narration.<lang>.json`.
4. **Always render at 1080p for finals** (resolution costs 0 LLM credits); use `--draft-720p` only when you want faster local preview renders.
