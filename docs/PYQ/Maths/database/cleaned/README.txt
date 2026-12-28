MATHEMATICS CHAPTER JSON - PREPARATION, NOT YET PUBLICATION CERTIFICATION
======================================================================

Start with meta.json. All 2,604 source question occurrences from the 78
2022-2026 papers are preserved. There are exactly 13 curriculum chapter files;
no occurrence is left without a chapter assignment. Many assignments remain
rule-based and must not be presented as manually verified.

Files and grouping
------------------
questions.json is the small master index. Each entry supplies its canonical
ID and file pointer, marks, years and ALL source occurrence IDs.
chapters\ch01.json ... ch13.json contain full primary question records.
Read questions in their stored order: MCQs first, then ascending marks.
cross_chapter_questions contains references for mixed-chapter internal choices.
Resolve these through the master file pointers, retaining the entire source
question and all choices. Deduplicate by canonical ID when combining indexes.
occurrence-index.json supports lookup by an original math-<paper>-qNN ID.

Every full question record contains source_occurrences. Each occurrence keeps:
- verified exam year and term, complete paper code, series group and set;
- question number, section, marks and question type;
- complete question_sources and answer_sources descriptors, including original
  PDF paths, SHA256 hashes, folder years and official year verification;
- source-specific question/answer text and ordered physical-page crop evidence;
- original extracted text, repaired official key value points and review flags;
- a cleanup change log and any explicitly source-checked prompt corrections.

Never replace the source_occurrences array with only a year list. Questions
can repeat within a year, across sets, and with differing marking concessions.
Read every source-specific answer when there is a key conflict or concession.

deduplication.status = reviewed_equivalent means equivalence was checked.
exact_text_candidate_not_verified is only a provisional convenience group:
all original source variants remain intact and visual confirmation is required.
There is no fuzzy merging. Signs, powers, option order and marks stay distinct.
Questions mentioning a graph/figure require matching image evidence even for
an automatic exact-text candidate. A singleton is not proof of uniqueness.

Paths and evidence
------------------
Master file pointers and all image paths are relative to this cleaned folder.
Image paths use ..\assets; keep the parent database and its assets together.
Original PDF original_path values are relative to the Maths subject directory.
extracted_pages_file values are relative to the original parent database.
These original source-location fields are provenance, not cleaned-file pointers.
Consumption and validation need only the JSON and local assets, not the PDFs.
Rebuilding requires the original PDFs but no extraction cache or internet.

Readiness
---------
production_ready is deliberately false while any group has review flags.
video_ready is a strict content gate, not a coverage or classification label.
Most formulas and answers still need manual source-image/mathematics review.
See review-queue.json for precise outstanding option, formula, concession,
chapter-confirmation and duplicate-equivalence issues.
The existing nine source-checked teaching items remain separately identified;
automated cleanup has NOT certified all other questions.

answer.steps are official marking-scheme value points, not automatically
invented explanations. Existing reviewed teaching_expansions are separately
labelled. Do not narrate uncertain OCR formulas or guess missing MCQ letters.
Question.options preserves this paper's actual assertion/reason directions;
never assume that option D has the same meaning in every source paper.

cleanup-report.json documents boundary repairs and before/after counts.
validation.json is checksum-bound to meta.json and checks coverage, provenance,
ordering, asset hashes, image dimensions and readiness consistency. Passing
validation is NOT mathematical certification.

Rebuild from the repository root:
python .\docs\PYQ\tools\clean_maths_database.py
python .\docs\PYQ\tools\validate_clean_maths_database.py
python -m unittest discover -s .\docs\PYQ\tools -p "test_*.py" -v

PPT generation is paused; the previous review-batch PPT was not regenerated.
