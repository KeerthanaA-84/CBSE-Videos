"""Validate cleaned Maths JSON, full occurrence provenance and local evidence."""

import argparse
from collections import Counter
from pathlib import Path

from PIL import Image

from clean_maths_database import POLICY, ROOT, digest, fingerprint, load, question_groups, save


def contained_path(base, relative, allowed=None):
    path = (base / relative).resolve()
    if not path.is_relative_to((allowed or base).resolve()):
        raise ValueError(f"Path outside allowed database location: {relative}")
    return path


def validate(output):
    output = output.resolve()
    original_root = output.parent
    meta = load(output / "meta.json")
    original_meta = load(original_root / "meta.json")
    errors = []
    for descriptor in meta["files"]:
        path = contained_path(output, descriptor["path"])
        if digest(path) != descriptor["sha256"]:
            errors.append(f"{descriptor['path']}: file hash mismatch")
    if digest(original_root / "meta.json") != meta["source_meta_sha256"]:
        errors.append("Original source metadata hash mismatch")
    for file_field, hash_field in (
        ("reviewed_curation_file", "reviewed_curation_sha256"),
        ("cleanup_curation_file", "cleanup_curation_sha256"),
    ):
        path = contained_path(output, meta[file_field], original_root.parent)
        if digest(path) != meta[hash_field]:
            errors.append(f"{file_field}: curation hash mismatch")
    original_sources = {s["id"]: s for s in load(original_root / "sources.json")["sources"]}
    sources = {s["id"]: s for s in load(output / "sources.json")["sources"]}
    if sources != original_sources:
        errors.append("Source catalog differs from original provenance")
    originals = {
        q["id"]: q for paper in original_meta["papers"]
        for q in load(original_root / paper["file"])["questions"]
    }
    descriptors = load(output / "questions.json")["questions"]
    descriptor_lookup = {item["id"]: item for item in descriptors}
    if len(descriptor_lookup) != len(descriptors):
        errors.append("Duplicate canonical IDs in master index")
    for descriptor in descriptors:
        contained_path(output, descriptor["file"])
    groups = question_groups(output)
    if len({g["id"] for g in groups}) != len(groups):
        errors.append("Duplicate canonical records in chapter files")
    if set(descriptor_lookup) != {g["id"] for g in groups}:
        errors.append("Master question index does not match chapter records")
    chapters = {c["id"]: c for c in meta["chapters"]}
    if sorted(chapters) != [f"ch{i:02}" for i in range(1, 14)]:
        errors.append("Expected precisely ch01 through ch13")
    assets, occurrences, pages = {}, {}, {}
    seen_occurrences = Counter()
    ready_groups = ready_occurrences = 0
    for group in groups:
        identifier = group["id"]
        reference = descriptor_lookup.get(identifier)
        if not reference:
            continue
        members = group["source_occurrences"]
        if not members:
            errors.append(f"{identifier}: no source occurrences")
            continue
        if len(members) != group["deduplication"]["source_occurrence_count"]:
            errors.append(f"{identifier}: duplicate-group occurrence count mismatch")
        if reference["source_occurrence_ids"] != [o["id"] for o in members]:
            errors.append(f"{identifier}: master index lost source references")
        if group["question"] != members[0]["question"] or group["answer"] != members[0]["answer"]:
            errors.append(f"{identifier}: representative differs from first source")
        if group["deduplication"]["status"] == "exact_text_candidate_not_verified":
            if len({fingerprint(o) for o in members}) != 1:
                errors.append(f"{identifier}: nonidentical exact-text duplicate candidates")
            if "duplicate_equivalence_requires_visual_confirmation" not in group["review"]["flags"]:
                errors.append(f"{identifier}: unverified equivalence missing review flag")
        expected_flags = {flag for o in members for flag in o["review"]["flags"]}
        if not expected_flags <= set(group["review"]["flags"]):
            errors.append(f"{identifier}: source review flags suppressed")
        ready = group["review"]["video_ready"]
        if ready != (not group["review"]["flags"]) or ready != reference["video_ready"]:
            errors.append(f"{identifier}: inconsistent readiness")
        ready_groups += ready
        ready_occurrences += len(members) if ready else 0
        for occurrence in members:
            source_id = occurrence["id"]
            seen_occurrences[source_id] += 1
            occurrences[source_id] = (group, occurrence)
            original = originals.get(source_id)
            if not original:
                errors.append(f"{identifier}: unknown original occurrence {source_id}")
                continue
            for field in ("paper_id", "year", "exam_term", "paper_code", "series_group", "set",
                          "question_number", "section", "marks", "question_type", "mcq_subtype"):
                if occurrence[field] != original[field]:
                    errors.append(f"{source_id}: altered source detail {field}")
            if occurrence["question"]["original_text"] != original["question"]["text"]:
                errors.append(f"{source_id}: original question transcription not preserved")
            if occurrence["answer"]["original_extracted_text"] != original["answer"]["text"]:
                errors.append(f"{source_id}: original answer transcription not preserved")
            if not set(occurrence["chapter"]["chapter_ids"]) <= set(chapters) | {"unclassified"}:
                errors.append(f"{source_id}: invalid chapter assignment")
            if POLICY.search(occurrence["answer"]["text"]):
                errors.append(f"{source_id}: evaluator-policy prose in official answer")
            answer = occurrence["answer"]
            options = answer["correct_options"]
            if not set(options) <= set("ABCD") or answer["correct_option"] != (
                options[0] if len(options) == 1 else None
            ):
                errors.append(f"{source_id}: inconsistent correct-option fields")
            if ready and occurrence["question_type"] == "mcq" and (
                len(occurrence["question"]["options"]) != 4 or not options
            ):
                errors.append(f"{source_id}: video-ready MCQ lacks four options or official answer")
            if occurrence["review"]["video_ready"] and occurrence["review"]["flags"]:
                errors.append(f"{source_id}: occurrence readiness suppresses blockers")
            for role in ("question", "answer"):
                content = occurrence[role]
                if not content["text"].strip() or not content["segments"]:
                    errors.append(f"{source_id}: empty {role}")
                role_sources = {s["id"]: s for s in occurrence[role + "_sources"]}
                if set(role_sources) != {s["source_id"] for s in content["segments"]}:
                    errors.append(f"{source_id}: {role} provenance incomplete")
                for descriptor in role_sources.values():
                    if descriptor != sources.get(descriptor["id"]):
                        errors.append(f"{source_id}: incomplete or altered source-paper descriptor")
                    if (descriptor["year"] != occurrence["year"]
                            or descriptor["paper_code"] != occurrence["paper_code"]):
                        errors.append(f"{source_id}: source year/set pairing mismatch")
                    if role == "answer" and descriptor["role"] != "Answers":
                        errors.append(f"{source_id}: answer not from marking scheme")
                segments = list(content["segments"])
                if role == "question" and content.get("shared_instructions"):
                    segments += content["shared_instructions"]["segments"]
                for segment in segments:
                    sid = segment["source_id"]
                    if sid not in sources:
                        errors.append(f"{source_id}: unknown evidence source {sid}")
                        continue
                    if sid not in pages:
                        page_file = contained_path(original_root, sources[sid]["extracted_pages_file"])
                        pages[sid] = {p["page"]: p for p in load(page_file)["pages"]}
                    page = pages[sid].get(segment["page"])
                    if not page:
                        errors.append(f"{source_id}: unknown physical source page")
                        continue
                    left, top, right, bottom = segment["bbox_pdf_points"]
                    if not (0 <= left < right <= page["width"] + .01
                            and 0 <= top < bottom <= page["height"] + .01):
                        errors.append(f"{source_id}: invalid source crop coordinates")
                    image = segment["image"]
                    if not image:
                        errors.append(f"{source_id}: missing local formula/diagram evidence")
                    elif image["path"] in assets and assets[image["path"]] != image:
                        errors.append(f"{source_id}: conflicting evidence image descriptors")
                    else:
                        assets[image["path"]] = image
    if set(seen_occurrences) != set(originals) or any(v != 1 for v in seen_occurrences.values()):
        errors.append("Every original occurrence must appear exactly once across canonical groups")
    index = load(output / "occurrence-index.json")["occurrences"]
    if set(index) != set(originals):
        errors.append("Occurrence index coverage mismatch")
    for identifier, (group, _) in occurrences.items():
        if identifier in index and (
            index[identifier]["question_id"] != group["id"]
            or index[identifier]["file"] != descriptor_lookup[group["id"]]["file"]
        ):
            errors.append(f"{identifier}: incorrect canonical occurrence pointer")
    for chapter in chapters.values():
        data = load(contained_path(output, chapter["file"]))
        primary = data["questions"]
        if any(g["primary_chapter"] != chapter["id"] for g in primary):
            errors.append(f"{chapter['id']}: incorrectly filed primary question")
        if primary != sorted(primary, key=lambda g: (0 if g["is_mcq"] else 1, g["marks"], g["id"])):
            errors.append(f"{chapter['id']}: MCQ/mark ordering incorrect")
        cross = data["cross_chapter_questions"]
        if any(r["id"] not in descriptor_lookup or chapter["id"] not in r["chapter_ids"] for r in cross):
            errors.append(f"{chapter['id']}: invalid cross-chapter reference")
        if len(primary) + len(cross) != chapter["question_groups"]:
            errors.append(f"{chapter['id']}: chapter group count mismatch")
    for relative, image in assets.items():
        path = contained_path(output, relative, original_root / "assets")
        if digest(path) != image["sha256"]:
            errors.append(f"{relative}: image hash mismatch")
        with Image.open(path) as evidence:
            if evidence.size != (image["width"], image["height"]):
                errors.append(f"{relative}: image dimensions mismatch")
    computed = {
        "chapters": len(chapters), "source_occurrences": len(seen_occurrences),
        "canonical_or_candidate_groups": len(groups), "video_ready_groups": ready_groups,
        "video_ready_occurrences": ready_occurrences,
        "unclassified_occurrences": sum(
            o["chapter"]["primary"] == "unclassified" for _, o in occurrences.values()
        ),
    }
    for name, value in computed.items():
        if meta["counts"][name] != value:
            errors.append(f"{name}: metadata count mismatch")
    if meta["production_ready"] != (ready_groups == len(groups)):
        errors.append("Production readiness is not supported by individual records")
    return {
        "valid": not errors, "validated_meta_sha256": digest(output / "meta.json"),
        "counts": computed, "verified_local_assets": len(assets),
        "validation_scope": "structure, coverage, provenance, assets and honest review gates; not mathematical certification",
        "errors": errors,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    report = validate(ROOT / "cleaned")
    save(ROOT / "cleaned" / "validation.json", report)
    print({key: value for key, value in report.items() if key != "errors"})
    for error in report["errors"][:30]:
        print("ERROR:", error)
    raise SystemExit(0 if report["valid"] else 1)
