CBSE CLASS XII CHEMISTRY QUESTION BANK
====================================

START HERE
----------
Open meta.json. It connects the paper shards, chapter/year/marks/type indexes,
source catalogue, review reports and this guide.

The database is portable: copy this entire database directory, including assets.
Reading the database does NOT require the original PDFs, OCR data or Python
build tools. Question text, answer text and marking-key value-point lines are
inside the JSON. Lossless local WebP crops preserve diagrams, equations,
superscripts, structures, graphs and source layout.

CONTENTS
--------
papers\<year>\56-<series-group>-<set>.json
    One canonical shard per paper code/year. Each question occurrence includes
    both its question and its matching answer; indexes do not duplicate them.
indexes\chapters\<chapter-id>.json
indexes\years\<year>.json
indexes\marks\<marks>.json
indexes\question-types\<type>.json
    Small reference lists pointing to the canonical record by ID, file and
    question_number. Chapter indexes can contain the same occurrence when a
    question spans chapters. Other filter indexes partition the bank.
chapters.json
    Ten current chapters/topics extracted from lech1ps.pdf and lech2ps.pdf.
    Historical Surface Chemistry questions are kept separately, not silently
    assigned to a chapter in the supplied current contents.
sources.json
    Original filenames, SHA-256 hashes, internal codes and page selection.
    Original PDF paths are audit information ONLY, not runtime dependencies.
source-pages\<paper-id>-<questions-or-answers>.json
    Standalone English source-page text and positioned lines for extraction
    audit/recovery. Normal playback can use the paper shards and assets alone.
assets\<hash-prefix>\<sha256>.webp
    Content-addressed source crops, rendered at 144 dpi and losslessly encoded.
reports\sanity-checks.json
    Structural checks, source-year warnings, review counts and targeted
    question/answer scientific sanity samples.
reports\extraction.json
    Question/answer number anchors and any extraction gaps.
reports\validation.json
    Results of opening all shards, resolving all indexes, checking marks and
    verifying every referenced image/hash, without opening source PDFs.
curation.json
    Durable, targeted chapter corrections and sampled sanity findings.
    The builder preserves these rather than overwriting them with heuristics.

FILTER FIELDS
-------------
id                  Stable occurrence ID, e.g. chem-2025-56-4-1-q01
year                Integer examination year from the supplied directory
paper_code          Full code, e.g. 56/4/1
series_group        Middle component of the code, e.g. 4
set                 Final component, e.g. 1
exam_term           term_ii for the supplied 2022 papers; annual otherwise
section             A, B, C, D or E
marks               Numeric total marks of the whole numbered question
mark_category       1_mark, 2_marks, 3_marks, 4_marks or 5_marks
is_mcq              Boolean; true for top-level Section A MCQs
question_type       mcq, very_short_answer, short_answer, case_based, long_answer
mcq_subtype         single_correct or assertion_reason; null for non-MCQs
chapter.primary     Primary chapter ID
chapter.chapter_ids All candidate/applicable chapter IDs, including primary
review.status       needs_review until the content is publication-reviewed
review.video_ready  false; ingestion is not certification for publication

Marks and type describe the whole numbered question, not each case-study
subpart or each internal alternative. Answer mark_allocations preserve the
printed partial-mark expressions and their positions without guessing how
detached table cells align with every solution step.

QUESTION AND ANSWER CONTENT
---------------------------
question.text / answer.text contain extracted English content.
question.segments / answer.segments preserve source order and page boundaries.
Each segment has local text, image.path, source ID, PDF page number and crop
coordinates. Always resolve image.path relative to this database directory.
There is a source crop for EVERY segment, not just detected embedded pictures:
this also preserves diagrams drawn as vectors and formulas omitted by PDF text.

answer.steps are the key's value-point lines in reading order. They are NOT
newly invented solutions or a polished narration script. Some steps consist
mainly of images; in such cases use answer.segments[].image.path.
answer.mark_allocations retain the printed partial-mark strings.

