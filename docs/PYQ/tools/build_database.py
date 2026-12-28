"""Build portable, English-only Physics or Maths PYQ JSON and image shards."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re

from PIL import Image
import pymupdf

from subjects import SUBJECTS, exam_pattern


SCHEMA_VERSION = "1.1.0"
LABEL = re.compile(r"^(?:Q\s*\.?\s*)?(\d{1,2})\s*(?:[.,)](?=\s|$|\()|\([A-Za-z]\)|$)", re.I)
SECTION_A = re.compile(r"\bSECTION\s*[-–—:]?\s*A\b", re.I)
ANSWER_TABLE_HEADER = re.compile(
    r"\s*(?:EXPECTED\s+(?:ANSWERS?|OUTCOMES?)(?:\s*/\s*VALUE\s*POINTS?)?"
    r"|(?:ANSWERS?\s*/\s*)?VALUE\s*POINTS?(?:\s*/\s*(?:EXPECTED\s+)?ANSWERS?)?"
    r"|SECTION\s*[-–—:]?\s*A)\s*", re.I,
)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(root, relative, value):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(target)
    return str(relative).replace("\\", "/")


def page_text(page):
    return "\n".join(line["text"] for line in page["lines"])


def rows(lines):
    grouped = []
    for line in sorted(lines, key=lambda item: (item["bbox"][1], item["bbox"][0])):
        if grouped and abs(grouped[-1][0] - line["bbox"][1]) < 3:
            grouped[-1][1].append(line)
        else:
            grouped.append((line["bbox"][1], [line]))
    return [" ".join(line["text"] for line in sorted(group, key=lambda item: item["bbox"][0]))
            for _, group in grouped]


def codes_in(text, prefix):
    return [f"{prefix}/{match[1]}/{match[2]}" for match in re.finditer(
        re.escape(prefix) + r"\s*[/_-]\s*([1-7])\s*[/_-]\s*([1-3])", text,
    )]


def answer_blocks(pages, prefix, filename):
    """Split merged keys at their internal full set codes, retaining PDF page numbers."""
    groups = defaultdict(list)
    name_codes = codes_in(filename, prefix)
    current = name_codes[0] if name_codes else None
    for page in pages:
        counts = Counter(codes_in(page_text(page), prefix))
        if counts:
            current = counts.most_common(1)[0][0]
        if not current:
            raise ValueError(f"No internal paper code before page {page['page']}: {filename}")
        groups[current].append(page)
    return dict(groups)


def select_pages(pages, role):
    if role == "Answers":
        for index, page in enumerate(pages):
            if any(ANSWER_TABLE_HEADER.fullmatch(line["text"]) for line in page["lines"]):
                return pages[index:], {"method": "answer_value_point_or_section_header",
                                       "start_page": page["page"]}
        raise ValueError("Answer table/section header not found")
    instructions = [page for page in pages
                    if re.search(r"General\s+Instructions|Read\s+the\s+following\s+instructions",
                                 page_text(page), re.I)]
    if not instructions:
        raise ValueError("English general-instructions page not found")
    start = max(instructions, key=lambda page: page["english_score"])["page"]
    selected = [page for page in pages if page["page"] >= start and page["page"] % 2 == start % 2]
    opposite = [page for page in pages if page["page"] >= start and page["page"] % 2 != start % 2]
    english, other = (sum(page["english_score"] for page in group)
                      for group in (selected, opposite))
    if english <= other * 1.4:
        raise ValueError(f"Uncertain bilingual page selection: {english} versus {other}; "
                         "requires explicit reviewed English page regions")
    return selected, {"method": "verified_alternating_bilingual_pages",
                      "english_instruction_page": start,
                      "english_score": english, "other_language_score": other}


def body_bottom(page, prefix):
    footers = [line["bbox"][1] for line in page["lines"]
               if (line["bbox"][1] > page["height"] * .8
                   and (codes_in(line["text"], prefix)
                        or re.search(r"P\s*\.?\s*T\s*\.?\s*O\b", line["text"], re.I)))
               or (line["bbox"][1] > page["height"] * .6
                   and re.match(r"^Page\s*[-:]?\s*\d", line["text"], re.I))]
    bottom = min(footers) - 2 if footers else page["height"] * .96
    return min(bottom, page.get("content_bottom", bottom))


def navigation_anchors(document, count):
    page = document[0]
    textpage = page.get_textpage()
    anchors = []
    for link in page.get_links():
        if link["kind"] != pymupdf.LINK_GOTO or "to" not in link:
            continue
        text = page.get_textbox(link["from"], textpage=textpage)
        match = re.match(r"\s*(\d{1,2})\s*\.", text)
        if match and 1 <= int(match[1]) <= count:
            anchors.append({
                "number": int(match[1]), "page": link["page"] + 1,
                "x": round(link["to"].x, 2), "y": round(link["to"].y, 2),
                "label": match[1], "method": "authored_pdf_question_navigation",
            })
    # Some official TOCs omit a question or repeat an internal-choice entry.
    # Keep authored destinations where available, then supplement using labels.
    unique = {}
    for anchor in anchors:
        unique.setdefault(anchor["number"], anchor)
    anchors = list(unique.values())
    if len(anchors) < count * .8:
        return []
    if [(a["page"], a["y"]) for a in anchors] != sorted((a["page"], a["y"]) for a in anchors):
        raise ValueError("PDF question-navigation destinations are not in reading order")
    return anchors


def image_row_top(page, x, y):
    images = [
        item["bbox"] for item in page.get_image_info()
        if x + 10 < item["bbox"][0] < page.rect.width * .4
        and item["bbox"][1] <= y + 8 < item["bbox"][3]
        and item["bbox"][3] - item["bbox"][1] < page.rect.height * .8
        and item["bbox"][2] - item["bbox"][0] > page.rect.width * .2
    ]
    return min((box[1] for box in images), default=y)


def refine_answer_anchors(document, anchors):
    result = []
    for anchor in anchors:
        page = document[anchor["page"] - 1]
        top = image_row_top(page, anchor["x"], anchor["y"])
        result.append({**anchor, "y": round(min(anchor["y"], top), 2)})
    return result


def refine_question_anchors(document, pages, anchors):
    def mathematical_fragment(line):
        text = "".join(span["text"] for span in line["spans"])
        text = re.sub(r"\b(?:sin|cos|tan|cot|sec|cosec|log|ln|exp|lim|det|adj)\b",
                      "", text, flags=re.I)
        return bool(text.strip()) and not re.search(r"[A-Za-z]{3,}", text)

    page_lookup = {page["page"]: page for page in pages}
    native_lines = {}
    for number in {anchor["page"] for anchor in anchors}:
        page = document[number - 1]
        native_lines[number] = [
            line for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
            if not any(re.search(r"[\u0900-\u097f]", span["text"]) for span in line["spans"])
        ]
    result = []
    for index, anchor in enumerate(anchors):
        page = page_lookup[anchor["page"]]
        top = anchor["y"]
        lower_limit = max(page.get("content_top", 0), anchor["y"] - 45)
        if index and anchors[index - 1]["page"] == anchor["page"]:
            lower_limit = max(lower_limit, (anchors[index - 1]["y"] + anchor["y"]) / 2)
        seeds = [
            line for line in native_lines[anchor["page"]]
            if anchor["x"] + 8 < line["bbox"][0] < page["width"] * .85
            and abs(line["bbox"][1] - anchor["y"]) <= 4
            and mathematical_fragment(line)
            and re.search(r"\d|[\u239b-\u23ad\uf0e6-\uf0fe\uf8eb-\uf8fe]",
                          "".join(span["text"] for span in line["spans"]))
        ]
        if not seeds:
            result.append(dict(anchor))
            continue
        while True:
            connected = [
                line["bbox"][1] for line in native_lines[anchor["page"]]
                if anchor["x"] + 8 < line["bbox"][0] < page["width"] * .85
                and lower_limit <= line["bbox"][1] < top
                and line["bbox"][3] >= top - 6
                and mathematical_fragment(line)
            ]
            if not connected:
                break
            top = min(connected)
        result.append({**anchor, "y": round(top, 2)})
    return result


def restore_native_answer_labels(document, pages):
    """Keep searchable PDF margin labels when full-page OCR loses or alters them."""
    candidates = []
    question_label = re.compile(r"(?:Q\s*\.?\s*)?\d{1,2}(?:\([a-z]\))?\.?", re.I)
    for page in pages:
        native = document[page["page"] - 1].get_text("dict")
        for block in native["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"]).strip()
                if line["bbox"][0] >= page["width"] * .2:
                    continue
                if (question_label.fullmatch(text)
                        or re.fullmatch(r"(?:Ans(?:wer)?|Sol(?:ution)?)\.?", text, re.I)
                        or re.fullmatch(r"A\s*\d{1,2}\s*\.(?:\([a-z]\))?", text, re.I)):
                    candidates.append((page["page"], {
                        "text": text, "bbox": [round(v, 2) for v in line["bbox"]],
                    }))
    columns = Counter(round(line["bbox"][0] / 4) for _, line in candidates
                      if question_label.fullmatch(line["text"])
                      and (line["text"].startswith("Q") or line["text"].endswith(".")))
    if not columns:
        return pages
    column = columns.most_common(1)[0][0] * 4
    result = []
    for page in pages:
        lines = list(page["lines"])
        for number, label in candidates:
            if number != page["page"] or abs(label["bbox"][0] - column) > 14:
                continue
            if not question_label.fullmatch(label["text"]):
                label["value_top"] = image_row_top(
                    document[number - 1], label["bbox"][0], label["bbox"][1],
                )
            lines = [line for line in lines if not (
                abs(line["bbox"][0] - label["bbox"][0]) < 5
                and abs(line["bbox"][1] - label["bbox"][1]) < 7
                and len(line["text"]) < 24
            )]
            lines.append(label)
        lines.sort(key=lambda line: (round(line["bbox"][1] / 3), line["bbox"][0]))
        result.append({**page, "lines": lines})
    return result


def find_anchors(pages, role, count, prefix):
    candidates = []
    for index, page in enumerate(pages):
        start = 0
        bottom = body_bottom(page, prefix)
        if index == 0:
            headers = [line["bbox"][1] for line in page["lines"]
                       if SECTION_A.search(line["text"])]
            if headers:
                start = headers[-1]
            elif role == "Questions":
                raise ValueError("First question page lacks SECTION A")
        for line in page["lines"]:
            text, box = line["text"], line["bbox"]
            if not (box[0] < page["width"] * .23
                    and start <= box[1] < bottom):
                continue
            label = text
            if "ocr" in page["extraction"]:
                label = re.sub(
                    r"^([lI]{1,2}|[lI]1|1[lI])(?=[.,)](?:\s|$))",
                    lambda match: "1" * len(match[1]), label,
                )
            match = LABEL.match(label)
            if not match or not 1 <= int(match[1]) <= count:
                continue
            if role == "Answers" and not re.fullmatch(
                r"(?:Q\s*\.?\s*)?\d{1,2}\s*\.?\s*(?:\([a-zA-Z]\))?\.?", text, re.I,
            ) and not re.match(r"^(?:Q\.?\s*)?\d{1,2}\.\s+\D", label):
                continue
            candidates.append({"number": int(match[1]), "page": page["page"],
                               "y": box[1], "x": box[0], "label": text})
    if not candidates:
        return [], []
    columns = defaultdict(set)
    for anchor in candidates:
        columns[round(anchor["x"] / 8)].add(anchor["number"])
    column = max(columns, key=lambda key: len(columns[key])) * 8
    filtered = [a for a in candidates if abs(a["x"] - column) <= 32]
    filtered.sort(key=lambda anchor: (anchor["page"], anchor["y"], anchor["x"]))
    # Find the longest increasing numbering run, rather than letting one stray
    # equation or instruction number prevent recovery of the rest of the paper.
    paths = []
    for index, anchor in enumerate(filtered):
        previous = [j for j in range(index) if filtered[j]["number"] < anchor["number"]]
        best = max(previous, key=lambda j: paths[j][0], default=None)
        own = 1 - abs(anchor["x"] - column) / 1000
        paths.append(((paths[best][0] if best is not None else 0) + own, best))
    end = max(range(len(filtered)), key=lambda index: paths[index][0])
    chosen = []
    while end is not None:
        chosen.append(filtered[end])
        end = paths[end][1]
    chosen.reverse()
    rejected = [anchor for anchor in candidates if anchor not in chosen]
    if role == "Answers":
        for anchor in chosen:
            page = next(page for page in pages if page["page"] == anchor["page"])
            displaced = [line["bbox"][1] for line in page["lines"]
                         if re.match(r"^\(?[A-Da-d]\)", line["text"])
                         and line["bbox"][0] > anchor["x"] + 15
                         and 0 < anchor["y"] - line["bbox"][1] <= 8]
            if displaced:
                anchor["y"] = min(displaced)
    return chosen, rejected


def normalized(text):
    return re.sub(r"\s+", " ", text.lower().replace("’", "'")
                  .replace("–", "-").replace("−", "-").replace("—", "-")
                  .replace("\uf0f2", "∫"))


def chapter_tags(question, answer, chapters):
    question, answer = normalized(question), normalized(answer)
    ranked = []
    for number, (_, terms) in enumerate(chapters, 1):
        matches, score = [], 0
        for term in set(terms):
            term = term.strip()
            pattern = r"(?<![a-z])" + re.escape(term)
            in_question = bool(re.search(pattern, question))
            if in_question or re.search(pattern, answer):
                score += (3 if len(term) >= 4 else 1) if in_question else 1
                matches.append({"term": term, "in": "question" if in_question else "answer"})
        if score:
            ranked.append((score, f"ch{number:02}", matches))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    primary = ranked[0][1] if ranked else "unclassified"
    selected = [entry[1] for entry in ranked if entry[0] >= max(3, ranked[0][0] * .6)]
    return {
        "primary": primary, "chapter_ids": selected or [primary],
        "method": "subject_keyword_rules", "confidence": "provisional" if ranked else "unclassified",
        "evidence": [{"chapter_id": chapter, "score": score, "matches": evidence}
                     for score, chapter, evidence in ranked],
        "review_required": True,
    }


SOLUTION_MARKER = re.compile(
    r"(?<![A-Za-z])(?:Ans(?:wer)?|Sol(?:ution)?)\s*(?:[.:](?=\s|$|\()|(?=\s+\(|$))", re.I,
)
NUMBERED_ANSWER = re.compile(r"^\s*A\s*\d{1,2}\s*\.\s*", re.I)


def is_solution_label(line, page_width):
    return bool(SOLUTION_MARKER.search(line["text"]) or (
        line["bbox"][0] < page_width * .2 and NUMBERED_ANSWER.match(line["text"])
    ))


def value_lines(segments):
    body = []
    for index, segment in enumerate(segments):
        for line in segment["lines"]:
            if re.search(r"assertion\s*[-–—]\s*reason.*(?:based|questions)", line["text"], re.I):
                break
            body.append((index, line))
        else:
            continue
        break
    marker = next(((index, line) for index, line in body
                   if is_solution_label(line, segments[index]["page_width"])), None)
    result = []
    for index, line in body:
        if marker and (index < marker[0]
                       or (index == marker[0] and line["bbox"][1] < min(
                           marker[1]["bbox"][1] - 6,
                           marker[1].get("value_top", marker[1]["bbox"][1]),
                       ))):
            continue
        if line["bbox"][0] > segments[index]["page_width"] * .88:
            continue
        if re.fullmatch(r"(?:Q\s*\.?\s*)?\d{1,2}\.?", line["text"], re.I) \
                and line["bbox"][0] < segments[index]["page_width"] * .15:
            continue
        result.append((index, line))
    return result


def answer_options(segments, require_marker=False):
    body = value_lines(segments)
    if require_marker and not any(is_solution_label(line, segments[index]["page_width"])
                                  for index, line in body):
        return []
    for _, line in body[:20]:
        # A parenthesized label is required: isolated OCR 'a' often comes from
        # a table border, and must never become an accepted answer.
        text = line["text"]
        marker = SOLUTION_MARKER.search(text)
        if marker and not re.match(r"^\s*\([A-Da-d]\)", text):
            text = text[marker.end():]
        text = NUMBERED_ANSWER.sub("", text, count=1)
        text = re.sub(r"^(?:Q\.?\s*)?\d{1,2}[.,]?\s+(?=\([A-Da-d]\))", "", text)
        match = re.match(r"^\s*\(\s*([A-Da-d])\s*\)"
                         r"(?:\s*(?:/|or|and)\s*\(?([A-Da-d])\)?)?", text)
        if match:
            return sorted({letter.upper() for letter in match.groups() if letter})
    return []


class Builder:
    def __init__(self, subject, cache, images):
        self.subject, self.spec, self.cache = subject, SUBJECTS[subject], cache
        self.root = Path(__file__).resolve().parent.parent / subject
        self.output, self.images = self.root / "database", images
        self.issues, self.details, self.render_cache, self.source_paths = [], [], {}, {}
        self.curation = load(self.output / "curation.json") if (self.output / "curation.json").exists() else {}
        if images and (self.output / "meta.json").exists():
            sources = {source["id"]: source["sha256"]
                       for source in load(self.output / "sources.json")["sources"]}
            for descriptor in load(self.output / "meta.json")["papers"]:
                for record in load(self.output / descriptor["file"])["questions"]:
                    for segment in record["question"]["segments"] + record["answer"]["segments"]:
                        if segment["image"]:
                            key = (sources[segment["source_id"]], segment["page"],
                                   tuple(segment["bbox_pdf_points"]))
                            self.render_cache[key] = segment["image"]

    def render(self, document, page, bbox, digest):
        key = digest, page, tuple(bbox)
        if key in self.render_cache and (self.output / self.render_cache[key]["path"]).exists():
            return self.render_cache[key]
        pixmap = document[page - 1].get_pixmap(
            matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(bbox), alpha=False,
        )
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", lossless=True, method=4)
        content = buffer.getvalue()
        sha = hashlib.sha256(content).hexdigest()
        relative = f"assets/{sha[:2]}/{sha}.webp"
        target = self.output / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        asset = {"path": relative, "sha256": sha,
                 "width": pixmap.width, "height": pixmap.height,
                 "kind": "lossless_source_crop_preserving_diagrams_and_formulas"}
        self.render_cache[key] = asset
        return asset

    def inventory(self):
        verification = load(self.output / "source-verification.json")
        verified = {(entry["role"], entry["sha256"]): entry
                    for entry in verification["verified_sources"]}
        entries, seen = [], set()
        for role in ("Questions", "Answers"):
            for path in sorted((self.root / role).rglob("*.pdf")):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if (role, digest) in seen:
                    self.issues.append({"severity": "info", "code": "identical_source_alias",
                                        "path": str(path.relative_to(self.root)), "sha256": digest})
                    continue
                seen.add((role, digest))
                folder_year = next(int(part) for part in path.relative_to(self.root).parts
                                   if re.fullmatch(r"20\d{2}", part))
                official = verified.get((role, digest))
                year = official["verified_exam_year"] if official else folder_year
                if year != folder_year:
                    self.issues.append({
                        "severity": "warning", "code": "officially_verified_year_correction",
                        "original_path": str(path.relative_to(self.root)),
                        "folder_year": folder_year, "verified_exam_year": year,
                    })
                data = load(self.cache / f"{digest}.json")
                if role == "Answers":
                    groups = answer_blocks(data["pages"], self.spec["prefix"], path.name)
                else:
                    codes = codes_in(path.name, self.spec["prefix"])
                    if not codes:
                        codes = codes_in(page_text(data["pages"][0]), self.spec["prefix"])
                    if not codes:
                        raise ValueError(f"No question-paper code in {path}")
                    groups = {codes[0]: data["pages"]}
                for code, block in groups.items():
                    source_id = f"{year}-{code.replace('/', '-')}-{role.lower()}"
                    regions = self.curation.get("english_page_regions", {}).get(source_id)
                    if regions:
                        page_lookup = {page["page"]: page for page in block}
                        pages = []
                        for region in regions:
                            page = page_lookup[region["page"]]
                            top, bottom = region["top"], region["bottom"]
                            pages.append({
                                **page, "content_top": top, "content_bottom": bottom,
                                "lines": [line for line in page["lines"]
                                          if top <= (line["bbox"][1] + line["bbox"][3]) / 2 < bottom],
                            })
                        selection = {"method": "manually_reviewed_english_regions", "regions": regions}
                    else:
                        try:
                            pages, selection = select_pages(block, role)
                        except ValueError as error:
                            raise ValueError(f"{path.name} ({code}): {error}") from error
                    source = {
                        "id": source_id,
                        "role": role, "year": year, "year_from_folder": folder_year,
                        "paper_code": code, "original_path": str(path.relative_to(self.root)).replace("\\", "/"),
                        "sha256": digest, "page_count": len(data["pages"]),
                        "merged_key": len(groups) > 1, "included_pages": [p["page"] for p in pages],
                        "page_selection": selection,
                        "official_verification": {
                            "status": "sha256_match" if official else "not_archive_hash_checked",
                            "archive_url": official["official_archive_url"] if official else None,
                            "archive_member": official["archive_member"] if official else None,
                        },
                    }
                    header_codes = codes_in("\n".join(page_text(p) for p in block[:3]), self.spec["prefix"])
                    source["internal_paper_codes"] = sorted(set(header_codes))
                    if code not in header_codes:
                        self.issues.append({"severity": "warning", "code": "internal_code_not_confirmed",
                                            "source_id": source["id"], "detected": sorted(set(header_codes))})
                    entries.append((year, code, role, path, pages, source))
        pairs = defaultdict(dict)
        for year, code, role, path, pages, source in entries:
            if role in pairs[year, code]:
                raise ValueError(f"Different PDFs claim the same {role}: {year} {code}")
            pairs[year, code][role] = (path, pages, source)
        for (year, code), pair in pairs.items():
            if set(pair) != {"Questions", "Answers"}:
                raise ValueError(f"Unpaired source: {year} {code} {list(pair)}")
        return pairs

    def catalog(self):
        contents = []
        for filename in self.spec["contents"]:
            with pymupdf.open(self.root / filename) as document:
                for page in document:
                    contents.append((filename, page.number + 1, page.get_text(sort=True)))
        catalog = []
        for number, (title, _) in enumerate(self.spec["chapters"], 1):
            topics, sources = [], []
            for filename, page, text in contents:
                if re.search(rf"(?m)^\s*{number}\.\d+\s", text):
                    sources.append({"filename": filename, "page": page})
                for match in re.finditer(rf"(?m)^\s*({number}\.\d+)\s+(.+?)\s+(\d+)\s*$", text):
                    topics.append({"number": match[1], "title": re.sub(r"\s+", " ", match[2]),
                                   "textbook_page": int(match[3])})
            if not sources:
                raise ValueError(f"Chapter {number} absent from provided textbook contents")
            catalog.append({"id": f"ch{number:02}", "number": number, "title": title,
                            "contents_sources": sources, "topics": topics,
                            "syllabus": "provided_2026_27_textbook_contents"})
        catalog.append({"id": "unclassified", "number": None, "title": "Needs chapter classification",
                        "contents_sources": [], "topics": [], "syllabus": "unclassified"})
        return catalog

    def segments(self, pages, anchors, document, source):
        result = defaultdict(list)
        page_index = {page["page"]: index for index, page in enumerate(pages)}
        for index, anchor in enumerate(anchors):
            following = anchors[index + 1] if index + 1 < len(anchors) else None
            first = page_index[anchor["page"]]
            last = page_index[following["page"]] if following else len(pages) - 1
            for page in pages[first:last + 1]:
                top = max(10, anchor["y"] - .5) if page["page"] == anchor["page"] else 18
                top = max(top, page.get("content_top", 0))
                bottom = body_bottom(page, self.spec["prefix"])
                if following and page["page"] == following["page"]:
                    bottom = min(bottom, following["y"] - .5)
                if bottom <= top + 2:
                    continue
                lines = [line for line in page["lines"]
                         if top <= (line["bbox"][1] + line["bbox"][3]) / 2 < bottom
                         and line["text"].strip().upper() != "HOME"]
                first_line = min((line["bbox"][1] for line in lines), default=top)
                last_line = max((line["bbox"][3] for line in lines), default=bottom)
                bbox = [12, round(max(page.get("content_top", 0),
                                     min(top - 8, first_line - 2)), 2),
                        round(page["width"] - 12, 2),
                        round(min(page.get("content_bottom", page["height"]),
                                  max(bottom, last_line + 1)), 2)]
                result[anchor["number"]].append({
                    "source_id": source["id"], "page": page["page"],
                    "page_width": page["width"], "bbox_pdf_points": bbox,
                    "extraction": page["extraction"], "lines": lines,
                    "text": "\n".join(rows(lines)),
                    "image": self.render(document, page["page"], bbox, source["sha256"])
                    if self.images else None,
                })
        return result

    def shared_instructions(self, pages, anchors, document, source, pattern):
        if pattern[0][4] != "mcq":
            return None
        last = pattern[0][1]
        first = last - (1 if self.subject == "Maths" else (2 if last == 18 else 3))
        start = next(anchor for anchor in anchors if anchor["number"] == first - 1)
        end = next(anchor for anchor in anchors if anchor["number"] == first)
        preceding = [
            (page, line) for page in pages for line in page["lines"]
            if (start["page"], start["y"]) <= (page["page"], line["bbox"][1])
            < (end["page"], end["y"])
        ]
        candidates = []
        for index, (_, line) in enumerate(preceding):
            following = normalized(" ".join(item[1]["text"] for item in preceding[index:index + 20]))
            if (re.search(r"\b(?:(?:for|from|in) questions?|following questions?|questions? (?:numbers?|no)|given below|read the|note)\b",
                          normalized(line["text"]))
                    and "assertion" in following and "reason" in following):
                candidates.append(index)
        if not candidates:
            raise ValueError(f"Missing assertion/reason option instructions: {source['id']}")
        header_page, header_line = preceding[candidates[-1]]
        segments = []
        for page in pages:
            if not header_page["page"] <= page["page"] <= end["page"]:
                continue
            top = header_line["bbox"][1] - 2 if page["page"] == header_page["page"] \
                else page.get("content_top", 18)
            bottom = end["y"] - .5 if page["page"] == end["page"] \
                else body_bottom(page, self.spec["prefix"])
            if bottom <= top:
                continue
            lines = [line for line in page["lines"]
                     if top <= (line["bbox"][1] + line["bbox"][3]) / 2 < bottom]
            bbox = [12, round(max(top, page.get("content_top", 0)), 2),
                    round(page["width"] - 12, 2), round(bottom, 2)]
            segments.append({
                "source_id": source["id"], "page": page["page"], "bbox_pdf_points": bbox,
                "text": "\n".join(rows(lines)),
                "image": self.render(document, page["page"], bbox, source["sha256"])
                if self.images else None,
            })
        return {"question_numbers": list(range(first, last + 1)),
                "text": "\n".join(segment["text"] for segment in segments),
                "segments": segments, "method": "original_english_option_instructions"}

    def records(self, year, code, grouped, pattern, context):
        records = []
        paper_id = f"{year}-{code.replace('/', '-')}"
        for number in range(1, pattern[-1][1] + 1):
            qsegments, asegments = grouped["Questions"][number], grouped["Answers"][number]
            identifier = f"{self.spec['id']}-{paper_id}-q{number:02}"
            recovery = self.curation.get("question_recoveries", {}).get(identifier)
            if recovery:
                qsegments = self.recover_prompt(asegments)
            qtext = "\n".join(segment["text"] for segment in qsegments)
            atext = "\n".join(segment["text"] for segment in asegments)
            answer_override = self.curation.get("answer_text_overrides", {}).get(identifier)
            if answer_override:
                atext = answer_override["text"]
            _, _, marks, section, kind = next(part for part in pattern if part[0] <= number <= part[1])
            # The final Term-II Maths question is explicitly case-study based.
            if self.subject == "Maths" and year == 2022 and number == 14:
                kind = "case_based"
            is_assertion = bool(context and number in context["question_numbers"])
            tags = chapter_tags(qtext, atext, self.spec["chapters"])
            override = self.curation.get("chapter_overrides", {}).get(identifier)
            if override:
                tags = {"primary": override["chapter_ids"][0],
                        "chapter_ids": override["chapter_ids"],
                        "method": "manual_source_review", "confidence": "high",
                        "evidence": [override["reason"]], "review_required": False}
            values = value_lines(asegments)
            correct = answer_options(asegments, require_marker=self.subject == "Maths") \
                if kind == "mcq" else []
            if answer_override:
                values = [(0, {"text": answer_override["text"]})]
                correct = re.findall(r"\(([A-D])\)", answer_override["text"])
            flags = ["text_and_formula_transcription_not_manually_verified"]
            if tags["review_required"]:
                flags.append("chapter_classification_not_manually_verified")
            if tags["primary"] == "unclassified":
                flags.append("chapter_unclassified")
            if any("ocr" in segment["extraction"] for segment in qsegments + asegments):
                flags.append("ocr_used_check_local_source_images")
            if kind == "mcq" and not correct:
                flags.append("mcq_key_option_requires_image_review")
            for role, segments in (("question", qsegments), ("answer", asegments)):
                if not segments:
                    flags.append(f"missing_{role}")
            concession = bool(re.search(
                r"full mark|printing error|award.*mark.*attempt|bonus|marks? to be awarded", atext, re.I,
            ))
            if concession:
                flags.append("marking_scheme_concession_or_printing_error")
            if recovery:
                flags.append("question_recovered_from_same_paper_key_prompt")
            records.append({
                "id": identifier, "paper_id": paper_id, "year": year,
                "exam_term": "term_ii" if year == 2022 else "annual",
                "paper_code": code, "series_group": int(code.split("/")[1]),
                "set": int(code.split("/")[2]), "question_number": number,
                "section": section, "marks": marks,
                "mark_category": f"{marks}_mark" if marks == 1 else f"{marks}_marks",
                "marks_basis": "question_paper_section_instructions",
                "question_type": kind, "is_mcq": kind == "mcq",
                "mcq_subtype": ("assertion_reason" if is_assertion else "single_correct")
                if kind == "mcq" else None,
                "language": "en", "chapter": tags,
                "question": {
                    "text": qtext,
                    "segments": [{key: value for key, value in segment.items() if key != "lines"}
                                 for segment in qsegments],
                    "has_internal_choice": bool(re.search(r"\bOR\b", qtext)),
                    "detected_mcq_options": sorted(set(re.findall(r"\(([A-D])\)", qtext.upper())))
                    if kind == "mcq" else [],
                    "shared_instructions": context if is_assertion else None,
                    "recovery": recovery,
                },
                "answer": {
                    "text": atext,
                    "transcription_override": answer_override,
                    "segments": [{key: value for key, value in segment.items() if key != "lines"}
                                 for segment in asegments],
                    "steps": [{"order": index + 1, "text": line["text"], "source_segment": segment}
                              for index, (segment, line) in enumerate(values)],
                    "steps_basis": "original_key_value_point_lines_not_newly_authored_solutions",
                    "correct_options": correct,
                    "correct_option": correct[0] if len(correct) == 1 else None,
                    "has_marking_concession": concession,
                    "option_acceptance": "consult_original_key_concession" if concession else "as_stated_in_key",
                    "mark_allocations": [
                        {"raw_text": line["text"], "source_segment": index,
                         "bbox_pdf_points": line["bbox"]}
                        for index, segment in enumerate(asegments) for line in segment["lines"]
                        if line["bbox"][0] > segment["page_width"] * .88
                        and re.search(r"[0-9½¼¾]", line["text"])
                    ],
                },
                "review": {
                    "status": "needs_review", "video_ready": False, "flags": flags,
                    "scientific_correctness": "not_exhaustively_verified",
                    "pairing": "verified_exam_year_full_paper_code_and_question_number",
                },
            })
        return records

    def recover_prompt(self, segments):
        recovered, found_marker = [], False
        for segment in segments:
            markers = [line["bbox"][1] for line in segment["lines"]
                       if re.match(r"^Ans(?:wer)?\b", line["text"], re.I)]
            bottom = min(markers) - .5 if markers else segment["bbox_pdf_points"][3]
            lines = [line for line in segment["lines"]
                     if (line["bbox"][1] + line["bbox"][3]) / 2 < bottom]
            if lines:
                bbox = [*segment["bbox_pdf_points"][:3], round(bottom, 2)]
                with pymupdf.open(self.source_paths[segment["source_id"]]) as document:
                    image = self.render(document, segment["page"], bbox,
                                        hashlib.sha256(Path(document.name).read_bytes()).hexdigest()) \
                        if self.images else None
                recovered.append({**segment, "bbox_pdf_points": bbox, "lines": lines,
                                  "text": "\n".join(rows(lines)), "image": image,
                                  "recovery": "reprinted_question_before_answer_marker"})
            if markers:
                found_marker = True
                break
        if not recovered or not found_marker:
            raise ValueError("Cannot safely isolate the reprinted question from its answer")
        return recovered

    def build(self):
        pairs = self.inventory()
        catalog = self.catalog()
        papers, sources, all_records = [], [], []
        indexes = {name: defaultdict(list) for name in ("chapters", "years", "marks", "question_types")}
        for (year, code), pair in sorted(pairs.items()):
            pattern = exam_pattern(self.subject, year)
            count, grouped, problems = pattern[-1][1], {}, []
            context = None
            paper_id = f"{year}-{code.replace('/', '-')}"
            for role, (path, pages, source) in pair.items():
                self.source_paths[source["id"]] = path
                if role == "Answers" and self.subject == "Maths":
                    with pymupdf.open(path) as document:
                        pages = restore_native_answer_labels(document, pages)
                anchors, rejected = find_anchors(pages, role, count, self.spec["prefix"])
                if role == "Answers" and year == 2026:
                    with pymupdf.open(path) as document:
                        navigation = navigation_anchors(document, count)
                    if navigation:
                        lookup = {anchor["number"]: anchor for anchor in anchors}
                        lookup.update({anchor["number"]: anchor for anchor in navigation})
                        anchors = sorted(lookup.values(), key=lambda anchor: (anchor["page"], anchor["y"]))
                        source["anchor_method"] = "authored_pdf_question_navigation"
                if role == "Answers" and self.subject == "Maths":
                    with pymupdf.open(path) as document:
                        anchors = refine_answer_anchors(document, anchors)
                elif role == "Questions" and self.subject == "Maths":
                    with pymupdf.open(path) as document:
                        anchors = refine_question_anchors(document, pages, anchors)
                for override in self.curation.get("anchor_overrides", {}).get(source["id"], []):
                    anchors = [anchor for anchor in anchors if anchor["number"] != override["number"]]
                    anchors.append(override)
                anchors.sort(key=lambda anchor: (anchor["page"], anchor["y"]))
                found = {anchor["number"] for anchor in anchors}
                missing = sorted(set(range(1, count + 1)) - found)
                recovered = [
                    number for number in missing if role == "Questions"
                    and f"{self.spec['id']}-{paper_id}-q{number:02}"
                    in self.curation.get("question_recoveries", {})
                ]
                unresolved = [number for number in missing if number not in recovered]
                if unresolved:
                    problems.append({"severity": "error", "code": f"missing_{role.lower()}",
                                     "question_numbers": unresolved})
                if recovered:
                    problems.append({"severity": "warning",
                                     "code": "prompt_recovered_from_same_paper_official_key",
                                     "question_numbers": recovered})
                self.details.append({"source_id": source["id"], "expected_count": count,
                                     "found_count": len(found), "missing_numbers": missing,
                                     "recovered_question_numbers": recovered,
                                     "unresolved_numbers": unresolved,
                                     "anchors": anchors, "rejected_anchors": rejected})
                with pymupdf.open(path) as document:
                    grouped[role] = self.segments(pages, anchors, document, source)
                    if role == "Questions":
                        context = self.shared_instructions(pages, anchors, document, source, pattern)
                relative = f"source-pages/{paper_id}-{role.lower()}.json"
                dump(self.output, relative, {"source_id": source["id"], "pages": pages})
                source["extracted_pages_file"] = relative
                sources.append(source)
            records = self.records(year, code, grouped, pattern, context)
            maximum_marks = sum((last - first + 1) * marks for first, last, marks, _, _ in pattern)
            expected_marks = (40 if self.subject == "Maths" else 35) if year == 2022 \
                else (80 if self.subject == "Maths" else 70)
            if maximum_marks != expected_marks:
                raise ValueError(f"Exam pattern does not total {expected_marks}: {paper_id}")
            relative = f"papers/{year}/{code.replace('/', '-')}.json"
            dump(self.output, relative, {
                "schema_version": SCHEMA_VERSION, "subject": self.subject,
                "paper_id": paper_id, "year": year, "paper_code": code,
                "maximum_marks": maximum_marks, "expected_question_count": count,
                "source_ids": [pair[role][2]["id"] for role in ("Questions", "Answers")],
                "sanity_issues": problems, "questions": records,
            })
            descriptor = {
                "paper_id": paper_id, "year": year, "paper_code": code, "file": relative,
                "question_count": count, "maximum_marks": maximum_marks,
                "sha256": hashlib.sha256((self.output / relative).read_bytes()).hexdigest(),
            }
            papers.append(descriptor)
            for record in records:
                ref = {"id": record["id"], "file": relative,
                       "question_number": record["question_number"],
                       "year": year, "paper_code": code, "marks": record["marks"],
                       "is_mcq": record["is_mcq"], "question_type": record["question_type"],
                       "chapter_ids": record["chapter"]["chapter_ids"]}
                for chapter in record["chapter"]["chapter_ids"]:
                    indexes["chapters"][chapter].append(ref)
                indexes["years"][year].append(ref)
                indexes["marks"][record["marks"]].append(ref)
                indexes["question_types"][record["question_type"]].append(ref)
            all_records.extend(records)
            self.issues.extend({"paper_id": paper_id, **problem} for problem in problems)
            print(f"{self.subject}: {paper_id}: {len(records)} questions; {len(problems)} extraction errors",
                  flush=True)
        descriptors = {}
        for category, groups in indexes.items():
            descriptors[category] = []
            for key, refs in sorted(groups.items()):
                directory = category.replace("_", "-")
                relative = f"indexes/{directory}/{key}.json"
                dump(self.output, relative, {"category": category, "value": key,
                                            "question_count": len(refs), "questions": refs})
                if category == "chapters":
                    item = {"id": key}
                else:
                    field = {"years": "year", "marks": "marks", "question_types": "question_type"}[category]
                    item = {field: key}
                descriptors[category].append({**item, "index_file": relative, "question_count": len(refs)})
        samples = []
        by_id = {record["id"]: record for record in all_records}
        for sample in self.curation.get("sanity_samples", []):
            record = by_id[sample["question_id"]]
            extracted = record["answer"]["correct_options"]
            expected = sample.get("expected_correct_options")
            passed = expected is None or extracted == expected
            samples.append({**sample, "extracted_correct_options": extracted,
                            "status": "passed" if passed else "failed"})
            if not passed:
                self.issues.append({"severity": "error", "code": "sanity_sample_failed",
                                    "question_id": record["id"], "expected": expected,
                                    "actual": extracted})
        counts = {
            "papers": len(papers), "questions": len(all_records),
            "mcq_questions": sum(record["is_mcq"] for record in all_records),
            "unclassified_questions": sum(record["chapter"]["primary"] == "unclassified"
                                         for record in all_records),
            "questions_by_year": dict(sorted(Counter(record["year"] for record in all_records).items())),
            "review_flags": dict(Counter(flag for record in all_records for flag in record["review"]["flags"])),
        }
        dump(self.output, "chapters.json", {"subject": self.subject, "chapters": catalog})
        dump(self.output, "sources.json", {"sources": sources})
        dump(self.output, "reports/extraction.json", {"sources": self.details})
        dump(self.output, "reports/sanity-checks.json", {
            "issues": self.issues, "targeted_answer_checks": samples,
            "scope": "Structural/source pairing checks plus explicitly listed manual samples; not exhaustive certification.",
        })
        dump(self.output, "meta.json", {
            "schema_version": SCHEMA_VERSION, "subject": self.subject,
            "subject_code": self.spec["code"], "board": "CBSE", "grade": 12,
            "language": "en", "generated_at": datetime.now(timezone.utc).isoformat(),
            "portable": bool(self.images), "source_pdfs_required_for_consumption": False,
            "entry_points": {"chapters": "chapters.json", "sources": "sources.json",
                             "source_verification": "source-verification.json",
                             "sanity_checks": "reports/sanity-checks.json",
                             "extraction": "reports/extraction.json",
                             "validation": "reports/validation.json"},
            "counts": counts, "papers": papers, **descriptors,
            "content_policy": {
                "questions_and_answers": "Stored in JSON text and local lossless image crops.",
                "answer_steps": "Original marking-key value points; not reconstructed teaching solutions.",
                "review": "OCR, equations, chapter tags and answer correctness require review before publication.",
                "scope": "English regular subject papers, not Applied Mathematics or separate visually-impaired papers.",
            },
        })
        print(json.dumps(counts, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", choices=list(SUBJECTS), required=True)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--text-only", action="store_true", help="Diagnostic build only; not portable or final")
    args = parser.parse_args()
    Builder(args.subject, args.cache, not args.text_only).build()


if __name__ == "__main__":
    main()
