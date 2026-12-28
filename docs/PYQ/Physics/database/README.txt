CBSE CLASS XII PHYSICS PYQ DATABASE
=================================

Start with meta.json. It connects the paper shards, chapter catalog, filter
indexes, source provenance and reports. All paths inside JSON are relative
to this database directory.

Coverage
--------
2022 Term II and 2023-2026 annual regular English Physics papers.
78 paper/set shards; 2,289 question occurrences, including 1,038 MCQs.
Questions repeated in different sets are intentionally retained per paper.
The supplied leph1ps.pdf and leph2ps.pdf define the chapter catalog.
Merged official marking PDFs are split by their internal full set codes.
The original PDF files were not moved or modified.

Portable contents
-----------------
papers/<year>/<full-code>.json:
  Complete question and official key text, source value-point steps, marks,
  section, year, term, series group, set, MCQ category and provisional chapters.
assets/:
  Local lossless WebP source crops for every question/answer segment and the
  shared assertion/reason option instructions. These preserve diagrams,
  formulas, tables and mark-column layouts that OCR cannot reliably describe.
chapters.json:
  Chapter names and topic listings from the supplied textbook contents.
indexes/:
  Separate chapter, year, marks and question-type JSON filters.
sources.json and source-pages/:
  Original hashes, paths, set/year provenance and positioned extracted text.
source-verification.json:
  Official CBSE archive comparisons and verification coverage.
curation.json:
  Reviewed row boundaries, image-only key-letter transcriptions and samples.
reports/:
  Extraction, answer sanity checks and standalone validation.

Keep the entire database folder together. PDFs, OCR caches and an internet
connection are NOT needed to consume it. A question's segments are ordered
across pages; render every segment, not just the first. Use the local crops
as the authoritative visual representation, particularly for equations.

Filtering example (Python, run from any directory)
-------------------------------------------------
import json
from pathlib import Path

root = Path(r"C:\AI-Projects\CBSE-Videos\docs\PYQ\Physics\database")
def read(name):
    return json.loads((root / name).read_text(encoding="utf-8"))

meta = read("meta.json")
chapter = next(x for x in meta["chapters"] if x["id"] == "ch09")
refs = read(chapter["index_file"])["questions"]
matches = [r for r in refs
           if r["year"] == 2025 and r["marks"] == 3 and not r["is_mcq"]]
shards = {r["file"]: read(r["file"]) for r in matches}
questions = [
    next(q for q in shards[r["file"]]["questions"] if q["id"] == r["id"])
    for r in matches
]

ch09 is Ray Optics and Optical Instruments. Change the chapter/year/marks or
is_mcq predicate as needed. question_type is mcq, very_short_answer,
short_answer, long_answer or case_based. mark_category is 1_mark, 2_marks,
etc. Assertion/reason MCQs have mcq_subtype=assertion_reason and retain their
original option instructions. To combine several chapter indexes, deduplicate
references by id. A question can carry more than one chapter tag.

Review before video publication
------------------------------
Every record remains needs_review and video_ready=false.
Chapter rules are provisional; unclassified is an explicit filter bucket,
not a guessed chapter. Inspect meta.json counts/review_flags for current totals.
correct_option may be null where OCR cannot safely read the official letter.
The complete original answer is still present in its local image segments.
Do not treat a null letter as an absent answer or infer a letter from the
reprinted question's options. Marking concessions require reading the crop.
answer.steps are source value-point lines, not newly authored teaching steps;
equations may span several OCR lines. Mark allocations retain raw key text.

Sanity checks verify structural completeness, year/full-code pairing, numbering,
printed marks totals, filter indexes, image hashes and a few independently
checked answers. They do not certify every official answer or OCR transcription.
Source verification states exactly which official archive members were checked;
it is not a claim that every source year was hash-verified.

Rebuilding (not required for consumption)
----------------------------------------
Shared tools are in ..\..\tools. Dependencies are in its requirements.txt.
Run from the repository root, supplying your own persistent cache location
and a local tessdata directory containing eng.traineddata:

python .\docs\PYQ\tools\extract_sources.py --subject Physics --cache C:\PYQ-cache\Physics --tessdata C:\tessdata --workers 2
python .\docs\PYQ\tools\build_database.py --subject Physics --cache C:\PYQ-cache\Physics
python .\docs\PYQ\tools\validate_database.py --subject Physics
python -m unittest discover -s .\docs\PYQ\tools -p "test_*.py"

Rebuilding needs the source PDFs; validation and normal database consumption
do not. --text-only is diagnostic and intentionally not a portable build.
