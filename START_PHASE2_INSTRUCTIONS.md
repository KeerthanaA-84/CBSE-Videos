# Fresh-Chat Instructions: Generic Phase 2 — CBSE Class XII PYQ & Textbook Lecture Videos

> **Budget-Optimized 3-Step Flow (Local Prep → Fresh AI Chat → Local Render):**
>
> **For PYQ Batches (`Output\PYQ\<Subject>\` — `Maths`, `Physics`, or `Chemistry`):**
> 1. **YOU run locally (0 credits, ~3 sec):**
>    ```powershell
>    python Source\engine\prep_batch.py --subject <Subject> --chapter <chXX> --part <partX>
>    ```
>    *(Example: `--subject Maths --chapter ch03 --part part1`, `--subject Physics --chapter ch01 --part part1`, `--subject Chemistry --chapter ch01 --part part1` — Python auto-resolves the database, chapter folder, batch folder, and marks!)*
> 2. **Open a FRESH chat** and tell the assistant:
>    *"Follow `START_PHASE2_INSTRUCTIONS.md` for `<Subject>` `<chXX>` `<partX>`. Stop after `--validate-only` passes."*
> 3. **YOU render & merge locally (0 credits, ~5–10 min at 720p; automatically appends `Output\common\ThankYou.mp4` matched to 1080p/720p — `welcome.mp4` is ignored since the welcome message is spoken in `intro`):**
>    ```powershell
>    python Source\engine\video_engine.py --subject <Subject> --chapter <chXX> --part <partX> --skip-existing --workers 3 --merge
>    python Source\engine\prep_batch.py --cleanup --subject <Subject> --chapter <chXX> --part <partX>
>    ```
>
> **For Textbook Lecture Videos (`Output\textbook\<Subject>\<chXX_Chapter_Name>\`):**
> 1. **YOU run prep locally (0 credits):**
>    ```powershell
>    python Source\engine\prep_textbook.py --subject Chemistry --chapter ch01 --pdf docs\Chemistry\Part-1\lech101.pdf --answers docs\Chemistry\Part-1\lech1an.pdf
>    ```
> 2. **Open a FRESH chat** and tell the assistant:
>    *"Follow `START_PHASE2_INSTRUCTIONS.md` (§6 Textbook Lectures) for `<Subject>` `<chXX>`. Stop after `--validate-only` passes."*
> 3. **YOU render & merge locally (0 credits):**
>    ```powershell
>    python Source\engine\video_engine.py --mode textbook --subject <Subject> --chapter <chXX> --skip-existing --workers 3 --merge
>    python Source\engine\prep_textbook.py --cleanup --subject <Subject> --chapter <chXX>
>    ```

---

## 1. Objective & Credit-Saving Rules (READ FIRST)
- Produce reviewed, animated Track A videos under:
  - **PYQ:** `Output\PYQ\<Subject>\<Chapter_Folder>\<batch_folder>\`
  - **Textbook Lectures:** `Output\textbook\<Subject>\<chXX_Chapter_Name>\` (e.g., `Output\textbook\Chemistry\ch01_Solutions\`)
- **DO NOT read `Source\engine\video_engine.py`** in fresh batch chats—use the **Compact Schema & Diagram Cheat-Sheet (§5)** and **Textbook Lecture Playbook (§6)** below instead. **Exception (Layout Fit / Future Video Template Edits):** Never shorten, paraphrase, or truncate a question or cut answer steps to fit an existing template. If a verbatim question, textbook exercise, formula, diagram, or full step-by-step solution cannot fit cleanly into the current video layout without clipping, overlap, or truncation, open and update `Source\engine\video_engine.py` with a new or updated reusable, parameterized layout (plus tests in `Source\engine\test_video_engine.py`) to accommodate the full question and steps cleanly.
- **DO NOT run TTS synthesis, Chrome rendering, FFmpeg merging, or keyframe extraction inside the AI chat** unless the user explicitly asks you to render. Your job ends as soon as `scenes.json` and `narration.en.json` pass `--validate-only`!
- **DO NOT modify** any original files under `docs\PYQ\<Subject>\database\` or textbook PDFs under `docs\Chemistry\`, `docs\Maths\`, `docs\Physics\`.
- **Keep visuals (`scenes.json`) and narration (`narration.en.json`) strictly separate**, preserving full `voice_profile`, `voice_instructions`, and `pronunciation_glossary` inside `narration.en.json` for future multi-language dubbing.

---

## 2. Chapter & Batch Directory Maps (Maths, Physics & Chemistry)

### Maths PYQ (`--subject Maths`, Code `041`, `docs\PYQ\Maths\database\cleaned\chapters\chXX.json`)

| Chapter | Output Folder (`Output\PYQ\Maths\`) | Status |
|---|---|---|
| `ch01` | `ch01_Relations_and_Functions` | Part 1 @ 1080p & Part 2 @ 720p done |
| `ch02` | `ch02_Inverse_Trigonometric_Functions` | Part 1 @ 720p done |
| `ch03` | `ch03_Matrices` | Part 1 @ 720p done |
| `ch04` | `ch04_Determinants` | Part 1 @ 720p done |
| `ch05` | `ch05_Continuity_and_Differentiability` | Part 1 @ 720p done |
| `ch06` | `ch06_Application_of_Derivatives` | Part 1 @ 720p done |
| `ch07` | `ch07_Integrals` | Part 1 @ 720p done |
| `ch08` | `ch08_Application_of_Integrals` | Part 1 @ 720p done |
| `ch09` | `ch09_Differential_Equations` | Part 1 @ 720p done |
| `ch10` | `ch10_Vector_Algebra` | Pending |
| `ch11` | `ch11_Three_Dimensional_Geometry` | Pending |
| `ch12` | `ch12_Linear_Programming` | Pending |
| `ch13` | `ch13_Probability` | Pending |

### Physics PYQ (`--subject Physics`, Code `042`, `docs\PYQ\Physics\database\indexes\chapters\chXX.json`)

| Chapter | Output Folder (`Output\PYQ\Physics\`) |
|---|---|
| `ch01` | `ch01_Electric_Charges_and_Fields` |
| `ch02` | `ch02_Electrostatic_Potential_and_Capacitance` |
| `ch03` | `ch03_Current_Electricity` |
| `ch04` | `ch04_Moving_Charges_and_Magnetism` |
| `ch05` | `ch05_Magnetism_and_Matter` |
| `ch06` | `ch06_Electromagnetic_Induction` |
| `ch07` | `ch07_Alternating_Current` |
| `ch08` | `ch08_Electromagnetic_Waves` |
| `ch09` | `ch09_Ray_Optics_and_Optical_Instruments` |
| `ch10` | `ch10_Wave_Optics` |
| `ch11` | `ch11_Dual_Nature_of_Radiation_and_Matter` |
| `ch12` | `ch12_Atoms` |
| `ch13` | `ch13_Nuclei` |
| `ch14` | `ch14_Semiconductor_Electronics` |

*(Note: `docs\PYQ\Physics\database` also contains `unclassified.json` (87 occurrences) that may need manual chapter assignment.)*

### Chemistry PYQ (`--subject Chemistry`, Code `043`, `docs\PYQ\Chemistry\database\indexes\chapters\chXX.json`)

| Chapter | Output Folder (`Output\PYQ\Chemistry\`) |
|---|---|
| `ch01` | `ch01_Solutions` |
| `ch02` | `ch02_Electrochemistry` |
| `ch03` | `ch03_Chemical_Kinetics` |
| `ch04` | `ch04_d_and_f_Block_Elements` |
| `ch05` | `ch05_Coordination_Compounds` |
| `ch06` | `ch06_Haloalkanes_and_Haloarenes` |
| `ch07` | `ch07_Alcohols_Phenols_and_Ethers` |
| `ch08` | `ch08_Aldehydes_Ketones_and_Carboxylic_Acids` |
| `ch09` | `ch09_Amines` |
| `ch10` | `ch10_Biomolecules` |

*(Note: `docs\PYQ\Chemistry\database` keeps 20 historical Surface Chemistry questions in `indexes\chapters\legacy-surface-chemistry.json` outside the current 10-unit syllabus.)*

### Standard Batches per Chapter (1 Batch per Fresh Chat)

| `--part` Shorthand | Batch Folder | Auto `--marks` | Scope | Merged Filename |
|---|---|---|---|---|
| `part1` | `part1_mcqs` | `1` | All **1-Mark MCQs & Assertion-Reason** (Section A: Single-Correct, Section B: Assertion-Reason) | `<chXX>_part1_mcqs.mp4` |
| `part2` | `part2_subjective` | `2,3,4,5` | All **2-Mark VSA**, **3-Mark SA**, **4-Mark Case Study**, and **5-Mark Long Answer** questions (insert a `section` divider before each non-empty mark band) | `<chXX>_part2_subjective.mp4` |

*(Shorthand `--chapter` accepts `ch03`, `ch3`, or `3`; `--part` accepts `part1`, `part2`, `1`, `2`, or full folder names like `part1_mcqs` / `part2_subjective`. Legacy `--scenes`, `--marks`, and `--out` remain supported; for large chapters with 100+ subjective questions, author in 20–25 Q fresh-chat slices into the same `part2_subjective` folder and render incrementally with `--skip-existing`.)*

---

## 3. Locked Production Standards (Do Not Ask Again)
- **Video Format (720p Budget Standard):** `"width": 1280`, `"height": 720`, `"fps": 30`, H.264 MP4 (`crf 20`, `preset fast`, automatically selected by `video_engine.py` for width ≤ 1280), blackboard default theme (`"theme": {"preset": "blackboard"}`, pure black background with white & fluorescent text; optional blue studio theme via `--theme blue` or `"theme": {"preset": "blue"}`), subject accents (`"subject": "Mathematics"` / `"Physics"` / `"Chemistry"`).
- **Voice Profile (`narration.en.json`):**
  - `"provider": "edge-tts"`, `"voice": "en-US-AndrewNeural"` (monolingual English — NEVER use `*MultilingualNeural` voices for English narration, because Edge TTS auto-detects language per sentence and can switch out of English on math tokens), `"rate": "+8%"`, `"pitch": "+0Hz"`
  - `"target_lufs": -16.0`, `"true_peak_dbtp": -1.5`, `"ambient_db": -31.0`, `"sfx_enabled": true`
  - **Speech hygiene:** Plain ASCII commas/periods ONLY in `segments.*.text` (NO Unicode `—`, `–`, or `…`). Keep `voice_instructions` and `pronunciation_glossary` (`CBSE`, `MCQs`, `MCQ`, `NCERT`, etc.) inside `narration.en.json`.
  - **Intro Welcome Opener:** Start `segments.intro.text` with `"Welcome back to my channel, The Last Bench."` (do not use `welcome.mp4`; it is ignored during merge).
- **Pacing & Faithfulness:**
  - Crisp, conversational teacher style—never robotic or slide-reading on explanations, while keeping **every question statement strictly verbatim**.
  - **Complete Verbatim Questions in BOTH Visuals & Video Narration (MANDATORY — No Short Forms):** Always copy the full original PYQ or textbook exercise question text **as-is (verbatim)** into **BOTH** `scenes.json` (`prompt.question_line`, or `prompt.assertion` / `prompt.reason`) **AND** the video narration (`narration.en.json` → `segments.<id>.prompt`)—**never** summarize, paraphrase, skip conditions/sub-parts, or put the question in short form. Understanding the exact question wording is itself an essential exam skill. (When writing `narration.en.json`, convert math symbols/notation into clear natural spoken English words while preserving every word, condition, domain/codomain, and clause of the original question.) **Do NOT** create compressed short-form `math_line` or `short_math_line` headlines using shorthand symbols (`⊥`, `∥`, `&`, `⇒`, `DCs`, `DRs`, `Proj`, `= ?`). Omit `math_line` whenever `question_line` is complete on its own (and omit `short_math_line` on Assertion-Reason MCQs); only use `math_line` when the question paper itself refers to a standalone equation/matrix/piecewise block above or below. If a full verbatim question ever hits a visual fit issue in the current video template, **do not shorten the question**—update or create a new layout in `Source\engine\video_engine.py` for future video edits to accommodate it.
  - **Complete PYQ Answer Steps (MANDATORY — Never Cut Short; Always Add Extra Steps Only):** In all PYQ videos (`mcq` and `subjective`), explain every step of the official solution / CBSE Marking Scheme **in full as-is** across both `solution_beats` and `narration.en.json` (`segments.<id>.beat.<i>`)—**never cut short, skip, merge away, or compress solution steps** to hit a beat-count or duration target. You may **always add extra clarifying or bridging steps** (`EXTRA STEP` beats—intermediate algebra, substitutions, formula recalls, or sanity checks) whenever helpful for students, **never the other way around** (never subtract or abbreviate official steps).
  - **Split `(a) OR (b)` Questions into Separate Clips:** Whenever a board question offers `(a) ... OR (b) ...` alternatives, author TWO separate clips (`id: "<orig_id>__a"` and `"<orig_id>__b"`, each setting `"source_question_id": "<orig_id>"`) so each alternative has its own full verbatim prompt, diagram, and dedicated complete solution steps.
  - **MCQs / Assertion-Reason (`kind: "mcq"`):** full verbatim `prompt` spoken as-is (no word-count cap or shortening) → exact **3.0s** countdown → reveal (~5–8s) → **4+ complete visual proof beats** (full steps without cutting short; add extra `EXTRA STEP` beats whenever helpful, auto-paged if >5) ending with `⚡ EXAM TRICK` or `⚡ EXAM TRAP`.
  - **Subjective (`kind: "subjective"`, 2M / 3M / 4M / 5M):** full verbatim `prompt` spoken as-is (including all sub-parts, plus marks-split `hint_line`) → morph to split board with emerald `summary_badge` (`"✓ ANS: ... • CBSE MS"`) + **complete step-by-step beats** (4–5 beats, or 6–8+ auto-paged beats for 4M case studies / long 5M proofs) **strictly following and explaining all official CBSE Marking Scheme steps in full without cutting short** (`ms_badge`: `"[½M]"`, `"[1M]"`), **plus any extra `EXTRA STEP` bridging beats** needed for full clarity (always add extra steps where helpful, never drop/shorten steps), diagram/key-points panel, and final gold `⚡ EXAM TRICK` / `⚡ QUICK CHECK` (`is_trick: true`).
- **Ordering & Provenance:**
  - Insert a `section` divider clip before each mark band / subtype.
  - Visually compare candidate repeats on the `_prep\sheet_*.jpg` contact sheets. Collapse ONLY when prompt, domain/codomain, signs, options, and marks are verified identical.
  - **Every combined question MUST list ALL source paper occurrences** (`source_id`, `year`, `paper_code`, `question_number`, `marks`) in `sources`, covering 100% of occurrences in `_prep\batch_inventory.json`.
- **Mathematical Accuracy Gate (Fail Closed):**
  - Inspect `_prep\sheet_*.jpg` visually for every unverified question before authoring.
  - Never guess a missing formula, sign, matrix entry, interval, or official key letter. If a source crop has a genuine CBSE printing error or marking concession, state the official concession explicitly (or hold back only if genuinely unreadable/unresolvable and report it).

---

## 4. AI Step-by-Step Checklist (Stop After Step 4!)
1. Read `_prep\batch_inventory.json` inside the target batch folder. (If `_prep\` does not exist yet, run `python Source\engine\prep_batch.py --subject <Subject> --chapter <chXX> --part <partX>` first.)
2. View the compact contact sheets `_prep\sheet_01.jpg`, `sheet_02.jpg`, … (batch `view` calls in parallel, up to 4 per turn) to verify every formula, option, official CBSE key, and repeat cluster.
3. Author `<batch_dir>\scenes.json` and `<batch_dir>\narration.en.json` directly using the schema below (matching the exact `id`s, `source_id`s, and `source_chapter_file` from `batch_inventory.json`).
4. Run the instant zero-render validator:
   ```powershell
   python Source\engine\video_engine.py --subject <Subject> --chapter <chXX> --part <partX> --validate-only
   ```
5. **STOP and hand off to the user.** Report:
   - Exact count of unique questions & total source occurrences covered (vs. `batch_inventory.json`)
   - Any questions held back due to source ambiguity / official CBSE concessions noted
   - The exact local PowerShell commands for the user to render + merge at **0 AI credits** (automatically appends `ThankYou.mp4` without `welcome.mp4`, with concurrent Edge TTS and 5s default retry wait):
     ```powershell
     python Source\engine\video_engine.py --subject <Subject> --chapter <chXX> --part <partX> --skip-existing --workers 3 --merge
     python Source\engine\prep_batch.py --cleanup --subject <Subject> --chapter <chXX> --part <partX>
     ```

---

## 5. Compact Scene & Diagram Schema Cheat-Sheet (No Need to Read `video_engine.py`)

### Top-level `scenes.json`
```json
{
  "schema_version": "2.0.0",
  "subject": "Mathematics",
  "subject_code": "041",
  "mode": "pyq",
  "chapter_id": "ch02",
  "chapter_number": 2,
  "chapter_title": "Inverse Trigonometric Functions",
  "subtitle": "CBSE Class XII Mathematics • Part 1: 1-Mark MCQs & Assertion-Reason",
  "source_chapter_file": "../../../../../docs/PYQ/Maths/database/cleaned/chapters/ch02.json",
  "merged_filename": "ch02_part1_mcqs.mp4",
  "fps": 30,
  "width": 1280,
  "height": 720,
  "theme": { "preset": "blackboard" },
  "intro": { "clip_id": "intro", "narration_key": "intro", "badge": "...", "chapter_tag": "...", "title": "...", "tagline": "..." },
  "items": [ ... ],
  "outro": { "clip_id": "outro", "narration_key": "outro", "badge": "...", "title": "...", "summary": ["4 short takeaway lines"] }
}
```

### Supported `items[]` clip kinds
- **Section divider:**
  `{"kind": "section", "id": "sec_mcq_single", "narration_key": "sec_mcq_single.narration", "badge": "...", "title": "...", "subtitle": "..."}`
- **Single-Correct MCQ (`kind: "mcq"`, `mcq_subtype: "single_correct"`):**
  - `id` (must match an `id` in `chXX.json`), `number_label`, `marks: 1`, `is_mcq: true`, `sources: [{source_id, year, paper_code, question_number, marks}]`
  - `prompt`: `{"narration_key": "<id>.prompt", "question_line": "<exact verbatim question from paper>"}` (omit `math_line` unless the question text references a separate equation/matrix block; never use short-form summaries; **`narration.en.json` `segments.<id>.prompt` MUST also read the full verbatim question as-is without shortening**)
  - `options`: `[{"label": "A", "text": "..."}, ...]` (auto-wraps up to 3 lines)
  - `correct_option`: `"A"|"B"|"C"|"D"`, `think_seconds: 3.0`
  - `reveal`: `{"narration_key": "<id>.reveal", "headline": "Option X — ...", "subline": "..."}`
  - `solution_beats`: 4+ items (never cut short; always add extra `EXTRA STEP` beats whenever helpful, auto-paged 4 per page if >5), each `{"narration_key": "<id>.beat.<i>", "tag": "STEP 1 • ...", "accent": "teal|coral|gold", "is_trick": false, "tokens": [{"kind": "math|text", "text": "..."} | {"kind": "frac", "num": "a", "den": "b"}], "sub": "..."}`
  - `diagram`: see below.
- **Assertion-Reason MCQ (`kind: "mcq"`, `mcq_subtype: "assertion_reason"`):**
  - Same as MCQ, except `prompt` uses `{"narration_key": "<id>.prompt", "assertion": "<verbatim A>", "reason": "<verbatim R>"}` and standard 4 CBSE A/B/C/D options (omit `short_math_line` so verbatim A/R is shown in the proof header too; **`narration.en.json` `segments.<id>.prompt` MUST read the full verbatim Assertion and Reason as-is**).
- **Subjective Question (`kind: "subjective"`, 2M / 3M / 4M / 5M):**
  - `id`, `kind: "subjective"`, `number_label`, `marks: 2|3|4|5`, `is_mcq: false`, `sources: [...]`, `summary_badge: "✓ ANS: ... • CBSE MS"`, optional `type_badge` (auto-defaults to `2 MARKS • VSA`, `3 MARKS • SA`, `4 MARKS • CASE STUDY`, `5 MARKS • LONG ANSWER`)
  - `prompt`: `{"narration_key": "<id>.prompt", "question_line": "<exact verbatim question from paper>", "hint_line": "Marks split / sub-parts (e.g., (i) 1M + (ii) 1M + (iii) 2M)"}` (optional `math_line` only if the paper has a standalone equation/matrix block; omit compressed `short_math_line`; **`narration.en.json` `segments.<id>.prompt` MUST read the full verbatim question as-is**; optional `figure`)
  - `solution_beats`: 4–5+ step cards (or 6–8+ cards for 4M/5M—auto-paginated into 4 per page, or set `"page": 1|2`), same beat schema as MCQ plus optional `"ms_badge": "CBSE MS • 1M"` / `"EXTRA STEP"` / `"TRICK"` pill; **explain every official solution / MS step in full without cutting short (add extra `EXTRA STEP` beats whenever helpful, never subtract steps)**, include official answer-key checkpoints, and end with a gold `is_trick: true` verification/shortcut beat + `diagram` (`key_points_panel` works great with 4 cards: `MARKING SCHEME`, `CORE FORMULA`, `EXTRA STEP`, `QUICK CHECK`).
- **Textbook Concept / Lecture Segment (`kind: "concept"`, `mode: "textbook"`):**
  - `id`, `kind: "concept"`, `number_label` (e.g., `"TOPIC 1.3"`), `topic_tag` (e.g., `"HENRY'S LAW • FUNDAMENTALS"`), `summary_badge` (e.g., `"KEY TAKEAWAY"`), optional `hook_mode: true` (`hook_badge`), `skip_prompt_card: true`, or `layout: "single_page_exercise" | "full_slide"`, `sources` omitted.
  - `prompt`: `{"narration_key": "<id>.prompt", "math_line": "...", "short_math_line": "...", "question_line": "...", "hint_line": "Real-life hook / exam weightage"}` (supports optional `figure`: `image_diagram`, `svg_diagram`, `molecule_diagram`, `circuit_diagram`, `mini_graph`).
  - `explanation_beats` (or `solution_beats`): 3–4 punchy beats covering **Hook / Formula → Step-by-Step Explanation → Worked Example / Exam Trap (`is_trick: true`)**; any beat can specify its own `diagram` to swap the right-hand visual dynamically!
- **Textbook Single-Page Verbatim Exercise (`kind: "concept"`, `layout: "single_page_exercise"`):**
  - **One exercise per single page/clip** (auto-skips separate prompt card so the exact question and solution appear together on ONE page; if a long verbatim question does not fit cleanly in this template, add/update a layout in `Source\engine\video_engine.py` rather than shortening the question).
  - Put the **exact verbatim textbook question** in `prompt.question_line` **AND copy it as-is into `narration.en.json` `segments.<id>.prompt` (never in short form)**, put the verified answer badge in `summary_badge` (e.g., `"✓ ANS: 16.23 M"`), **3–4+ clear step-by-step beats** explaining *how it is solved* on the left, and a `key_points_panel` (or graph/diagram) on the right with `GIVEN`, `FORMULA`, and `ANSWER`.

### Reusable Parameterized `diagram` Kinds
1. **`key_points_panel`** *(universal — fits formulas, option audits, matrix/determinant steps, probability laws, marking-scheme checkpoints)*:
   ```json
   {"kind": "key_points_panel", "title": "...", "cards": [
     {"heading": "STEP / RULE", "formula": "...", "note": "...", "accent": "teal|emerald|coral|gold"}
   ]}
   ```
   *(3–4 cards fit best.)*
2. **`function_graph`** *(Cartesian curves: `linear`, `quad`, `cubic`, `exp_log`)*:
   ```json
   {
     "kind": "function_graph", "title": "...",
     "x_range": [-3, 5], "y_range": [-2, 10], "x_ticks": [-2,0,2,4], "y_ticks": [0,2,4,6,8],
     "domain": [0, 4], "domain_label": "Domain [0, ∞)",
     "curve": {"expr": "quad", "a": 1, "b": -4, "c": 5, "x_start": -1, "x_end": 5, "label": "y = ...", "label_pos": [2, 8]},
     "horizontal_test": {"y": 5, "hits": [[0,5],[4,5]], "label": "2 hits → Not 1-1 ✕", "pass": false},
     "missed_y_below": 1, "missed_y_band": [0, 1], "missed_x_below": 0, "missed_y_label": "...", "missed_x_label": "...",
     "points": [{"x": 2, "y": 1, "label": "Vertex (2, 1)", "color": "gold"}],
     "status_pills": [{"text": "...", "color": "emerald|coral|gold|teal"}]
   }
   ```
3. **`relation_graph`** *(directed graphs, self-loops, equivalence cliques, state/network diagrams)*:
   ```json
   {
     "kind": "relation_graph", "title": "...",
     "nodes": [{"id": "1", "label": "1", "x": 0.25, "y": 0.5, "color": "teal|coral|gold"}],
     "groups": [{"node_ids": ["1","2"], "label": "Class {1,2}", "color": "emerald|gold|teal"}],
     "edges": [{"from": "1", "to": "2", "style": "ok|bad|gold", "dashed": false, "label": "..."}],
     "checks": [{"label": "Reflexive", "ok": true, "note": "..."}]
   }
   ```
4. **`mapping_arrows`** *(Domain → Codomain oval diagrams)*:
   ```json
   {
     "kind": "mapping_arrows", "title": "...", "left_label": "Domain", "right_label": "Codomain",
     "left": ["1","2","3"], "right": ["0","1","2"],
     "pairs": [[0,0,"ok"], [1,1,"gold"]],
     "missed_right": [2], "highlight_left": [0],
     "status_pills": [{"text": "...", "color": "emerald|coral|gold|teal"}]
   }
   ```
5. **`circuit_diagram`** *(Physics electrical circuits — works in BOTH `diagram` panel AND `prompt.figure`!)*:
   ```json
   {
     "kind": "circuit_diagram", "title": "Equivalent Resistance Network",
     "nodes": {"TL": [0.05, 0.15], "J1": [0.40, 0.15], "BL": [0.05, 0.85]},
     "components": [
       {"from": "TL", "to": "BL", "type": "battery|cell|resistor|capacitor|inductor|ammeter|voltmeter|galvanometer|bulb|switch|diode|wire", "label": "R1", "value": "4 Ω", "label_side": "top|bottom|left|right"}
     ],
     "junctions": ["J1"], "currents": [{"from": "TL", "to": "J1", "label": "I"}],
     "status_pills": [{"text": "R_eq = 10 Ω", "color": "gold"}]
   }
   ```
6. **`molecule_diagram`** *(Chemistry rings, Haworth sugars, heterocycles, coordination structures — works in BOTH `diagram` panel AND `prompt.figure`!)*:
   ```json
   {
     "kind": "molecule_diagram", "title": "Ribose & Uracil", "theme": "dark|light",
     "rings": [{"vertices": [[x,y], ...], "fill": "rgba(56,189,248,0.28)", "aromatic": false, "double_bonds": [[4,5]], "bold_edges": [[2,3]], "wedge_edges": [[1,2]], "vertex_labels": {"0": "O"}}],
     "bonds": [{"from": [x1,y1], "to": [x2,y2], "order": 1, "style": "solid|bold|wedge|dash"}],
     "atoms": [{"x": 0.24, "y": 0.12, "text": "HOCH2"}],
     "labels": [{"x": 0.5, "y": 0.95, "text": "uracil (in RNA)", "color": "coral"}]
   }
   ```
7. **`svg_diagram` & `image_diagram`** *(Universal Physics/Chemistry/Biology vector SVG or local PNG/JPG/WEBP crop — works in `diagram`, `prompt.figure`, and `options[].figure|svg|image`!)*:
   ```json
   {"kind": "svg_diagram", "title": "...", "theme": "dark|light", "svg": "<svg viewBox='0 0 400 260'>...</svg>", "caption": "..."}
   {"kind": "image_diagram", "title": "...", "src": "assets/circuit_q04.png", "theme": "invert|light|dark", "caption": "..."}
   ```
   *(Use `"theme": "invert"` to blend black-on-white CBSE paper scans seamlessly into the dark studio canvas, or `"theme": "light"` for colored textbook figures.)*
8. **Matrices & Determinants (Automatic Multi-Row Rendering):**
   - Any inline `[r1 ; r2 ; ...]` or `|r1 ; r2 ; ...|` (e.g., `[1 2 3 ; 4 5 6 ; 7 8 9]`, `|x₁ y₁ 1 ; x₂ y₂ 1 ; x₃ y₃ 1|²`) in `prompt.math_line`, `prompt.assertion`, `options[].text`, `solution_beats[].tokens`, or `key_points_panel` formulas automatically renders as a proper multi-row CBSE bracketed matrix or determinant with aligned columns and superscripts!
   - Explicit matrix tokens `{"kind": "matrix", "delim": "[" | "|", "rows": [["1","2"],["3","4"]], "sup": "⁻¹"}` are also supported in `solution_beats[].tokens`.
9. **`linear_ray_graph`** & **`singleton_classes`**: Chapter 1 specialized pilot diagrams (keep for `ch01` only).

---

## 6. Textbook Lecture Videos (Chemistry, Physics & Maths)

Use this section when authoring **NCERT Textbook Lecture Series** videos (`"mode": "textbook"`) stored under:
- `Output\textbook\Chemistry\<chXX_Chapter_Name>\`
- `Output\textbook\Physics\<chXX_Chapter_Name>\`
- `Output\textbook\Maths\<chXX_Chapter_Name>\`

### Chemistry NCERT Chapter & Source Map (`docs\Chemistry\`)

| Chapter | Textbook PDF | Answers PDF | Output Folder (`Output\textbook\Chemistry\`) |
|---|---|---|---|
| `ch01` | `docs\Chemistry\Part-1\lech101.pdf` | `docs\Chemistry\Part-1\lech1an.pdf` | `ch01_Solutions` |
| `ch02` | `docs\Chemistry\Part-1\lech102.pdf` | `docs\Chemistry\Part-1\lech1an.pdf` | `ch02_Electrochemistry` |
| `ch03` | `docs\Chemistry\Part-1\lech103.pdf` | `docs\Chemistry\Part-1\lech1an.pdf` | `ch03_Chemical_Kinetics` |
| `ch04` | `docs\Chemistry\Part-1\lech104.pdf` | `docs\Chemistry\Part-1\lech1an.pdf` | `ch04_d_and_f_Block_Elements` |
| `ch05` | `docs\Chemistry\Part-1\lech105.pdf` | `docs\Chemistry\Part-1\lech1an.pdf` | `ch05_Coordination_Compounds` |
| `ch06` | `docs\Chemistry\Part-2\lech201.pdf` | `docs\Chemistry\Part-2\lech2an.pdf` | `ch06_Haloalkanes_and_Haloarenes` |
| `ch07` | `docs\Chemistry\Part-2\lech202.pdf` | `docs\Chemistry\Part-2\lech2an.pdf` | `ch07_Alcohols_Phenols_and_Ethers` |
| `ch08` | `docs\Chemistry\Part-2\lech203.pdf` | `docs\Chemistry\Part-2\lech2an.pdf` | `ch08_Aldehydes_Ketones_and_Carboxylic_Acids` |
| `ch09` | `docs\Chemistry\Part-2\lech204.pdf` | `docs\Chemistry\Part-2\lech2an.pdf` | `ch09_Amines` |
| `ch10` | `docs\Chemistry\Part-2\lech205.pdf` | `docs\Chemistry\Part-2\lech2an.pdf` | `ch10_Biomolecules` |

### Physics NCERT Chapter & Source Map (`docs\Physics\`)

| Chapter | Textbook PDF | Answers PDF | Output Folder (`Output\textbook\Physics\`) |
|---|---|---|---|
| `ch01` | `docs\Physics\Part-1\leph101.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch01_Electric_Charges_and_Fields` |
| `ch02` | `docs\Physics\Part-1\leph102.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch02_Electrostatic_Potential_and_Capacitance` |
| `ch03` | `docs\Physics\Part-1\leph103.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch03_Current_Electricity` |
| `ch04` | `docs\Physics\Part-1\leph104.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch04_Moving_Charges_and_Magnetism` |
| `ch05` | `docs\Physics\Part-1\leph105.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch05_Magnetism_and_Matter` |
| `ch06` | `docs\Physics\Part-1\leph106.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch06_Electromagnetic_Induction` |
| `ch07` | `docs\Physics\Part-1\leph107.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch07_Alternating_Current` |
| `ch08` | `docs\Physics\Part-1\leph108.pdf` | `docs\Physics\Part-1\leph1an.pdf` | `ch08_Electromagnetic_Waves` |
| `ch09` | `docs\Physics\Part-2\leph201.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch09_Ray_Optics_and_Optical_Instruments` |
| `ch10` | `docs\Physics\Part-2\leph202.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch10_Wave_Optics` |
| `ch11` | `docs\Physics\Part-2\leph203.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch11_Dual_Nature_of_Radiation_and_Matter` |
| `ch12` | `docs\Physics\Part-2\leph204.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch12_Atoms` |
| `ch13` | `docs\Physics\Part-2\leph205.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch13_Nuclei` |
| `ch14` | `docs\Physics\Part-2\leph206.pdf` | `docs\Physics\Part-2\leph2an.pdf` | `ch14_Semiconductor_Electronics` |

### Maths NCERT Chapter & Source Map (`docs\Maths\`)

| Chapter | Textbook PDF | Answers PDF | Output Folder (`Output\textbook\Maths\`) |
|---|---|---|---|
| `ch01` | `docs\Maths\Part-1\lemh101.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch01_Relations_and_Functions` |
| `ch02` | `docs\Maths\Part-1\lemh102.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch02_Inverse_Trigonometric_Functions` |
| `ch03` | `docs\Maths\Part-1\lemh103.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch03_Matrices` |
| `ch04` | `docs\Maths\Part-1\lemh104.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch04_Determinants` |
| `ch05` | `docs\Maths\Part-1\lemh105.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch05_Continuity_and_Differentiability` |
| `ch06` | `docs\Maths\Part-1\lemh106.pdf` | `docs\Maths\Part-1\lemh1an.pdf` | `ch06_Application_of_Derivatives` |
| `ch07` | `docs\Maths\Part-2\lemh201.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch07_Integrals` |
| `ch08` | `docs\Maths\Part-2\lemh202.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch08_Application_of_Integrals` |
| `ch09` | `docs\Maths\Part-2\lemh203.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch09_Differential_Equations` |
| `ch10` | `docs\Maths\Part-2\lemh204.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch10_Vector_Algebra` |
| `ch11` | `docs\Maths\Part-2\lemh205.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch11_Three_Dimensional_Geometry` |
| `ch12` | `docs\Maths\Part-2\lemh206.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch12_Linear_Programming` |
| `ch13` | `docs\Maths\Part-2\lemh207.pdf` | `docs\Maths\Part-2\lemh2an.pdf` | `ch13_Probability` |

### Textbook Lecture Standards (Energetic, Clear & Exam-Focused)
- **Top-Level Metadata:** Set `"subject": "Chemistry"` (or `"Physics"` / `"Mathematics"`), `"mode": "textbook"`, `"source_chapter_file": null` (omit `source_chapter_file` since textbook mode has no PYQ cleaned JSON), `"width": 1280`, `"height": 720`, `"fps": 30`.
- **Voice & Energy:** Keep `"voice": "en-US-AndrewNeural"` (monolingual English), `"rate": "+8%"` (use `"rate_override": "+10%"` or `"+11%"` on punchy hooks and rapid-fire exercise recaps). Open `segments.intro.text` with `"Welcome back to my channel, The Last Bench."` followed by an energetic real-world hook—never read textbook definitions robotically!
- **Mandatory 1–2 Min Cinematic Real-Life Bridge Clip (Right After `intro`):**
  - Place a **1 to 2 minute short cinematic clip** (`id: "chXX_reallife_bridge"`, `kind: "concept"`, `layout: "cinematic"`, `skip_prompt_card: true`, ~150–300 spoken words across 2–4 beats) **immediately after the `intro` title card clip** (before `PART 1` concepts).
  - Use `cinema_stage` / `chemistry_cinema` / `mindmap_journey` + cropped Pixabay/Pexels `real_life_images` (with `REAL LIFE: ...` text kept visible) to show **why this chapter exists in the real world**, **which prior fundamentals unlock it**, and **where it sits on the subject's big-picture map**.
- **Structure Every Concept Clip (`kind: "concept"`):**
  1. **Real-Life Hook (5–8s):** Start with *why this matters* (e.g., scuba bends for Henry's Law, radiator antifreeze for ΔTf, wilted plants / RO water for osmosis).
  2. **Crystal-Clear Fundamentals:** Explain the core concept in plain, intuitive English before introducing symbols, units, and formulas.
  3. **Solved NCERT Examples (Selective High-Yield):** Walk through representative NCERT numericals step by step using clean units (`g -> kg`, `mL -> L`, `K` vs `°C`).
  4. **Exam Tips & Board Traps (`is_trick: true`):** End every major concept with at least one gold `⚡ EXAM TIP` or `⚡ BOARD TRAP` card (e.g., *Molarity depends on temperature, Molality does NOT*; *van't Hoff `i` for association vs dissociation*).
- **Individual Single-Page Verbatim Textbook Exercises (`layout: "single_page_exercise"`):**
  - **NEVER cram 10–15 exercises into one busy summary table.** Every Intext Question and End-of-Chapter Exercise gets **its own clean single page/clip** (`layout: "single_page_exercise"`, 3–4+ beats; if a long question or solution overflows the single-page template, add/update a layout in `Source\engine\video_engine.py` rather than cutting content).
  - Copy the **exact verbatim question text from the NCERT textbook PDF** into **BOTH** `prompt.question_line` **AND** the video narration (`narration.en.json` → `segments.<id>.prompt`)—**never** summarize or put the exercise question in short form, because understanding the full question is itself a critical skill.
  - Explain **how it is solved step by step** in clear, complete beats (adding extra bridging steps whenever helpful, never cutting short) + right-hand `key_points_panel` (Given → Formula → Final Answer verified against `lech1an.pdf` / `lech2an.pdf`), keeping explanations focused without sacrificing completeness of the question or solution steps.
- **Textbook Figures & Royalty-Free Web Images (`assets/`):**
  - Save all local visual assets inside `<chapter_folder>\assets\` (e.g., `Output\textbook\Chemistry\ch01_Solutions\assets\`) and reference them relatively as `"src": "assets/<filename>.png"` in `image_diagram` (for `diagram`, `beat.diagram`, `prompt.figure`, or `options[].figure`).
  - **Textbook crops:** Extract crisp vector/raster figures from the NCERT PDF (`Fig. 1.1`, `Fig. 1.4`, `Fig. 1.9`–`Fig. 1.11`, etc.) using `"theme": "light"` (or `"invert"` for clean line drawings). Prefer animated `function_graph` / `molecule_diagram` / `svg_diagram` / `table_panel` over blurry scans whenever plotting curves, structures, or NCERT tables.
  - **Preferred Web Image Sources (Priority Order):**
    1. **Pixabay (`https://pixabay.com/`) & Pexels (`https://www.pexels.com/`):** Search Pixabay and Pexels first for royalty-free photos/illustrations.
    2. **Wikimedia Commons (Fallback):** Only if a suitable image is not available on Pixabay or Pexels, look for it on Wikimedia Commons and verify **Public Domain or CC0** (or unrestricted royalty-free) via `prep_textbook.verify_wikimedia_royalty_free(...)` (rejects `CC BY-SA`, `NC`, `ND`, copyrighted, or unknown licenses!).
  - **Crop to Right Size & Log Sources:** Crop every downloaded image cleanly to the right size and aspect ratio for its target `image_diagram` / `prompt.figure` slot (removing excess margins or clutter) before saving to `assets\`, record every source URL and license (`Pixabay License`, `Pexels License`, `Public Domain`, `CC0`, etc.) in `assets\sources.json`, and never hotlink remote URLs inside `scenes.json`.

### Textbook Lecture Checklist & Local Terminal Commands
1. **Prep (`0 credits`):** Run `prep_textbook.py` to extract NCERT text, examples, answers, and page contact sheets into `_prep\`, and crop textbook figures / download & crop verified royalty-free web photos (Pixabay/Pexels first, Wikimedia fallback) into `assets\`:
   ```powershell
   python Source\engine\prep_textbook.py --subject Chemistry --chapter ch01 --pdf docs\Chemistry\Part-1\lech101.pdf --answers docs\Chemistry\Part-1\lech1an.pdf
   ```
2. **Author in Fresh Chat:** Author `scenes.json` and `narration.en.json` under `Output\textbook\<Subject>\<chXX_Chapter_Name>\` (omit `source_chapter_file`). Right after `intro`, include a **1–2 min `layout: "cinematic"` real-life bridge clip** connecting the chapter to real-world examples (cropped Pixabay/Pexels photos + animated `cinema_stage`/`mindmap_journey`) and fundamentals. Use `hook_mode: true` + `beat.diagram` switching + `table_panel` for concepts, and `layout: "single_page_exercise"` (one exact verbatim question copied as-is into both `prompt.question_line` and `narration.en.json` `segments.<id>.prompt` + full step-by-step solution per page; update/add a layout in `video_engine.py` if any question overflows) for every Intext & Exercise question. Then run:
   ```powershell
   python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --validate-only
   ```
3. **Render & Merge Locally (`0 credits`, auto-appends `Output\common\ThankYou.mp4`):**
   ```powershell
   python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --skip-existing --workers 3 --merge
   python Source\engine\prep_textbook.py --cleanup --subject Chemistry --chapter ch01
   ```
4. **Re-render a Single Edited Topic Clip & Re-merge:**
   ```powershell
   python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --only <clip_id> --merge
   ```

