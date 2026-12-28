CBSE CLASS XII MATHEMATICS PYQ DATABASE
=====================================

For current chapter-wise PPT preparation, start with cleaned\meta.json.
That additive cleanup preserves the original evidence described below.
It contains all 13 chapter JSON files and complete repeat-question provenance,
but production_ready remains false until the outstanding content review is
finished. Do not equate complete coverage/classification with verified maths.

The original meta.json connects the paper shards, chapter catalog, filter
indexes, source provenance and reports. All JSON paths are relative to this
database directory. Keep this entire folder, including assets, together.

Cleaned chapter preparation layer
---------------------------------
cleaned\meta.json, questions.json and chapters\ch01.json ... ch13.json:
  Complete source-occurrence coverage, canonical/repeat-candidate pointers,
  full chapter records ordered MCQs first and then ascending marks.
  Cross-chapter internal-choice questions retain all alternatives and explicit
  references rather than silently dropping the other chapter's choice.
cleaned\occurrence-index.json:
  Every original occurrence maps exactly once to a canonical or candidate group.
  Each group's source_occurrences retains every source paper's verified year,
  folder year, full code, set, question number, marks, original PDF paths/hashes,
  original text, repaired answer, official value points and local source crops.
cleaned\cleanup-report.json, review-queue.json and validation.json:
  Repaired key-table boundaries, restored PDF margin labels, formula-preserving
  cleanup, explicit classification changes and unresolved publication blockers.
  Exact-text duplicates remain UNVERIFIED candidates unless source equivalence
  has actually been checked. Differing diagrams are not merged on OCR text.

The cleaned layer excludes evaluator-policy pages from answers, recognizes
numbered A1./A2. answer rows, and repairs reviewed matrix-row clipping.
Known Adobe Symbol characters use semantic Unicode; superscripts and signs
are preserved. This does not reconstruct every two-dimensional OCR formula.
Source-checked question corrections are in cleanup-curation.json. Original
paper shards, source-page extracts and PDFs remain unchanged.

See cleaned\README.txt for the consumer contract and readiness limitations.
Build and validate without an extraction cache or internet:
python .\docs\PYQ\tools\clean_maths_database.py
python .\docs\PYQ\tools\validate_clean_maths_database.py

Coverage and source corrections
-------------------------------
2022 Term II and 2023-2026 annual regular English Mathematics papers.
78 paper/set shards; 2,604 question occurrences, including 1,260 MCQs.
Applied Mathematics, Hindi-only and separate visually-impaired/B papers are
outside scope. Questions repeated in different sets remain separate occurrences.
The chapter catalog comes from lemh1ps.pdf and lemh2ps.pdf.

IMPORTANT: Official CBSE archive byte comparisons establish that the question
PDFs in the original Questions\2025 folder belong to exam year 2026, and those
in Questions\2026 belong to exam year 2025. The database uses the verified
exam years so each question matches its actual marking key. Original paths
and folder years remain in sources.json. No original PDFs were moved/modified.
Three byte-identical aliases in the 2024 question sources are not duplicated.

The official 2023 paper 65/2/2 has an unreadable compressed stream on English
page 23. Question 38 is recovered from the complete English question and
diagram reprinted in that SAME paper's official key, stopping before Ans.
The record, curation and reports document this recovery and its answer-source
provenance. No question was invented or translated.

The 2026 65/3 sets interleave English and Hindi within physical pages.
Reviewed English-only page regions preserve the original English formulas
without copying the Hindi questions.

Contents
--------
papers/<year>/<full-code>.json:
  Question text, official key text and source value-point steps; year, term,
  series group, set, section, numeric marks, mark_category, MCQ subtype and
  provisional chapter tags.
assets/:
  Local lossless WebP crops preserving every question/answer diagram, equation,
  table and shared assertion/reason option instruction. Render ALL ordered
  segments; a question or answer can continue across pages.
chapters.json and indexes/:
  Textbook chapters/topics and separate chapter/year/marks/question-type indexes.
sources.json, source-pages/ and source-verification.json:
  Original hashes, source coordinates, full-set pairing and official archive
  verification evidence, including the corrected years.
curation.json and reports/:
  Reviewed source boundaries, explicit prompt recovery, answer sanity checks,
  extraction coverage and standalone validation.

PDFs, the extraction cache and internet access are NOT needed later.
Use local images as the authoritative visual reference for formulas; extracted
text is searchable but is not a substitute for inspecting mathematical notation.

Combined filtering example (Python)
-----------------------------------
import json
from pathlib import Path

root = Path(r"C:\AI-Projects\CBSE-Videos\docs\PYQ\Maths\database")
def read(name):
    return json.loads((root / name).read_text(encoding="utf-8"))

meta = read("meta.json")
chapter = next(x for x in meta["chapters"] if x["id"] == "ch07")
refs = read(chapter["index_file"])["questions"]
matches = [r for r in refs
           if r["year"] == 2025 and r["marks"] == 3 and not r["is_mcq"]]
shards = {r["file"]: read(r["file"]) for r in matches}
questions = [
    next(q for q in shards[r["file"]]["questions"] if q["id"] == r["id"])
    for r in matches
]

ch07 is Integrals. Change the predicates for other years/marks/categories.
question_type is mcq, very_short_answer, short_answer, long_answer or case_based.
mark_category is 1_mark, 2_marks, etc. Assertion/reason MCQs retain their exact
source option instructions; do not assume the D option matches another subject.
When combining several chapter indexes, deduplicate references by id.

Review limitations
------------------
Every record remains needs_review and video_ready=false. Chapter rules are
provisional; uncertain records remain in the explicit unclassified bucket.
See meta.json counts/review_flags for current totals.
Some official MCQ letters are illegible to OCR: correct_option=null in these
cases, but the complete official key is still in the local image segments.
Never infer the key letter from reprinted question options. Read concession
notes in the source crop before publishing an accepted answer.
answer.steps are original value-point lines, not newly authored teaching
solutions. Equations can span several OCR lines; raw mark allocations are kept.
Validation checks completeness, source pairing, numbering, marks, all filter
pointers and local image integrity. Three independently checked answer samples
are recorded. This is not exhaustive mathematical certification.

Rebuilding (not needed to use the database)
-----------------------------------------
Shared tools/dependencies are in ..\..\tools. From the repository root, supply
a persistent cache folder and local tessdata containing eng.traineddata:

python .\docs\PYQ\tools\extract_sources.py --subject Maths --cache C:\PYQ-cache\Maths --tessdata C:\tessdata --workers 2
python .\docs\PYQ\tools\build_database.py --subject Maths --cache C:\PYQ-cache\Maths
python .\docs\PYQ\tools\validate_database.py --subject Maths
python -m unittest discover -s .\docs\PYQ\tools -p "test_*.py"

Rebuilding uses the original PDFs; validation and consumption do not.
--text-only produces diagnostic JSON, not the finished portable database.
