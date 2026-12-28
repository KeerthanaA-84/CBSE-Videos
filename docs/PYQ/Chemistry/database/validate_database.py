"""Validate the portable database without opening or requiring any source PDFs."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent


def load(relative):
    path = (ROOT / relative).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError(f"Path escapes database: {relative}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate():
    meta = load("meta.json")
    records, assets = {}, {}
    errors = []
    for descriptor in meta["papers"]:
        relative = descriptor["file"]
        path = ROOT / relative
        if hashlib.sha256(path.read_bytes()).hexdigest() != descriptor["sha256"]:
            errors.append(f"{relative}: shard hash mismatch")
        paper = load(relative)
        questions = paper["questions"]
        if len(questions) != paper["expected_question_count"]:
            errors.append(f"{relative}: question count mismatch")
        if [q["question_number"] for q in questions] != list(range(1, len(questions) + 1)):
            errors.append(f"{relative}: question numbering is not contiguous")
        if sum(q["marks"] for q in questions) != paper["maximum_marks"]:
            errors.append(f"{relative}: marks sum mismatch")
        for q in questions:
            if q["id"] in records:
                errors.append(f"Duplicate ID: {q['id']}")
            records[q["id"]] = (relative, q)
            if q["is_mcq"] != (q["question_type"] == "mcq"):
                errors.append(f"{q['id']}: inconsistent MCQ category")
            for role in ("question", "answer"):
                content = q[role]
                if not content["text"].strip() or not content["segments"]:
                    errors.append(f"{q['id']}: missing {role} content")
                for segment in content["segments"]:
                    asset = segment["image"]
                    if not asset:
                        errors.append(f"{q['id']}: missing portable {role} image")
                    else:
                        assets[asset["path"]] = asset
            context = q["question"]["shared_instructions"]
            if context:
                if context["image"]:
                    assets[context["image"]["path"]] = context["image"]
                else:
                    errors.append(f"{q['id']}: missing shared-instruction image")
            if not q["answer"]["steps"]:
                # Diagram-only answers are legitimate but require a usable local image.
                if not q["answer"]["segments"][0]["image"]:
                    errors.append(f"{q['id']}: no answer steps or image")
    for category, field in (
        ("years", "year"), ("marks", "marks"), ("question_types", "question_type"),
        ("chapters", None),
    ):
        seen = Counter()
        for descriptor in meta[category]:
            index = load(descriptor["index_file"])
            refs = index["questions"]
            if len(refs) != descriptor["question_count"]:
                errors.append(f"{descriptor['index_file']}: count mismatch")
            for ref in refs:
                if ref["id"] not in records:
                    errors.append(f"Unresolved ID in index: {ref['id']}")
                    continue
                relative, q = records[ref["id"]]
                seen[q["id"]] += 1
                if ref["file"] != relative or ref["question_number"] != q["question_number"]:
                    errors.append(f"Incorrect index pointer: {ref['id']}")
                if field and q[field] != descriptor[field]:
                    errors.append(f"{ref['id']}: wrong {category} index")
                if not field and descriptor["id"] not in q["chapter"]["chapter_ids"]:
                    errors.append(f"{ref['id']}: wrong chapter index")
        for identifier, (_, q) in records.items():
            expected = 1 if field else len(q["chapter"]["chapter_ids"])
            if seen[identifier] != expected:
                errors.append(f"{identifier}: missing/duplicate {category} index entries")
    for relative, asset in assets.items():
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            errors.append(f"Missing/nonportable image: {relative}")
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
            errors.append(f"Image hash mismatch: {relative}")
        with Image.open(path) as image:
            if image.size != (asset["width"], asset["height"]):
                errors.append(f"Image size mismatch: {relative}")
            image.verify()
    for source in load("sources.json")["sources"]:
        pages = load(source["extracted_pages_file"])["pages"]
        if [p["page"] for p in pages] != source["included_pages"]:
            errors.append(f"{source['id']}: source-page references disagree")
    if len(records) != meta["counts"]["questions"]:
        errors.append("Metadata question count mismatch")
    report = {
        "status": "passed" if not errors else "failed",
        "source_pdfs_opened": 0, "questions_checked": len(records),
        "paper_shards_checked": len(meta["papers"]), "unique_images_checked": len(assets),
        "checks": ["JSON parsing", "unique IDs", "complete question/answer content",
                   "contiguous numbering", "paper marks totals", "filter category consistency",
                   "all index pointers and counts", "all image hashes and image decoding",
                   "standalone source-page JSON references", "paper shard hashes"],
        "errors": errors,
    }
    (ROOT / "reports" / "validation.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps(report, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    validate()
