"""Validate a completed database using only its JSON and local images, never PDFs."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from PIL import Image


def validate(directory):
    root = directory.resolve()

    def safe_path(relative):
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"Path escapes database: {relative}")
        return path

    def load(relative):
        return json.loads(safe_path(relative).read_text(encoding="utf-8"))

    meta = load("meta.json")
    sources = {source["id"]: source for source in load("sources.json")["sources"]}
    source_pages = {}
    errors, assets, records = [], {}, {}
    chapter_ids = {chapter["id"] for chapter in load("chapters.json")["chapters"]}
    for source in sources.values():
        pages = load(source["extracted_pages_file"])["pages"]
        source_pages[source["id"]] = {page["page"]: page for page in pages}
        if [page["page"] for page in pages] != source["included_pages"]:
            errors.append(f"{source['id']}: source-page references disagree")
        if source["role"] == "Questions" and any(
                re.search(r"[\u0900-\u097f]", line["text"])
                for page in pages for line in page["lines"]):
            errors.append(f"{source['id']}: non-English question-page text selected")
    if not meta["portable"] or meta["source_pdfs_required_for_consumption"]:
        errors.append("Metadata does not describe a completed portable build")
    for descriptor in meta["papers"]:
        relative = descriptor["file"]
        if hashlib.sha256(safe_path(relative).read_bytes()).hexdigest() != descriptor["sha256"]:
            errors.append(f"{relative}: shard hash mismatch")
        paper = load(relative)
        questions = paper["questions"]
        if len(questions) != paper["expected_question_count"]:
            errors.append(f"{relative}: question count mismatch")
        if [q["question_number"] for q in questions] != list(range(1, len(questions) + 1)):
            errors.append(f"{relative}: noncontiguous question numbering")
        if sum(q["marks"] for q in questions) != paper["maximum_marks"]:
            errors.append(f"{relative}: incorrect marks total")
        for issue in paper["sanity_issues"]:
            if issue["severity"] == "error":
                errors.append(f"{relative}: {issue}")
        for source_id in paper["source_ids"]:
            source = sources[source_id]
            if source["year"] != paper["year"] or source["paper_code"] != paper["paper_code"]:
                errors.append(f"{relative}: incorrect source-year/set pairing")
        for question in questions:
            identifier = question["id"]
            if identifier in records:
                errors.append(f"Duplicate question ID: {identifier}")
            records[identifier] = (relative, question)
            if question["year"] != paper["year"] or question["paper_code"] != paper["paper_code"]:
                errors.append(f"{identifier}: record/shard year or set mismatch")
            marks = question["marks"]
            if question["mark_category"] != (f"{marks}_mark" if marks == 1 else f"{marks}_marks"):
                errors.append(f"{identifier}: inconsistent marks category")
            if question["is_mcq"] != (question["question_type"] == "mcq"):
                errors.append(f"{identifier}: inconsistent MCQ category")
            if question["is_mcq"] and question["mcq_subtype"] not in {"single_correct", "assertion_reason"}:
                errors.append(f"{identifier}: missing MCQ subtype")
            if not set(question["chapter"]["chapter_ids"]) <= chapter_ids:
                errors.append(f"{identifier}: unknown chapter ID")
            expected_option = question["answer"]["correct_options"]
            if not set(expected_option) <= set("ABCD"):
                errors.append(f"{identifier}: invalid MCQ option")
            if question["answer"]["correct_option"] != (expected_option[0] if len(expected_option) == 1 else None):
                errors.append(f"{identifier}: inconsistent accepted-option fields")
            if question["review"]["video_ready"]:
                errors.append(f"{identifier}: unreviewed content incorrectly marked video-ready")
            for role in ("question", "answer"):
                content = question[role]
                if not content["text"].strip() or not content["segments"]:
                    errors.append(f"{identifier}: missing {role} content")
                for segment in content["segments"]:
                    source_id, page_number = segment["source_id"], segment["page"]
                    if source_id not in paper["source_ids"] or page_number not in source_pages[source_id]:
                        errors.append(f"{identifier}: invalid {role} source-page reference")
                        continue
                    page = source_pages[source_id][page_number]
                    left, top, right, bottom = segment["bbox_pdf_points"]
                    if not (0 <= left < right <= page["width"] + .01
                            and 0 <= top < bottom <= page["height"] + .01):
                        errors.append(f"{identifier}: invalid crop coordinates")
                    asset = segment["image"]
                    if not asset:
                        errors.append(f"{identifier}: missing portable {role} image")
                    else:
                        assets[asset["path"]] = asset
            context = question["question"].get("shared_instructions")
            if question["mcq_subtype"] == "assertion_reason" and not context:
                errors.append(f"{identifier}: missing original assertion/reason option instructions")
            if context:
                if not context["text"].strip() or question["question_number"] not in context["question_numbers"]:
                    errors.append(f"{identifier}: inconsistent assertion/reason context")
                for segment in context.get("segments", [context]):
                    if segment.get("image"):
                        assets[segment["image"]["path"]] = segment["image"]
                    else:
                        errors.append(f"{identifier}: missing shared-instruction image")
    for category, field in (("years", "year"), ("marks", "marks"),
                            ("question_types", "question_type"), ("chapters", None)):
        seen = Counter()
        for descriptor in meta[category]:
            index = load(descriptor["index_file"])
            if len(index["questions"]) != descriptor["question_count"]:
                errors.append(f"{descriptor['index_file']}: incorrect index count")
            for reference in index["questions"]:
                identifier = reference["id"]
                if identifier not in records:
                    errors.append(f"Unresolved index ID: {identifier}")
                    continue
                relative, question = records[identifier]
                seen[identifier] += 1
                if (reference["file"] != relative
                        or reference["question_number"] != question["question_number"]):
                    errors.append(f"{identifier}: incorrect index pointer")
                if field and question[field] != descriptor[field]:
                    errors.append(f"{identifier}: incorrect {category} filter")
                if not field and descriptor["id"] not in question["chapter"]["chapter_ids"]:
                    errors.append(f"{identifier}: incorrect chapter filter")
                for name in ("year", "paper_code", "marks", "is_mcq", "question_type"):
                    if reference[name] != question[name]:
                        errors.append(f"{identifier}: inconsistent index {name}")
        for identifier, (_, question) in records.items():
            expected = 1 if field else len(question["chapter"]["chapter_ids"])
            if seen[identifier] != expected:
                errors.append(f"{identifier}: missing/duplicate {category} index entries")
    for relative, asset in assets.items():
        path = safe_path(relative)
        if not path.is_file():
            errors.append(f"Missing image: {relative}")
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
            errors.append(f"Image hash mismatch: {relative}")
        with Image.open(path) as image:
            if image.size != (asset["width"], asset["height"]):
                errors.append(f"Image dimensions disagree: {relative}")
            image.verify()
    extraction = load("reports/extraction.json")
    for source in extraction["sources"]:
        if source["unresolved_numbers"]:
            errors.append(f"{source['source_id']}: missing extraction boundaries")
        if set(source["missing_numbers"]) != set(source["recovered_question_numbers"]):
            errors.append(f"{source['source_id']}: missing boundaries lack explicit recovery provenance")
        for number in source["recovered_question_numbers"]:
            matching = [question for _, question in records.values()
                        if question["question_number"] == number
                        and source["source_id"] == f"{question['paper_id']}-questions"]
            if len(matching) != 1 or not matching[0]["question"].get("recovery"):
                errors.append(f"{source['source_id']}: undocumented recovered prompt")
    sanity = load("reports/sanity-checks.json")
    for issue in sanity["issues"]:
        if issue["severity"] == "error":
            errors.append(str(issue))
    for sample in sanity["targeted_answer_checks"]:
        if sample["status"] != "passed":
            errors.append(f"Failed answer sanity sample: {sample['question_id']}")
    if len(records) != meta["counts"]["questions"]:
        errors.append("Metadata question count mismatch")
    report = {
        "status": "passed" if not errors else "failed",
        "source_pdfs_opened": 0, "questions_checked": len(records),
        "paper_shards_checked": len(meta["papers"]), "unique_images_checked": len(assets),
        "targeted_answer_checks": len(sanity["targeted_answer_checks"]),
        "checks": ["JSON parsing", "unique IDs", "complete question/answer content",
                   "source year/full-set/question pairing", "contiguous question numbering",
                   "printed exam-pattern marks totals", "all extraction boundaries present",
                   "marks and MCQ categories", "every filter index pointer and count",
                   "every image hash, dimensions and decoding", "source-page/crop references",
                   "all paper shard hashes", "targeted answer sanity samples"],
        "review_warnings": meta["counts"]["review_flags"], "errors": errors,
    }
    (root / "reports" / "validation.json").write_text(json.dumps(report, indent=2) + "\n",
                                                   encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in {"errors", "review_warnings"}}, indent=2))
    if errors:
        print(json.dumps(errors[:30], indent=2))
        raise SystemExit(1)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", choices=["Physics", "Maths"], required=True)
    args = parser.parse_args()
    validate(Path(__file__).resolve().parent.parent / args.subject / "database")


if __name__ == "__main__":
    main()