For MCQs, answer.correct_options preserves one or more listed key letters.
answer.correct_option is populated only when exactly one letter is listed.
Do not treat a null correct_option as missing content: there may be multiple
accepted letters or an explicit key concession.
answer.has_marking_concession and answer.option_acceptance identify special
marking instructions. Read answer.text when this flag is true: some keys award
marks for attempting a misprinted question, not just for the listed letter.
Assertion/reason questions include shared_instructions text and a local image
of the paper's actual A-D definitions.

Native PDF text and OCR can both corrupt chemistry notation. The local images
are authoritative for visual fidelity. Some original papers/keys also contain
errors: source fidelity does not imply scientific correctness.

EXAMPLE: FILTER CHAPTER + YEAR + MARKS + NON-MCQ
-----------------------------------------------
Run this Python example from this database directory:

    import json
    from pathlib import Path

    root = Path.cwd()
    def load(relative):
        return json.loads((root / relative).read_text(encoding="utf-8"))

    meta = load("meta.json")
    chapter = next(c for c in meta["chapters"] if c["id"] == "ch03")
    refs = load(chapter["index_file"])["questions"]
    refs = [r for r in refs if r["year"] == 2025
            and r["marks"] == 3 and not r["is_mcq"]]
    loaded = {}
    for ref in refs:
        if ref["file"] not in loaded:
            loaded[ref["file"]] = load(ref["file"])
        q = loaded[ref["file"]]["questions"][ref["question_number"] - 1]
        print(q["id"], q["question"]["text"], q["answer"]["text"])
        for segment in q["answer"]["segments"]:
            print(root / segment["image"]["path"])

Use the year index for a year-wise video, the chapter index for a chapter-wise
video, or the marks/type indexes to avoid loading unrelated papers. A paper
shard is already ordered by question number; answer segments and steps are
ordered for presentation. Repeated questions in different sets are retained as
separate occurrences; counts are not counts of unique question wordings.

QUALITY AND COVERAGE
--------------------
The supplied batch covers 2022-2026. Only Term II was supplied for 2022, so that
year has 35-mark/12-question papers, not complete 70-mark annual papers.
2023 has 35 numbered questions; 2024-2026 have 33. Check meta.json for actual
per-year set counts; missing series numbers are not fabricated.

Automated checks confirm number coverage, pairing by year/code/question number,
internal key codes, duplicate files, marks totals and extractable MCQ letters.
Targeted scientific checks are listed individually in reports\sanity-checks.json.
They do not certify every answer key. Conflicting year labels in source
templates are reported and not silently corrected.

Most chapter assignments are keyword-based candidates with recorded evidence;
manual source-image corrections are explicitly distinguished. Review
multi-chapter and low-confidence assignments before selecting a video playlist.
All records remain needs_review because formulas, diagrams, OR branches and
partial marks have not all been manually proofread. Do not publish directly
from unreviewed OCR text.

BUILD / VERIFY
--------------
Only rebuilding needs the original PDFs. The completed database does not.
The build used local PyMuPDF/Tesseract English OCR; no PDFs were uploaded.
requirements.txt lists the Python dependencies if they need restoring.

Obtain eng.traineddata from the official tesseract-ocr/tessdata_fast repository
and put it in a local tessdata directory. Then, from this database directory:

    python extract_sources.py --cache C:\path\to\pdf-cache --tessdata C:\path\to\tessdata --workers 3 --ocr-mixed
    python build_database.py --cache C:\path\to\pdf-cache
    python -m unittest -v test_build_database
    python validate_database.py

The cache and tessdata can live outside this database; neither is needed for
consumption. OCR results are cached by source SHA-256. Mixed-image OCR is tuned
to the verified alternating Hindi/English layouts of these supplied papers.
The builder verifies the English page order rather than assuming language from
filename alone. Different future layouts may need an extraction-rule update.

The --no-images builder option is for diagnostic builds only; it overwrites
shards without image references and must not be used for a distributable build.
Always finish with a normal build and the standalone validator.

Keep the source PDFs separately if you want to rebuild. Delete neither the
assets directory nor its contents while using the finished database.
Respect the source owners' terms before publishing or redistributing material.
