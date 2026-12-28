"""Rebuild answer boundaries and prepare loss-aware, source-linked Maths JSON."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata

import pymupdf

from build_database import (
    Builder, answer_options, find_anchors, navigation_anchors, restore_native_answer_labels,
    refine_answer_anchors, refine_question_anchors, select_pages, value_lines,
)


ROOT = Path(__file__).resolve().parent.parent / "Maths" / "database"
SYMBOL_MAP = {
    "\uf022": "\u2200", "\uf024": "\u2203", "\uf027": "\u220b",
    "\uf02a": "\u2217", "\uf02d": "\u2212", "\uf040": "\u2245",
    "\uf05c": "\u2234", "\uf05e": "\u22a5",
    "\uf061": "\u03b1", "\uf062": "\u03b2", "\uf063": "\u03c7",
    "\uf064": "\u03b4", "\uf065": "\u03b5", "\uf066": "\u03c6",
    "\uf067": "\u03b3", "\uf068": "\u03b7", "\uf069": "\u03b9",
    "\uf06a": "\u03d5", "\uf06b": "\u03ba", "\uf06c": "\u03bb",
    "\uf06d": "\u03bc", "\uf06e": "\u03bd", "\uf06f": "\u03bf",
    "\uf070": "\u03c0", "\uf071": "\u03b8", "\uf072": "\u03c1",
    "\uf073": "\u03c3", "\uf074": "\u03c4", "\uf075": "\u03c5",
    "\uf076": "\u03d6", "\uf077": "\u03c9", "\uf078": "\u03be",
    "\uf079": "\u03c8", "\uf07a": "\u03b6",
    "\uf044": "\u0394", "\uf047": "\u0393", "\uf04c": "\u039b",
    "\uf050": "\u03a0", "\uf051": "\u0398", "\uf053": "\u03a3",
    "\uf057": "\u03a9",
    "\uf0a2": "\u2032", "\uf0a3": "\u2264", "\uf0a5": "\u221e",
    "\uf0ab": "\u2194", "\uf0ac": "\u2190", "\uf0ad": "\u2191",
    "\uf0ae": "\u2192", "\uf0af": "\u2193", "\uf0b0": "\u00b0",
    "\uf0b1": "\u00b1", "\uf0b3": "\u2265", "\uf0b4": "\u00d7",
    "\uf0b5": "\u221d", "\uf0b6": "\u2202", "\uf0b7": "\u2022",
    "\uf0b9": "\u2260", "\uf0ba": "\u2261", "\uf0bb": "\u2248",
    "\uf0bc": "\u2026", "\uf0bd": "\u23d0",
    "\uf0c6": "\u2205", "\uf0c7": "\u2229", "\uf0c8": "\u222a",
    "\uf0cc": "\u2282", "\uf0cd": "\u2286", "\uf0ce": "\u2208",
    "\uf0cf": "\u2209", "\uf0d1": "\u2207", "\uf0d5": "\u220f",
    "\uf0d6": "\u221a", "\uf0d7": "\u22c5", "\uf0d8": "\u00ac",
    "\uf0d9": "\u2227", "\uf0da": "\u2228", "\uf0db": "\u21d4",
    "\uf0dc": "\u21d0", "\uf0de": "\u21d2", "\uf0e0": "\u25ca",
    "\uf0e1": "\u2329", "\uf0e5": "\u2211",
    "\uf0e6": "\u239b", "\uf0e7": "\u239c", "\uf0e8": "\u239d",
    "\uf0e9": "\u23a1", "\uf0ea": "\u23a2", "\uf0eb": "\u23a3",
    "\uf0ec": "\u23a7", "\uf0ed": "\u23a8", "\uf0ee": "\u23a9",
    "\uf0ef": "\u23aa", "\uf0f1": "\u232a", "\uf0f2": "\u222b",
    "\uf0f3": "\u2320", "\uf0f4": "\u23ae", "\uf0f5": "\u2321",
    "\uf0f6": "\u239e", "\uf0f7": "\u239f", "\uf0f8": "\u23a0",
    "\uf0f9": "\u23a4", "\uf0fa": "\u23a5", "\uf0fb": "\u23a6",
    "\uf0fc": "\u23ab", "\uf0fd": "\u23ac", "\uf0fe": "\u23ad",
    "\uf049": "\u0399", "\uf055": "\u03a5", "\uf056": "\u03c2",
    "\uf0a1": "\u03d2", "\uf0b2": "\u2033", "\uf0be": "\u23af",
    "\uf0d0": "\u2220",
    "\uf8eb": "\u239b", "\uf8ec": "\u239c", "\uf8ed": "\u239d",
    "\uf8ee": "\u23a1", "\uf8ef": "\u23a2", "\uf8f0": "\u23a3",
    "\uf8f1": "\u23a7", "\uf8f2": "\u23a8", "\uf8f3": "\u23a9",
    "\uf8f4": "\u23aa", "\uf8f5": "\u23ae",
    "\uf8f6": "\u239e", "\uf8f7": "\u239f", "\uf8f8": "\u23a0",
    "\uf8f9": "\u23a4", "\uf8fa": "\u23a5", "\uf8fb": "\u23a6",
    "\uf8fc": "\u23ab", "\uf8fd": "\u23ac", "\uf8fe": "\u23ad",
}
for _code in " !#$%&()+,./0123456789:;<=>?[]_{}|~":
    SYMBOL_MAP.setdefault(chr(0xF000 + ord(_code)), _code)

POLICY = re.compile(
    r"evaluation (?:is to|should)|examiners? (?:are|should|must)|head[\s-]*examiner|"
    r"marking scheme should be followed|value points.*exhaustive|"
    r"supreme court|2012: civil appeal|evaluator.*(?:instruction|policy)", re.I,
)
HEADER = re.compile(
    r"^(?:MS[_\s-]*XII.*|65\s*/\s*\d\s*/\s*\d.*|Page\s*\d+|"
    r"SECTION\s*[-:\u2013\u2014]?\s*[A-E](?:\s*[:.]|\s*)|HOME)\s*$", re.I,
)
DIAGRAM = re.compile(r"\b(?:figure|diagram|shaded|graph|shown below)\b", re.I)
OPTION = re.compile(r"\(([A-D])\)", re.I)

# A task takes precedence over an incidental function occurring inside it.
RULES = [
    ("ch13", r"probab|random variable|bayes|binomial distribution|\bevents?\b|"
     r"(?:fair|two|three|pair of) dice|throw.*(?:die|dice)|"
     r"(?:draw|drawn|drawing).*(?:ball|card)|(?:toss|tossed|tossing).*coin"),
    ("ch12", r"linear programming|objective function|feasible region|corner point|"
     r"non.?negative constraints|subject to (?:the )?constraints|unbounded region|inequations?"),
    ("ch09", r"differential equation|integrating factor|general solution|particular solution|"
     r"arbitrary constants?|family of (?:curves|circles|parabolas)|order and degree"),
    ("ch08", r"area.*(?:bounded|enclosed|under the|between the|region|curve|parabola|ellipse)|"
     r"(?:region|shaded portion).*(?:bounded|enclosed|area)"),
    ("ch11", r"direction (?:cosines|ratios)|skew lines|shortest distance|"
     r"(?:equation|equations).*(?:straight line|the line|of a line)|"
     r"\blines?\b.*(?:parallel|perpendicular|intersect|passing|passes|coplanar)|"
     r"(?:distance|angle).*(?:two lines|the lines|a line)|"
     r"distance.*(?:[xyz][\s-]*axis|coordinate ax)|"
     r"(?:coordinate|co-ordinate).*(?:on (?:the |a )?line)|\bplane\b"),
    ("ch10", r"\bvector|\bscalar product|\bdot product|\bcross product|"
     r"position vector|parallelogram|collinear vectors|coplanar vectors"),
    ("ch04", r"determinant|\bdet\s*\(|\badjoint\b|\badj\s*[\s(]|cofactor|\bminor\b|"
     r"\bsingular\b|non.?singular|system of (?:linear )?equations|"
     r"(?:using|by).*(?:matrix|matrices).*(?:method|solve)|"
     r"(?:solve|solving).*(?:matrix|matrices)|area of (?:the |a )?triangle|"
     r"\|\s*[A-Z]\s*\|"),
    ("ch03", r"\bmatri(?:x|ces)\b|transpose|skew.?symmetric"),
    ("ch06", r"increasing|decreasing|local max|local min|maxima|minima|"
     r"maximum|minimum|greatest|least value|rate of (?:change|increase|decrease)|"
     r"related rates|same rate|growing|shrinking|rolle|mean value theorem|"
     r"tangent to|normal to (?:the|a) curve"),
    ("ch05", r"continuous|continuity|differentiab|differentiat|\bderivative|"
     r"with respect to|w\.?\s*r\.?\s*t\.?|chain rule|logarithmic differentiation"),
    ("ch07", r"integrat|\bintegral|\u222b|anti.?derivative|\bprimitive\b|"
     r"(?:^|[^a-z])d\s*x(?:[^a-z]|$)"),
    ("ch02", r"princip(?:al|le) (?:value|branch)|inverse trig|arcsin|arccos|arctan|"
     r"trigonometric functions.*inverse|inverse of (?:sin|cos|tan|cot|sec)|"
     r"graph.*(?:sin|cos|tan).*range|"
     r"(?:sin|cos|tan|cot|sec|cosec)\s*[\^~]?\s*\(?\s*[-\u2212\u2013]\s*1"),
    ("ch01", r"\b(?:reflexive|transitive|equivalence|biject|inject|surject)|"
     r"one[\s-]*(?:to[\s-]*)?one|\bonto\b|"
     r"(?:relation|relation r).*(?:defined|set|given)|"
     r"(?:a |an |the )?(?:binary |equivalence )?relation\s+(?:R|on)|invertible function"),
]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def question_groups(output):
    index = load(output / "questions.json")["questions"]
    if not index or "source_occurrences" in index[0]:
        return index
    files = dict.fromkeys(reference["file"] for reference in index)
    return [group for filename in files for group in load(output / filename)["questions"]]


def clean_text(text, question_number=None):
    text = unicodedata.normalize("NFC", text)
    changes = []
    mapped = Counter(character for character in text if character in SYMBOL_MAP)
    text = "".join(SYMBOL_MAP.get(character, character) for character in text)
    if mapped:
        changes.append({"kind": "adobe_symbol_unicode", "characters": {
            f"U+{ord(k):04X}": v for k, v in sorted(mapped.items())
        }})
    kept, removed = [], []
    for line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            continue
        if HEADER.fullmatch(line):
            removed.append(line)
        else:
            kept.append(line)
    if question_number and kept:
        kept[0] = re.sub(rf"^(?:Q\.?\s*)?{question_number}[.)]\s*", "", kept[0])
        if not kept[0]:
            kept.pop(0)
        kept = [re.sub(rf"^(?:Q\.?\s*)?{question_number}[.,)]\s+(?=[A-Za-z(])", "", line)
                for line in kept]
    if removed:
        changes.append({"kind": "removed_page_headers", "lines": removed})
    return "\n".join(kept), changes


def rule_chapter(text):
    text = re.sub(r"\s+", " ", text)
    patterns = dict(RULES)
    for chapter in ("ch13", "ch12", "ch09"):
        match = re.search(patterns[chapter], text, re.I)
        if match:
            return chapter, match.group()
    application = re.search(
        r"increas|decreas|local max|local min|maxima|minima|critical point|inflexion|"
        r"rate (?:of|at which)|same rate|(?:maximum|minimum).*(?:area|volume)|"
        r"rolle|mean value theorem|come to rest", text, re.I,
    )
    if application:
        return "ch06", application.group()
    area = re.search(patterns["ch08"], text, re.I)
    if area:
        return "ch08", area.group()
    derivative = re.search(patterns["ch05"], text, re.I)
    if derivative:
        return "ch05", derivative.group()
    integral = re.search(r"integrat|integral|\u222b|anti.?derivative|\bprimitive\b", text, re.I)
    if integral:
        return "ch07", integral.group()
    if (re.search(r"\bd\s*[\u00b22\u2032'\u2019]?\s*y\b", text)
            and re.search(r"\bd\s*x\b", text)):
        return "ch05", "symbolic derivative dy/dx or d2y/dx2"
    for chapter, pattern in RULES:
        match = re.search(pattern, text, re.I)
        if match:
            return chapter, match.group()
    return None, None


def classify(question, answer, original, override=None):
    if override:
        return {
            "primary": override["chapter_ids"][0], "chapter_ids": override["chapter_ids"],
            "method": "reviewed_chapter_override", "review_required": False,
            "evidence": override["reason"],
        }
    chapter, evidence = rule_chapter(question)
    method = "task_specific_question_rules"
    if not chapter:
        chapter, evidence = rule_chapter(answer)
        method = "task_specific_key_rules"
    if not chapter:
        chapter = original["primary"]
        method, evidence = "retained_provisional_source_tag", original.get("evidence", [])
    ids = [chapter]
    if re.search(r"\bOR\b", question):
        for choice in re.split(r"\bOR\b", question):
            other, _ = rule_chapter(choice)
            if other and other not in ids:
                ids.append(other)
    return {"primary": chapter, "chapter_ids": ids, "method": method,
            "review_required": True, "evidence": evidence}


def relative_assets(value):
    if isinstance(value, dict):
        return {key: ("../" + item if key == "path" and isinstance(item, str)
                      and item.startswith("assets/") else relative_assets(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [relative_assets(item) for item in value]
    return value


def option_blocks(text):
    matches = list(OPTION.finditer(text))
    matches = matches[-4:]
    if len(matches) != 4 or [match[1].upper() for match in matches] != list("ABCD"):
        return []
    return [{"label": match[1].upper(), "text": text[match.end():(
        matches[index + 1].start() if index + 1 < len(matches) else len(text)
    )].strip()} for index, match in enumerate(matches)]


def fingerprint(record):
    question = record["question"]
    # No case folding, fuzzy matching, sign/exponent flattening or algebraic rewriting.
    payload = {
        "text": re.sub(r"[ \t]+", " ", question["text"]).strip(),
        "shared_instructions": question.get("shared_instructions_text"),
        "marks": record["marks"], "question_type": record["question_type"],
        "mcq_subtype": record["mcq_subtype"],
    }
    if DIAGRAM.search(question["text"]):
        payload["diagram_evidence"] = [
            segment["image"]["sha256"] for segment in question["segments"] if segment["image"]
        ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def repair_answers(root, sources, builder):
    grouped, audit = {}, []
    for source in sources.values():
        if source["role"] != "Answers":
            continue
        original_pages = load(root / source["extracted_pages_file"])["pages"]
        pages, selection = select_pages(original_pages, "Answers")
        count = 14 if source["year"] == 2022 else 38
        path = root.parent / source["original_path"]
        if digest(path) != source["sha256"]:
            raise ValueError(f"Original PDF hash changed: {path}")
        with pymupdf.open(path) as document:
            pages = restore_native_answer_labels(document, pages)
            anchors, _ = find_anchors(pages, "Answers", count, "65")
            lookup = {anchor["number"]: anchor for anchor in anchors}
            if source["year"] == 2026:
                lookup.update({a["number"]: a for a in navigation_anchors(document, count)})
            lookup = {a["number"]: a for a in refine_answer_anchors(document, list(lookup.values()))}
            lookup.update({a["number"]: a for a in builder.curation.get(
                "anchor_overrides", {},
            ).get(source["id"], [])})
            anchors = sorted(lookup.values(), key=lambda a: a["number"])
            if [a["number"] for a in anchors] != list(range(1, count + 1)):
                raise ValueError(f"Incomplete answer boundaries: {source['id']}")
            positions = [(a["page"], a["y"]) for a in anchors]
            if positions != sorted(positions) or len(set(positions)) != count:
                raise ValueError(f"Non-monotone answer boundaries: {source['id']}")
            segments = builder.segments(pages, anchors, document, source)
        grouped[source["id"]] = segments
        audit.append({
            "source_id": source["id"], "page_selection": selection, "anchors": anchors,
            "question_count": count,
            "previous_first_page": source["included_pages"][0],
            "repaired_first_page": pages[0]["page"],
            "native_margin_labels_checked": True,
        })
    return grouped, audit


def repair_questions(root, sources, builder):
    extraction = {item["source_id"]: item for item in load(root / "reports" / "extraction.json")["sources"]}
    grouped, audit = {}, []
    for source in sources.values():
        if source["role"] != "Questions":
            continue
        path = root.parent / source["original_path"]
        if digest(path) != source["sha256"]:
            raise ValueError(f"Original PDF hash changed: {path}")
        pages = load(root / source["extracted_pages_file"])["pages"]
        original = extraction[source["id"]]["anchors"]
        with pymupdf.open(path) as document:
            anchors = refine_question_anchors(document, pages, original)
            positions = [(a["page"], a["y"]) for a in anchors]
            if positions != sorted(positions) or len(set(positions)) != len(positions):
                raise ValueError(f"Overlapping question boundaries: {source['id']}")
            grouped[source["id"]] = builder.segments(pages, anchors, document, source)
        audit.append({
            "source_id": source["id"], "anchors": anchors,
            "adjusted_question_starts": [
                {"number": after["number"], "page": after["page"],
                 "previous_y": before["y"], "current_y": after["y"]}
                for before, after in zip(original, anchors) if after["y"] < before["y"] - .1
            ],
        })
    return grouped, audit


def source_reference(record, sources):
    reference = {key: record[key] for key in (
        "id", "paper_id", "year", "exam_term", "paper_code", "series_group", "set",
        "question_number", "section", "marks", "question_type", "mcq_subtype",
    )}
    for role in ("question", "answer"):
        segment_sources = dict.fromkeys(s["source_id"] for s in record[role]["segments"])
        reference[role + "_sources"] = [deepcopy(sources[identifier]) for identifier in segment_sources]
    reference["question"] = record["question"]
    reference["answer"] = record["answer"]
    reference["chapter"] = record["chapter"]
    reference["review"] = record["review"]
    reference["cleanup"] = record["cleanup"]
    return reference


def prepare_record(record, segments, reviewed, chapter_overrides, question_segments=None,
                   question_override=None, answer_key_override=None):
    record = deepcopy(record)
    question, answer = record["question"], record["answer"]
    question["original_text"] = question["text"]
    if question_segments and not question.get("recovery"):
        question["text"] = "\n".join(segment["text"] for segment in question_segments)
        question["segments"] = [
            {key: value for key, value in segment.items() if key != "lines"}
            for segment in question_segments
        ]
    question["text"], qchanges = clean_text(question["text"], record["question_number"])
    if question_override:
        question["text"] = question_override["text"]
        question["transcription_override"] = question_override
        qchanges.append({"kind": "source_checked_prompt_correction", **question_override})
    if not question["text"].strip():
        raise ValueError(f"Empty cleaned question: {record['id']}")
    context = question.get("shared_instructions")
    question["shared_instructions_text"] = clean_text(context["text"])[0] if context else None
    if record["mcq_subtype"] != "assertion_reason":
        instruction = re.search(
            r"(?im)^(?:note\b|(?:in |for |from )?(?:the )?following questions?\b|"
            r"questions?\s+(?:numbers?|no\.?|\d)).*",
            question["text"],
        )
        if instruction:
            tail = question["text"][instruction.start():]
            if "assertion" in tail.lower() and "reason" in tail.lower():
                question["text"] = question["text"][:instruction.start()].strip()
                qchanges.append({"kind": "detached_following_assertion_directions", "text": tail})
    option_text = question["shared_instructions_text"] if (
        record["mcq_subtype"] == "assertion_reason"
    ) else question["text"]
    question["options"] = option_blocks(option_text or "") if record["is_mcq"] else []
    question["options_basis"] = (
        "this_papers_shared_assertion_reason_instructions"
        if record["mcq_subtype"] == "assertion_reason" else "question_option_labels"
    )
    values = value_lines(segments)
    repaired_text = "\n".join(segment["text"] for segment in segments)
    answer["original_extracted_text"] = answer["text"]
    answer["text"], achanges = clean_text(repaired_text)
    answer["segments"] = [
        {key: value for key, value in segment.items() if key != "lines"} for segment in segments
    ]
    correct = answer_options(segments, require_marker=True) if record["is_mcq"] else []
    answer["correct_options_basis"] = "official_value_point_label_extraction"
    if answer_key_override:
        if not record["is_mcq"] or not answer_key_override["correct_options"] or not set(
            answer_key_override["correct_options"],
        ) <= set("ABCD"):
            raise ValueError(f"Invalid source-checked MCQ override: {record['id']}")
        correct = answer_key_override["correct_options"]
        answer["source_checked_key"] = answer_key_override
        answer["correct_options_basis"] = "visual_official_key_check"
    answer["correct_options"] = correct
    answer["correct_option"] = correct[0] if len(correct) == 1 else None
    answer["steps"] = [
        {"index": index + 1, "text": clean_text(line["text"])[0],
         "source_segment": segment_index, "bbox_pdf_points": line["bbox"],
         "basis": "official_marking_scheme_value_point"}
        for index, (segment_index, line) in enumerate(values)
        if clean_text(line["text"])[0]
    ]
    answer["solution_text"] = "\n".join(step["text"] for step in answer["steps"])
    answer["steps_basis"] = "repaired_official_value_point_rows_not_authored_teaching"
    answer["mark_allocations"] = [
        {"raw": line["text"], "segment": index, "bbox_pdf_points": line["bbox"]}
        for index, segment in enumerate(segments) for line in segment["lines"]
        if line["bbox"][0] > segment["page_width"] * .87
        and re.fullmatch(r"[0-9\u00bd\u00bc\u00be+./= \u00d7\u2212-]+", line["text"])
    ]
    answer["has_marking_concession"] = bool(re.search(
        r"full marks?|printing error|award.*mark.*attempt|bonus|marks? to be awarded",
        answer["solution_text"], re.I,
    ))
    answer["option_acceptance"] = (
        "read_source_concession" if answer["has_marking_concession"]
        else "single_key_option" if len(correct) == 1
        else "multiple_key_options" if correct else "not_extracted"
    )
    override = chapter_overrides.get(record["id"])
    if reviewed:
        question["reviewed_display"] = {
            "text": "\n".join(line for frame in reviewed["question_frames"] for line in frame["body"]),
            "options": [{"label": chr(65 + i), "text": text}
                        for i, text in enumerate(reviewed.get("options", []))],
            "basis": "previous_source_checked_curation",
        }
        question["text"] = question["reviewed_display"]["text"]
        question["options"] = question["reviewed_display"]["options"]
        if record["is_mcq"]:
            answer["correct_option"] = reviewed["correct_option"]
            answer["correct_options"] = [reviewed["correct_option"]]
            answer["correct_options_basis"] = "previous_source_checked_curation"
            answer["option_acceptance"] = "source_checked_key_option"
        answer["reviewed_key_step_summary"] = reviewed["review"]["key_step_summary"]
        answer["teaching_expansions"] = reviewed["solution_frames"]
        override = {"chapter_ids": [reviewed["chapter_id"]],
                    "reason": "Previously source-checked chapter curation."}
    record["chapter"] = classify(question["text"], answer["text"], record["chapter"], override)
    flags = [] if reviewed else ["formula_and_answer_need_manual_source_review"]
    if not reviewed and any("ocr" in segment["extraction"]
                            for segment in question["segments"] + answer["segments"]):
        flags.append("ocr_formula_transcription_requires_visual_review")
    if record["chapter"]["primary"] == "unclassified":
        flags.append("chapter_unclassified")
    elif record["chapter"]["review_required"]:
        flags.append("chapter_assignment_requires_manual_confirmation")
    if record["is_mcq"] and len(question["options"]) != 4:
        flags.append("four_mcq_options_not_structurally_extracted")
    if record["is_mcq"] and not answer["correct_options"]:
        flags.append("official_mcq_option_not_extracted")
    if not answer["steps"]:
        flags.append("official_value_points_not_extracted")
    if answer["has_marking_concession"]:
        flags.append("official_concession_requires_review")
    if POLICY.search(answer["text"]):
        raise ValueError(f"Evaluator policy leaked into repaired answer: {record['id']}")
    unknown = sorted({f"U+{ord(c):04X}" for c in question["text"] + answer["text"]
                      if unicodedata.category(c) == "Co"})
    if unknown:
        flags.append("unmapped_private_use_symbols")
    record["review"] = {
        "status": "source_checked" if reviewed else "automatically_audited_needs_manual_review",
        "video_ready": not flags, "flags": flags, "unmapped_symbols": unknown,
        "answer_pairing": "verified_year_full_paper_code_and_question_number",
        "mathematical_correctness": (
            "previous_source_checked_curation" if reviewed else "not_manually_certified"
        ),
    }
    record["cleanup"] = {
        "question_text_changes": qchanges, "answer_text_changes": achanges,
        "answer_text_changed": record["answer"]["original_extracted_text"] != repaired_text,
        "answer_boundaries": "actual_key_table_then_native_labels_navigation_and_reviewed_overrides",
        "question_boundaries": "native_vertical_math_extent_including_superscripts_and_matrix_rows",
    }
    if answer_key_override:
        record["cleanup"]["source_checked_key_correction"] = answer_key_override
    if reviewed:
        record["cleanup"]["reviewed_curation_id"] = reviewed["id"]
        record["cleanup"]["reviewed_corrections"] = reviewed["review"]["corrections"]
    return relative_assets(record)


def build_groups(records, sources, reviewed_by_source, verified_duplicates=None):
    verified_duplicates = verified_duplicates or {}
    buckets = defaultdict(list)
    for record in records:
        reviewed = reviewed_by_source.get(record["id"])
        if reviewed:
            key = "reviewed", reviewed["id"]
        elif record["id"] in verified_duplicates:
            key = "verified_prompt", verified_duplicates[record["id"]]["id"]
        else:
            key = "exact_text", fingerprint(record)
        buckets[key].append(record)
    groups = []
    for (kind, key), members in buckets.items():
        members.sort(key=lambda q: (q["year"], q["paper_code"], q["question_number"]))
        representative = members[0]
        flags = sorted({flag for q in members for flag in q["review"]["flags"]})
        option_sets = {tuple(q["answer"]["correct_options"]) for q in members
                       if q["answer"]["correct_options"]}
        if len(option_sets) > 1:
            flags.append("source_key_options_disagree")
        if kind == "exact_text" and len(members) > 1:
            flags.append("duplicate_equivalence_requires_visual_confirmation")
        chapter_ids = sorted({ch for q in members for ch in q["chapter"]["chapter_ids"]})
        if len({q["chapter"]["primary"] for q in members}) > 1:
            flags.append("source_chapter_assignments_disagree")
        identifier = "math-" + key if kind != "exact_text" else "math-q-" + key[:20]
        groups.append({
            "id": identifier, "primary_chapter": representative["chapter"]["primary"],
            "chapter_ids": chapter_ids, "marks": representative["marks"],
            "question_type": representative["question_type"], "is_mcq": representative["is_mcq"],
            "mcq_subtype": representative["mcq_subtype"],
            "question": representative["question"], "answer": representative["answer"],
            "deduplication": {
                "status": ("reviewed_equivalent" if kind != "exact_text" and len(members) > 1
                           else "exact_text_candidate_not_verified" if len(members) > 1
                           else "single_occurrence"),
                "method": kind, "source_occurrence_count": len(members),
                "all_occurrences_preserved": True,
                "review_basis": (
                    verified_duplicates[members[0]["id"]]["basis"]
                    if kind == "verified_prompt" else None
                ),
            },
            "source_occurrences": [source_reference(q, sources) for q in members],
            "review": {"video_ready": not flags, "flags": sorted(set(flags)),
                       "status": "source_checked" if not flags else "needs_review"},
        })
    return sorted(groups, key=lambda g: (
        g["primary_chapter"], 0 if g["is_mcq"] else 1, g["marks"], g["id"],
    ))


def build(root=ROOT):
    output = root / "cleaned"
    metadata = load(root / "meta.json")
    source_meta_hash = digest(root / "meta.json")
    sources = {source["id"]: source for source in load(root / "sources.json")["sources"]}
    reviewed_path = root.parent / "PYQ" / "ppt" / "reviewed-content.json"
    reviewed = load(reviewed_path)
    if reviewed["source_meta_sha256"] != source_meta_hash:
        raise ValueError("Reviewed curation belongs to a different source database.")
    reviewed_by_source = {}
    for item in reviewed["items"]:
        for identifier in item["source_ids"]:
            if identifier in reviewed_by_source:
                raise ValueError(f"Duplicate reviewed occurrence: {identifier}")
            reviewed_by_source[identifier] = item
    curation_path = root / "cleanup-curation.json"
    curation = load(curation_path) if curation_path.exists() else {"chapter_overrides": {}}
    for group in curation.get("chapter_review_groups", []):
        for paper_id, numbers in group["paper_questions"].items():
            for number in numbers:
                identifier = f"math-{paper_id}-q{number:02}"
                if identifier in curation["chapter_overrides"]:
                    raise ValueError(f"Conflicting chapter reviews: {identifier}")
                curation["chapter_overrides"][identifier] = {
                    "chapter_ids": group["chapter_ids"], "reason": group["reason"],
                }
    builder = Builder("Maths", None, True)
    builder.output = root
    if (output / "questions.json").exists():
        for group in question_groups(output):
            for occurrence in group["source_occurrences"]:
                for role in ("question", "answer"):
                    for segment in occurrence[role]["segments"]:
                        asset = segment["image"]
                        if asset and asset["path"].startswith("../assets/"):
                            asset = {**asset, "path": asset["path"][3:]}
                            builder.render_cache[(
                                sources[segment["source_id"]]["sha256"], segment["page"],
                                tuple(segment["bbox_pdf_points"]),
                            )] = asset
    repaired, extraction_audit = repair_answers(root, sources, builder)
    repaired_questions, question_audit = repair_questions(root, sources, builder)
    records, classification_changes = [], []
    original_by_id = {}
    for paper in metadata["papers"]:
        if digest(root / paper["file"]) != paper["sha256"]:
            raise ValueError(f"Source paper shard hash changed: {paper['file']}")
        for original in load(root / paper["file"])["questions"]:
            original_by_id[original["id"]] = original
            answer_id = f"{original['paper_id']}-answers"
            question_segments = repaired_questions[f"{original['paper_id']}-questions"].get(
                original["question_number"],
            )
            if not question_segments and not original["question"].get("recovery"):
                raise ValueError(f"Missing repaired question: {original['id']}")
            record = prepare_record(original, repaired[answer_id][original["question_number"]],
                                    reviewed_by_source.get(original["id"]),
                                    curation["chapter_overrides"], question_segments,
                                    curation.get("question_overrides", {}).get(original["id"]),
                                    curation.get("answer_key_overrides", {}).get(original["id"]))
            records.append(record)
            if original["chapter"]["primary"] != record["chapter"]["primary"]:
                classification_changes.append({
                    "id": record["id"], "previous": original["chapter"]["primary"],
                    "current": record["chapter"]["primary"], "evidence": record["chapter"]["evidence"],
                })
    ids = {q["id"] for q in records}
    if (set(reviewed_by_source) - ids or set(curation["chapter_overrides"]) - ids
            or set(curation.get("question_overrides", {})) - ids
            or set(curation.get("answer_key_overrides", {})) - ids):
        raise ValueError("Curation references unknown source occurrences.")
    verified_duplicates = {}
    for group in curation.get("verified_duplicate_groups", []):
        if len(group["source_ids"]) < 2:
            raise ValueError(f"Duplicate review needs at least two occurrences: {group['id']}")
        for identifier in group["source_ids"]:
            if identifier not in ids or identifier in verified_duplicates or identifier in reviewed_by_source:
                raise ValueError(f"Invalid or overlapping duplicate review: {identifier}")
            verified_duplicates[identifier] = group
    groups = build_groups(records, sources, reviewed_by_source, verified_duplicates)
    covered = [o["id"] for group in groups for o in group["source_occurrences"]]
    if len(covered) != len(records) or len(set(covered)) != len(records) or set(covered) != ids:
        raise ValueError("Canonicalization lost or duplicated source occurrences.")
    chapters = [chapter for chapter in load(root / "chapters.json")["chapters"]
                if chapter["number"] is not None]
    if len(chapters) != 13:
        raise ValueError("Exactly 13 curriculum chapters are required.")
    def reference(group):
        return {
            "id": group["id"], "file": (
                f"chapters/{group['primary_chapter']}.json"
                if group["primary_chapter"] != "unclassified" else "unclassified.json"
            ), "marks": group["marks"], "is_mcq": group["is_mcq"],
            "question_type": group["question_type"], "primary_chapter": group["primary_chapter"],
            "chapter_ids": group["chapter_ids"],
            "years": sorted({o["year"] for o in group["source_occurrences"]}),
            "source_occurrence_ids": [o["id"] for o in group["source_occurrences"]],
            "video_ready": group["review"]["video_ready"],
        }
    save(output / "questions.json", {"schema_version": "1.1.0",
                                    "questions": [reference(group) for group in groups]})
    chapter_descriptors = []
    for chapter in chapters:
        chapter_groups = [group for group in groups if chapter["id"] in group["chapter_ids"]]
        refs = [reference(group) for group in chapter_groups]
        filename = f"chapters/{chapter['id']}.json"
        save(output / filename, {
            "chapter": chapter, "order": "MCQs_first_then_ascending_marks",
            "questions": [group for group in chapter_groups if group["primary_chapter"] == chapter["id"]],
            "cross_chapter_questions": [reference(group) for group in chapter_groups
                                        if group["primary_chapter"] != chapter["id"]],
        })
        chapter_descriptors.append({
            **chapter, "file": filename, "question_groups": len(refs),
            "source_occurrences": sum(len(r["source_occurrence_ids"]) for r in refs),
            "video_ready_groups": sum(r["video_ready"] for r in refs),
        })
    if any(group["primary_chapter"] == "unclassified" for group in groups):
        save(output / "unclassified.json", {
            "questions": [g for g in groups if g["primary_chapter"] == "unclassified"],
        })
    flags = Counter(flag for group in groups for flag in group["review"]["flags"])
    unclassified = [q for q in records if q["chapter"]["primary"] == "unclassified"]
    save(output / "review-queue.json", {
        "scope": "Not mathematical certification; unresolved records block production.",
        "by_flag": dict(sorted(flags.items())),
        "questions": [{"id": g["id"], "source_ids": [o["id"] for o in g["source_occurrences"]],
                       "flags": g["review"]["flags"]} for g in groups if g["review"]["flags"]],
        "chapter_review": [{
            "id": q["id"], "chapter": q["chapter"], "question": q["question"]["text"],
            "answer": q["answer"]["solution_text"],
        } for q in records if q["chapter"]["primary"] == "unclassified"
            or q["chapter"]["method"] == "retained_provisional_source_tag"],
    })
    save(output / "cleanup-report.json", {
        "source_occurrences": len(records), "canonical_or_candidate_groups": len(groups),
        "original_primary_unclassified": sum(
            q["chapter"]["primary"] == "unclassified" for q in original_by_id.values()
        ),
        "current_primary_unclassified": len(unclassified),
        "changed_answer_text_occurrences": sum(q["cleanup"]["answer_text_changed"] for q in records),
        "mcq_without_key_before": sum(q["is_mcq"] and not q["answer"]["correct_options"]
                                     for q in original_by_id.values()),
        "mcq_without_key_after": sum(q["is_mcq"] and not q["answer"]["correct_options"] for q in records),
        "classification_changes": classification_changes,
        "answer_extraction": extraction_audit,
        "question_boundary_repairs": question_audit,
        "review_flags_by_group": dict(sorted(flags.items())),
    })
    save(output / "sources.json", {"sources": list(sources.values())})
    save(output / "occurrence-index.json", {
        "occurrences": {o["id"]: {"question_id": g["id"], "file": reference(g)["file"],
                                 "primary_chapter": g["primary_chapter"],
                                 "chapter_ids": g["chapter_ids"]}
                        for g in groups for o in g["source_occurrences"]},
    })
    result = {
        "schema_version": "1.1.0", "subject": "Mathematics", "subject_code": "041",
        "board": "CBSE", "grade": 12, "years": sorted({q["year"] for q in records}),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_database_meta": "../meta.json", "source_meta_sha256": source_meta_hash,
        "reviewed_curation_file": "../../PYQ/ppt/reviewed-content.json",
        "reviewed_curation_sha256": digest(reviewed_path),
        "cleanup_curation_file": "../cleanup-curation.json",
        "cleanup_curation_sha256": digest(curation_path),
        "questions_file": "questions.json", "occurrence_index": "occurrence-index.json",
        "sources_file": "sources.json", "review_queue": "review-queue.json",
        "cleanup_report": "cleanup-report.json", "chapters": chapter_descriptors,
        "counts": {
            "chapters": 13, "papers": len(metadata["papers"]), "source_occurrences": len(records),
            "canonical_or_candidate_groups": len(groups),
            "reviewed_duplicate_groups": sum(g["deduplication"]["status"] == "reviewed_equivalent"
                                             for g in groups),
            "unverified_duplicate_candidates": sum(
                g["deduplication"]["status"] == "exact_text_candidate_not_verified" for g in groups
            ),
            "unclassified_occurrences": len(unclassified),
            "video_ready_groups": sum(g["review"]["video_ready"] for g in groups),
            "video_ready_occurrences": sum(len(g["source_occurrences"]) for g in groups
                                           if g["review"]["video_ready"]),
        },
        "production_ready": all(g["review"]["video_ready"] for g in groups),
        "content_policy": {
            "source_occurrence_coverage": "every input occurrence preserved exactly once",
            "deduplication": "reviewed equivalence or explicitly unverified exact-text candidates; no fuzzy merges",
            "formula_normalization": "NFC and known Adobe Symbol mappings only; never NFKC",
            "steps": "official key value points; teaching expansions separately labelled",
            "readiness": "never treat automated cleanup or classification as manual mathematics verification",
            "assets": "paths relative to cleaned root; retain parent database assets",
            "source_path_bases": {
                "original_path": "Maths subject directory (two levels above cleaned)",
                "extracted_pages_file": "original database (one level above cleaned)",
            },
            "original_sources": "unmodified; cleaned text and repaired key evidence are additive",
        },
    }
    result["files"] = [
        {"path": str(path.relative_to(output)).replace("\\", "/"), "sha256": digest(path)}
        for path in sorted(output.rglob("*.json")) if path.name not in {"meta.json", "validation.json"}
    ]
    save(output / "meta.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    result = build()
    print(json.dumps({"counts": result["counts"], "production_ready": result["production_ready"]}, indent=2))
