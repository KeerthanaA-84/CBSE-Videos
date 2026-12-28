# CBSE-Videos — Engine & Production Instructions

Use this guide whenever creating, editing, translating, or merging **PYQ** or **Textbook** animated videos for **Mathematics, Physics, or Chemistry**.

---

## 1. Directory Conventions

| Purpose | Folder |
|---|---|
| Reusable video engine, batch prep & merge utility | `Source\engine\video_engine.py`, `Source\engine\prep_batch.py`, `Source\engine\merge_videos.py` |
| Generic multi-chapter Phase 2 playbook (720p, budget-optimized) | `START_PHASE2_INSTRUCTIONS.md` |
| PYQ outputs (per subject & chapter) | `Output\PYQ\<Subject>\<chXX_Chapter_Name>\` |
| Textbook narration & explanation videos | `Output\textbook\<Subject>\<chXX_Chapter_Name>\` |
| PYQ source databases | `docs\PYQ\Maths\database\cleaned\chapters\chXX.json`, `docs\PYQ\Physics\database\indexes\chapters\chXX.json`, `docs\PYQ\Chemistry\database\indexes\chapters\chXX.json` |

Inside every chapter/episode output folder:
```text
<chapter_folder>/
├── scenes.json                 # Visual layout, math tokens, diagrams, repeat-paper provenance (NO narration text)
├── narration.en.json           # English narration + voice_profile + voice_instructions + pronunciation_glossary
├── narration.hi.json           # (Optional future) Translated narration for Hindi / Tamil / etc.
├── clips/
│   └── en/
│       ├── 00_intro.mp4
│       ├── 01_<clip_id>.mp4    # Separate file per section / question / concept for independent review
│       ├── 02_<clip_id>.mp4
│       └── 03_outro.mp4
├── manifest.en.json            # Auto-generated clip catalog (durations, hashes, years, marks, sources)
├── <merged_video>.mp4          # Final merged video with embedded chapter markers
└── <merged_video>.meta.json    # Clickable chapter timestamps & complete provenance
```

---

## 2. Running the Reusable Video Engine (`Source\engine\video_engine.py`)

Run all commands from the repository root `C:\AI-Projects\CBSE-Videos`.

### Prepare a chapter batch locally (0 AI credits — inventory + compact 9-up JPEG contact sheets)
```powershell
python Source\engine\prep_batch.py --subject Maths --chapter ch02 --part part1
python Source\engine\prep_batch.py --subject Physics --chapter ch01 --part part1
python Source\engine\prep_batch.py --subject Chemistry --chapter ch01 --part part1
```

### Validate scenes + narration + provenance instantly (no TTS, no Chrome rendering)
```powershell
python Source\engine\video_engine.py --subject Maths --chapter ch02 --part part1 --validate-only
python Source\engine\video_engine.py --scenes <path\to\scenes.json> --lang en --validate-only
```

### Render only new/changed clips in parallel (720p default) and automatically merge
```powershell
python Source\engine\video_engine.py --subject Maths --chapter ch02 --part part1 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --skip-existing --workers 3 --merge
```

### Re-render ONLY one edited question or section (fast review loop)
```powershell
python Source\engine\video_engine.py --scenes <path\to\scenes.json> --lang en --only math-ch01-linear-domain-mcq
```

### Force 720p (`1280x720`, `crf 20`, `preset fast`) on a legacy 1080p `scenes.json`
```powershell
python Source\engine\video_engine.py --scenes <path\to\scenes.json> --lang en --draft-720p --workers 3 --merge
```

### Render a second language (e.g., Hindi `narration.hi.json`)
```powershell
python Source\engine\video_engine.py --scenes <path\to\scenes.json> --lang hi --workers 3 --merge
```

---

## 3. Merging Separate Clips (`Source\engine\merge_videos.py`)

### Merge an entire batch by shorthand (auto-appends `ThankYou.mp4`, lossless stream copy + MP4 chapter markers)
```powershell
python Source\engine\merge_videos.py --subject Maths --chapter ch03 --part part1
python Source\engine\merge_videos.py --subject Physics --chapter ch01 --part part1
python Source\engine\merge_videos.py --subject Chemistry --chapter ch01 --part part1
python Source\engine\merge_videos.py --mode textbook --subject Chemistry --chapter ch01
```

### Merge all clips from a manifest
```powershell
python Source\engine\merge_videos.py --manifest Output\PYQ\Maths\ch01_Relations_and_Functions\part1_mcqs\manifest.en.json
```

### Merge a filtered subset (e.g., only 2024 papers or only 1-mark MCQs)
```powershell
python Source\engine\merge_videos.py --manifest <manifest.en.json> --year 2024 --marks 1 --output Output\PYQ\Maths\ch01_Relations_and_Functions\ch01_2024_mcqs.mp4
```

### Merge an explicit custom order of clips
```powershell
python Source\engine\merge_videos.py --inputs clipA.mp4 clipB.mp4 clipC.mp4 --output custom_merged.mp4
```

Add `--reencode` only if combining clips rendered at different resolutions or frame rates.

---

## 4. Narration File Contract (`narration.<lang>.json`)

Every `narration.<lang>.json` MUST include:
1. **`language` & `locale`**: e.g., `"en"`, `"en-US"`.
2. **`voice_profile`**:
   - Approved default English voice: `"en-US-AndrewNeural"` (monolingual English — do NOT use `*MultilingualNeural` voices for English, as they can auto-switch languages on math tokens) at `"rate": "+8%"`, `"pitch": "+0Hz"`, `"target_lufs": -16.0`, `"true_peak_dbtp": -1.5`, `"ambient_db": -31.0`, `"sfx_enabled": true`.
3. **`voice_instructions`**:
   - `tone`, `pacing`, `math_reading_rules`, `punctuation_rules`, and `localization_instructions`.
   - Always keep these instructions inside the narration file so future translators or automated dubbing passes preserve the exact pacing, math phrasing, and timing alignment.
4. **`pronunciation_glossary`**: Maps acronyms/symbols (e.g., `"CBSE": "C B S E"`, `"MCQ": "M C Q"`). Avoid Unicode em-dashes (`—`) inside spoken text; use plain commas/periods.
5. **`segments`**: Keyed strictly to `scenes.json` IDs:
   - `intro`, `outro`
   - `<section_id>.narration`
   - `<question_id>.prompt` (**MUST copy every PYQ and textbook exercise question as-is/verbatim—never in short form—because understanding the full question is itself a skill**), `<question_id>.reveal` (MCQs), `<question_id>.beat.0`, `<question_id>.beat.1`, … (**for PYQ videos, explain all answer steps in full without cutting short; you may always add extra steps, never subtract them**).

---

## 5. Scene Schema Summary (`scenes.json`)

- Top-level fields: `subject` (`"Mathematics"`, `"Physics"`, `"Chemistry"`), `mode` (`"pyq"` or `"textbook"`), `chapter_id`, `chapter_number`, `chapter_title`, `source_chapter_file` (omit for textbook, required for PYQ verification), `merged_filename`, `fps` (`30`), `width` (`1280` default for fast 720p, or `1920`), `height` (`720` default, or `1080`), `theme` (`{"preset": "blackboard"}` default; optional `{"preset": "blue"}` for the navy studio theme).
- Supported clip kinds in `items` (or `questions`):
  - `intro`, `section`, `mcq` (`single_correct` or `assertion_reason`), `subjective` (2M/3M/4M/5M), `concept` (textbook explanation with optional `hook_mode: true`, `skip_prompt_card: true`, or `layout: "single_page_exercise"` for one verbatim exercise + step-by-step solution per single page), `outro`.
- **Verbatim Questions & Complete PYQ Steps:** Every PYQ and textbook exercise question must appear verbatim (never shortened) in both `scenes.json` and `narration.<lang>.json` (`<id>.prompt`), and PYQ solution steps must be explained in full without cutting short (extra steps may always be added, never removed). If a full question or step list overflows the existing video template, create/update a layout in `Source\engine\video_engine.py` to accommodate it rather than shortening content.
- Repeat questions MUST list **every** source paper occurrence inside `sources: [{source_id, year, paper_code, question_number, marks}, ...]`.
- Supported parameterized diagram kinds: `function_graph`, `relation_graph`, `mapping_arrows`, `key_points_panel`, `table_panel`, `circuit_diagram`, `molecule_diagram`, `svg_diagram`, `image_diagram` (supports per-beat `beat.diagram` overrides; source royalty-free web assets from Pixabay or Pexels first, falling back to Public Domain / CC0 Wikimedia Commons only if unavailable there, cropped to the right size and saved in `assets\` with license log `assets\sources.json`), `linear_ray_graph`, `singleton_classes`.

---

## 6. Textbook Lecture Workflow (`Output\textbook\<Subject>\<chXX_Chapter_Name>\`)

1. **Prep (`0 credits`):**
   ```powershell
   python Source\engine\prep_textbook.py --subject Chemistry --chapter ch01 --pdf docs\Chemistry\Part-1\lech101.pdf --answers docs\Chemistry\Part-1\lech1an.pdf
   ```
2. **Authoring Rules:** See [`START_PHASE2_INSTRUCTIONS.md`](./START_PHASE2_INSTRUCTIONS.md) §6 — energetic hooks, fundamentals, worked NCERT examples, `⚡ EXAM TIP` / `⚡ BOARD TRAP` cards, royalty-free web images (Pixabay/Pexels first, PD/CC0 Wikimedia Commons fallback, cropped to the right size) + NCERT PDF crops, and **one verbatim textbook exercise (full question copied as-is into both `scenes.json` and `narration.en.json`, never in short form) + complete step-by-step explanation per single page** (`layout: "single_page_exercise"`, adding/updating a layout in `Source\engine\video_engine.py` if needed for long questions).
3. **Validate, Render & Merge:**
   ```powershell
   python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --validate-only
   python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --skip-existing --workers 3 --merge
   python Source\engine\prep_textbook.py --cleanup --subject Chemistry --chapter ch01
   ```

---

## 7. Running Engine Tests

```powershell
python -m unittest discover -s Source\engine -p "test_*.py" -v
```
