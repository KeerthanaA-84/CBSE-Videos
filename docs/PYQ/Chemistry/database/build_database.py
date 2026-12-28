"""Build a portable, indexed Chemistry question bank from the local extraction cache."""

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

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent
SCHEMA_VERSION = "1.0.0"
RENDER_CACHE = {}
DOCUMENT_HASHES = {}
CODE = re.compile(r"56[\s_/\-]+([1-7])[\s_/\-]+([1-3])")
QUESTION_NUMBER = re.compile(r"^(\d{1,2})[.,]\s*(?!\d)")
ANSWER_NUMBER = re.compile(r"^(\d{1,2})\.?\s*(?:\([a-zA-Z]\))?\.?(?:\s|$)")

CHAPTER_TERMS = {
    "ch01": [
        "raoult", "henry", "colligative", "osmotic", "osmosis", "isotonic",
        "freezing", "boiling point", "vapour pressure", "vapor pressure",
        "mole fraction", "molality", "molarity", "van't hoff", "vant hoff",
        "azeotrop", "ideal solution", "non-ideal", "nonideal", "solute",
        "solubility of gas", "mass percentage", "molar mass", "benzoic acid",
    ],
    "ch02": [
        "nernst", "kohlrausch", "kohlraush", "conductiv", "conductance",
        "electroly", "galvanic", "electrode", "electrochemical", "cell potential",
        "emf", "e.m.f", "fuel cell", "faraday", "corrosion", "battery",
        "batteries", "salt bridge", "gibbs", "cell constant", "standard potential",
        "zn2+", "cu2+", "electrical", "cell reaction",
    ],
    "ch03": [
        "rate of reaction", "rate of a reaction", "reaction rate", "rate law",
        "rate constant", "order of reaction", "order reaction", "order of a reaction",
        "first order", "first-order", "zero order", "zero-order", "second order",
        "half-life", "half life", "arrhenius", "activation energy", "molecularity",
        "kinetic", "rate equation", "pseudo", "rate =", "rate=",
        "rate expression", "rate of formation", "rate of disappearance",
        "reaction is of", "rate and", "reaction depends",
    ],
    "ch04": [
        "transition", "lanthan", "lanthanoid", "actinoid", "actinide",
        "d-block", "f-block", "d block", "f block", "d-and", "d and f",
        "kmno4", "k2cr2o7", "permanganate", "dichromate", "chromate",
        "manganate", "interstitial", "oxidation states", "alloy", "3d series",
        "3d-series", "contraction", "atomisation", "atomization",
    ],
    "ch05": [
        "coordination", "co-ordination", "ligand", "crystal field", "chelat",
        "complex ion", "complexes", "werner", "linkage isomer",
        "ambident", "polydent", "denticity", "spectrochemical", "ionisation isomer",
        "geometrical isomer", "optical isomer", "octahedral", "tetrahedral",
        "square planar", "[co", "[ni", "[fe", "[pt", "[cr", "[ag",
        "chlorido", "cyanido", "ammine", "oxalato", "cr(nh", "co(nh",
    ],
    "ch06": [
        "haloalkane", "haloarene", "haloaren", "alkyl halide", "aryl halide",
        "chlorobenzene", "bromobenzene", "chloroethane", "bromoethane",
        "bromobutane", "bromopropane", "chlorobutane", "chloropropane",
        "sn1", "sn2", "sn 1", "sn 2", "s n 1", "s n 2",
        "finkelstein", "swarts", "wurtz", "fittig", "ddt", "freon",
        "iodoform", "chloroform", "agcn", "kcn", "c4h9br", "c–x", "c-x",
        "c−x", "grignard", "racemi", "inversion", "dichloromethane",
    ],
    "ch07": [
        "phenol", "ether", "alcohol", "ethanol", "methanol", "propanol",
        "propan-1-ol", "propan-2-ol", "butan-1-ol", "williamson",
        "reimer", "kolbe", "anisole", "lucas", "dehydration",
        "hydroboration", "oxymercuration", "cresol",
    ],
    "ch08": [
        "aldehyde", "ketone", "carboxylic", "carbonyl", "ethanal", "propanal",
        "benzaldehyde", "acetaldehyde", "acetone", "propanone",
        "tollens", "tollen", "fehling", "cannizzaro", "aldol", "rosenmund",
        "clemmensen", "wolff", "kizhner", "hell-volhard", "hvz",
        "semicarbaz", "2,4-d", "butanone", "ethanoic", "formic",
        "acetic", "benzoic", "benzoyl", "acetyl chloride", "carbonyl",
        "nucleophilic addition", "but-2-enal", "stephen",
    ],
    "ch09": [
        "amine", "aniline", "diazoni", "diazoti", "diazot", "gabriel",
        "hoffmann", "hofmann", "hinsberg", "carbylamine", "sandmeyer",
        "gattermann", "p-nitroaniline", "basic strength", "basicity",
        "pkb", "nitrobenzene", "ethylamine", "methylamine", "ammonolysis",
        "c6h5nh2", "c2h5nh2", "ch3nh2",
    ],
    "ch10": [
        "biomolecul", "glucose", "fructose", "sucrose", "maltose", "lactose",
        "carbohydrate", "protein", "peptide", "vitamin", "nucleic",
        "nucleotide", "nucleoside", "dna", "rna", "amino acid", "amino-acid",
        "aminoacid", "enzyme", "glycosid", "starch", "cellulose",
        "denatur", "zwitter", "hormone", "glycogen", "ribose", "scurvy",
    ],
    "legacy-surface-chemistry": [
        "adsorption", "adsorbent", "adsorbate", "colloid", "lyophil",
        "lyophob", "hardy", "schulze", "schulz", "coagulat", "tyndall",
        "emulsion", "brownian", "peptiz", "peptis", "freundlich",
        "electrophoresis", "micelle", "gold number", "dialysis",
        "multimolecular", "macromolecular", "associated colloid",
    ],
}
CHAPTER_TERMS["ch01"] += [
    "high altitude", "dimerization", "tetramerization", "association",
    "dissociation in water", "kf", "molecular weight", "solubility of oxygen",
    "molal", "freezing", "dissolving ammonium", "isotonic", "osmotic",
    "mixing liquid", "negative deviation", "positive deviation", "a 1%",
]
CHAPTER_TERMS["ch02"] += [
    "eocell", "e cell", "spontaneous reaction", "electrode potential",
    "secondary cell", "lead storage", "daniell", "ionic solution", "charge",
    "e for", "fe2+", "ag+", "resistance", "salt bridge",
]
CHAPTER_TERMS["ch03"] += [
    "order of the reaction", "order would", "order of this", "orders with respect",
    "experimental rate", "average rate", "affected by catalyst", "log [r]",
    "energy of activation", "energies equal", "time taken for half",
    "activity of the element", "d[a]", "elementary reaction", "mbolecularity",
]
CHAPTER_TERMS["ch04"] += [
    "electronic configuration", "d-electrons", "3d-orbital", "3d5", "cuprous",
    "zr and hf", "atomic number", "atomic no", "oxidation state",
    "coloured in aqueous", "magnetic moment", "softest metal", "kmno",
    "mno", "mno4", "cr2o", "cr o", "cr o", "cr 2o", "cr 2 o",
    "chromium", "acidified", "cr3+", "sc3+", "cr2+", "cu / cu",
]
CHAPTER_TERMS["ch05"] += [
    "complex", "secondary valency", "[pd", "edta", "homoleptic",
]
CHAPTER_TERMS["ch06"] += [
    "chiral", "benzylic", "allylic", "vinylic", "vinyl halide", "monohalo",
    "bromopentane", "butyl chloride", "nucleophilic substitution",
    "dichlorobenzene", "trinitrochlorobenzene", "benzene in following",
    "halogen compounds", "bonded to x", "aqueous koh", "monohalo",
]
CHAPTER_TERMS["ch07"] += [
    "hydration", "nitrophenol", "methoxyphenol", "hydrogen bonding in ethanol",
    "magnesium bromide", "ch3ch2oh", "ch3oh", "c6h5oh", "roh", "och3",
    "oc2h5", "o–c", "o - ch", "o ch", "o c", "treated with hi",
    "reacts with hi", "reaction with hi", "reactivity towards hi",
    "och 3", "alkoxide",
]
CHAPTER_TERMS["ch08"] += [
    "acid strength", "strongest acid", "acidic strength", "pka", "cannizaro",
    "pentan", "butanal", "butanone", "self-condensation", "towards hcn",
    "monobasic acid", "ch3cooh", "ch3cho", "ch3coch3", "ch3cn",
    "ch3mgbr", "cooh", "salicylic acid", "nabh4", "oxobut", "butanone",
    "fluoroacetic", "chloroacetic", "most acidic",
]
CHAPTER_TERMS["ch09"] += [
    "least basic", "most basic", "strongest base", "more basic", "nh2",
    "anilinium", "nitromethane", "isocyanide", "sulphonyl", "insoluble in alkali",
    "benzenediazonium", "c6h5so2cl",
]


def dump(relative, value):
    path = OUT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)
    return relative


def paper_code(text):
    match = CODE.search(text)
    if not match:
        raise ValueError(f"No paper code found: {text}")
    return f"56/{match[1]}/{match[2]}"


def page_text(page):
    return "\n".join(line["text"] for line in page["lines"])


def body_bottom(page):
    candidates = []
    for line in page["lines"]:
        text, box = line["text"], line["bbox"]
        if box[1] > page["height"] * 0.80 and (
            CODE.search(text) or re.search(r"P\s*\.?\s*T\s*\.?\s*O", text)
            or re.search(r"P\s*a\s*g\s*e", text)
        ):
            candidates.append(box[1])
    return min(candidates) - 2 if candidates else page["height"] * .96


def select_pages(data, role):
    pages = data["pages"]
    if role == "Answers":
        starts = [
            i for i, page in enumerate(pages)
            if re.search(r"Q\s*\.?\s*N", page_text(page), re.I)
            and re.search(r"SECTION|VALUE\s*POINT|Value\s*points", page_text(page))
        ]
        if not starts:
            raise ValueError("Answer table header not found")
        return pages[starts[0]:], {"method": "answer_table_header"}
    instructions = [
        page for page in pages[1:]
        if re.search(r"General\s+Instructions", page_text(page), re.I)
        and "question" in page_text(page).lower()
    ]
    if not instructions:
        raise ValueError("English instructions page not found")
    start = instructions[0]["page"]
    parity = start % 2
    selected = [page for page in pages if page["page"] >= start
                and page["page"] % 2 == parity]
    opposite = [page for page in pages if page["page"] >= start
                and page["page"] % 2 != parity]
    english = sum(p["english_score"] for p in selected)
    other = sum(p["english_score"] for p in opposite)
    if english <= other * 1.4:
        raise ValueError(f"Uncertain bilingual page order: {english} vs {other}")
    return selected, {
        "method": "alternating_bilingual_pages",
        "english_instruction_page": start,
        "english_stopword_score": english,
        "other_language_stopword_score": other,
    }


def find_anchors(pages, role, count):
    regex = QUESTION_NUMBER if role == "Questions" else ANSWER_NUMBER
    candidates = []
    for page in pages:
        start_y = 0
        if page is pages[0] and role == "Questions":
            section_headers = [
                line["bbox"][1] for line in page["lines"]
                if re.fullmatch(r"SECTION\s*[-–—]?\s*A", line["text"], re.I)
            ]
            start_y = section_headers[-1] if section_headers else page["height"]
        for line in page["lines"]:
            box, text = line["bbox"], line["text"]
            if (box[0] > page["width"] * .16 or box[1] >= body_bottom(page)
                    or box[1] < start_y):
                continue
            match = regex.match(text)
            if not match or not 1 <= int(match[1]) <= count:
                continue
            if role == "Answers" and not re.fullmatch(
                r"\d{1,2}\.?\s*(?:\([a-zA-Z]\))?\.?\s*", text
            ):
                # Some tables join the label and the answer into one PDF line.
                if not re.match(r"^\d{1,2}(?:\([a-zA-Z]\))?\.\s", text):
                    continue
            candidates.append({
                "number": int(match[1]), "page": page["page"],
                "y": box[1], "x": box[0], "label": text,
            })
    if not candidates:
        return [], []
    mode = Counter(round(a["x"] / 8) for a in candidates).most_common(1)[0][0] * 8
    candidates = [a for a in candidates if abs(a["x"] - mode) <= 19]
    candidates.sort(key=lambda a: (a["page"], a["y"]))
    accepted, rejected = [], []
    current = 0
    for anchor in candidates:
        number = anchor["number"]
        if number == current or current < number <= current + 3:
            accepted.append(anchor)
            current = number
        else:
            rejected.append(anchor)
    if role == "Answers":
        for anchor in accepted:
            page = next(p for p in pages if p["page"] == anchor["page"])
            displaced_cells = [
                line["bbox"][1] for line in page["lines"]
                if re.match(r"^\(?[A-Da-d]\)?(?=[/\s,]|$)", line["text"])
                and line["bbox"][0] > anchor["x"] + 15
                and 0 < anchor["y"] - line["bbox"][1] <= 8
            ]
            if displaced_cells:
                anchor["y"] = min(displaced_cells)
    return accepted, rejected


def merge_lines(lines):
    rows = []
    for line in sorted(lines, key=lambda x: (x["bbox"][1], x["bbox"][0])):
        y = line["bbox"][1]
        if rows and abs(rows[-1][0] - y) < 3:
            rows[-1][1].append(line)
        else:
            rows.append((y, [line]))
    return [
        " ".join(line["text"] for line in sorted(row, key=lambda x: x["bbox"][0]))
        for _, row in rows
    ]


def render_crop(doc, page, bbox):
    cache_key = (DOCUMENT_HASHES[str(Path(doc.name))], page, tuple(bbox))
    cached = RENDER_CACHE.get(cache_key)
    if cached and (OUT / cached["path"]).is_file():
        return cached
    pix = doc[page - 1].get_pixmap(
        matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(bbox), alpha=False,
    )
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    buffer = io.BytesIO()
    image.save(buffer, format="WEBP", lossless=True, method=4)
    content = buffer.getvalue()
    sha = hashlib.sha256(content).hexdigest()
    relative = f"assets/{sha[:2]}/{sha}.webp"
    target = OUT / relative
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    asset = {
        "path": relative, "sha256": sha,
        "width": pix.width, "height": pix.height,
        "kind": "source_crop_including_all_diagrams_and_formulas",
    }
    RENDER_CACHE[cache_key] = asset
    return asset


def segments_for(pages, anchors, doc, source_id, images):
    grouped = defaultdict(list)
    page_index = {p["page"]: i for i, p in enumerate(pages)}
    for index, anchor in enumerate(anchors):
        following = anchors[index + 1] if index + 1 < len(anchors) else None
        first = page_index[anchor["page"]]
        last = page_index[following["page"]] if following else len(pages) - 1
        for page in pages[first:last + 1]:
            top = max(10, anchor["y"] - .5) if page["page"] == anchor["page"] else 18
            bottom = body_bottom(page)
            if following and page["page"] == following["page"]:
                bottom = min(bottom, following["y"] - .5)
            if bottom <= top + 2:
                continue
            lines = [
                line for line in page["lines"]
                if top <= (line["bbox"][1] + line["bbox"][3]) / 2 < bottom
            ]
            # Empty backs and scanner watermarks are not question continuations.
            if not lines or (page["english_score"] == 0 and not any(
                re.search(r"[A-Za-z]{3}", line["text"]) for line in lines
            )):
                continue
            left = 18
            right = page["width"] - 20
            crop_top = max(0, min(top - 8, min(l["bbox"][1] for l in lines) - 2))
            crop_bottom = min(page["height"], max(bottom, max(l["bbox"][3] for l in lines) + 1))
            bbox = [round(left, 2), round(crop_top, 2), round(right, 2), round(crop_bottom, 2)]
            asset = render_crop(doc, page["page"], bbox) if images else None
            grouped[anchor["number"]].append({
                "source_id": source_id, "page": page["page"],
                "bbox_pdf_points": bbox, "extraction": page["extraction"],
                "text": "\n".join(merge_lines(lines)),
                "lines": lines,
                "image": asset,
            })
    return grouped


def chapter_tags(question, answer):
    def normalized(text):
        return re.sub(r"\s+", " ", text.lower().replace("’", "'"))
    q, a = normalized(question), normalized(answer)
    ranked = []
    for chapter, terms in CHAPTER_TERMS.items():
        evidence = []
        score = 0
        for term in set(terms):
            pattern = r"(?<![a-z])" + re.escape(term)
            q_hit = bool(re.search(pattern, q))
            a_hit = bool(re.search(pattern, a))
            if q_hit or a_hit:
                evidence.append({"term": term, "in": "question" if q_hit else "answer"})
                score += 3 if q_hit else 1
        if score:
            ranked.append((score, chapter, evidence))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    if not ranked:
        return {
            "primary": "unclassified", "chapter_ids": ["unclassified"],
            "method": "keyword_rules", "confidence": "unclassified",
            "evidence": [], "review_required": True,
        }
    best = ranked[0][0]
    chosen = [item for item in ranked if item[0] >= max(3, best * .45)]
    if not chosen:
        chosen = ranked[:1]
    return {
        "primary": ranked[0][1],
        "chapter_ids": [item[1] for item in chosen],
        "method": "keyword_rules",
        "confidence": "medium" if best >= 6 else "low",
        "evidence": [
            {"chapter_id": chapter, "score": score, "matches": evidence}
            for score, chapter, evidence in ranked
        ],
        "review_required": True,
    }


def exam_pattern(year):
    if year == 2022:
        return [(1, 3, 2, "A", "very_short_answer"),
                (4, 11, 3, "B", "short_answer"), (12, 12, 5, "C", "case_based")]
    if year == 2023:
        return [(1, 18, 1, "A", "mcq"), (19, 25, 2, "B", "very_short_answer"),
                (26, 30, 3, "C", "short_answer"), (31, 32, 4, "D", "case_based"),
                (33, 35, 5, "E", "long_answer")]
    return [(1, 16, 1, "A", "mcq"), (17, 21, 2, "B", "very_short_answer"),
            (22, 28, 3, "C", "short_answer"), (29, 30, 4, "D", "case_based"),
            (31, 33, 5, "E", "long_answer")]


def steps_from(segments):
    steps = []
    for segment_index, segment in enumerate(segments):
        width = max(line["bbox"][2] for line in segment["lines"])
        label_right = max(
            (line["bbox"][2] for line in segment["lines"]
             if line["bbox"][0] < width * .18
             and re.fullmatch(r"\d{1,2}\.?\s*(?:\([a-zA-Z]\))?\.?", line["text"])),
            default=0,
        )
        body = [line for line in segment["lines"]
                if max(width * .14, label_right + 3) < line["bbox"][0] < width * .88]
        for text in merge_lines(body):
            steps.append({
                "order": len(steps) + 1,
                "text": text,
                "source_segment": segment_index,
            })
    return steps


def mark_allocations(segments):
    allocations = []
    for index, segment in enumerate(segments):
        width = max(line["bbox"][2] for line in segment["lines"])
        for line in segment["lines"]:
            if line["bbox"][0] > width * .88 and re.search(r"[0-9½¼¾]", line["text"]):
                allocations.append({
                    "raw_text": line["text"], "source_segment": index,
                    "bbox_pdf_points": line["bbox"],
                })
    return allocations


def detected_options(text):
    return sorted(set(re.findall(r"\(([A-Da-d])\)", text.upper())))


def answer_options(segments):
    if not segments:
        return []
    # Read the first value-point cell, not a roman/letter subpart lower down the key.
    lines = segments[0]["lines"]
    width = max(line["bbox"][2] for line in lines)
    label_right = max(
        (line["bbox"][2] for line in lines
         if line["bbox"][0] < width * .20 and re.fullmatch(r"\d{1,2}\.?", line["text"])),
        default=0,
    )
    for line in lines[:12]:
        if line["bbox"][0] <= label_right + 3:
            continue
        value = line["text"].strip()
        match = re.match(
            r"^\(?([A-Da-d])\)?(?:\s*/\s*\(?([A-Da-d])\)?)?(?=[.,\s/]|$)", value,
        )
        if match:
            return sorted({v.upper() for v in match.groups() if v})
    return []


def clean_segments(segments):
    return [{key: value for key, value in segment.items() if key != "lines"}
            for segment in segments]


def assertion_instructions(pages, doc, source_id, images):
    for page in pages:
        lines = page["lines"]
        for i, line in enumerate(lines):
            if not re.search(
                r"For\s+(?:Questions?|the\s+following\s+questions?)\b|Given below are",
                line["text"], re.I,
            ):
                continue
            selected = []
            for candidate in lines[i:]:
                if QUESTION_NUMBER.match(candidate["text"]):
                    break
                if candidate["bbox"][1] < body_bottom(page):
                    selected.append(candidate)
            text = "\n".join(merge_lines(selected))
            if "Assertion" not in text or "Reason" not in text:
                continue
            bbox = [18, max(0, line["bbox"][1] - 4),
                    page["width"] - 20, max(l["bbox"][3] for l in selected) + 3]
            return {
                "text": text,
                "image": render_crop(doc, page["page"], bbox) if images else None,
                "source_id": source_id, "page": page["page"],
                "bbox_pdf_points": bbox,
            }
    return None


def chapter_catalog():
    chapters = {}
    for filename in ("lech1ps.pdf", "lech2ps.pdf"):
        with pymupdf.open(ROOT / filename) as doc:
            for page in doc:
                text = page.get_text(sort=True)
                for line in text.splitlines():
                    match = re.match(r"Unit\s+(\d+)\s+(.+?)\s+(\d+)\s*$", line)
                    if match:
                        number = int(match[1])
                        chapters[f"ch{number:02}"] = {
                            "id": f"ch{number:02}", "number": number,
                            "title": re.sub(r"\s+", " ", match[2]).strip(),
                            "syllabus": "provided_2026_27_contents",
                            "contents_source": filename,
                            "contents_pdf_page": page.number + 1,
                            "textbook_start_page": int(match[3]),
                            "topics": [],
                        }
                for line in text.splitlines():
                    match = re.match(r"\s*(\d+)\.(\d+)\s+(.+?)\s+(\d+)\s*$", line)
                    if match and f"ch{int(match[1]):02}" in chapters:
                        chapters[f"ch{int(match[1]):02}"]["topics"].append({
                            "number": f"{match[1]}.{match[2]}",
                            "title": re.sub(r"\s+", " ", match[3]).strip(),
                            "textbook_page": int(match[4]),
                        })
    if len(chapters) != 10:
        raise ValueError(f"Expected ten chapters in supplied contents; got {len(chapters)}")
    chapters["legacy-surface-chemistry"] = {
        "id": "legacy-surface-chemistry", "number": None,
        "title": "Surface Chemistry", "syllabus": "historical_not_in_provided_contents",
        "topics": [],
    }
    chapters["unclassified"] = {
        "id": "unclassified", "number": None, "title": "Needs chapter classification",
        "syllabus": "unclassified", "topics": [],
    }
    return list(chapters.values())


def build(cache, images):
    previous_meta = OUT / "meta.json"
    if images and previous_meta.exists():
        old_sources = {
            s["id"]: s["sha256"]
            for s in json.loads((OUT / "sources.json").read_text(encoding="utf-8"))["sources"]
        }
        for descriptor in json.loads(previous_meta.read_text(encoding="utf-8"))["papers"]:
            previous = json.loads((OUT / descriptor["file"]).read_text(encoding="utf-8"))
            for record in previous["questions"]:
                segments = record["question"]["segments"] + record["answer"]["segments"]
                context = record["question"].get("shared_instructions")
                if context and "bbox_pdf_points" in context:
                    segments = segments + [context]
                for segment in segments:
                    if segment["image"]:
                        key = (old_sources[segment["source_id"]], segment["page"],
                               tuple(segment["bbox_pdf_points"]))
                        RENDER_CACHE[key] = segment["image"]
    pairs = defaultdict(dict)
    curation = json.loads((OUT / "curation.json").read_text(encoding="utf-8"))
    sources = []
    issues = []
    for role in ("Questions", "Answers"):
        for path in sorted((ROOT / role).rglob("*.pdf")):
            year, code = int(path.parent.name), paper_code(path.name)
            key = year, code
            if role in pairs[key]:
                raise ValueError(f"Duplicate {role} for {key}")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            DOCUMENT_HASHES[str(path)] = sha
            data = json.loads((cache / f"{sha}.json").read_text(encoding="utf-8"))
            source_id = f"{year}-{code.replace('/', '-')}-{role.lower()}"
            selected, selection = select_pages(data, role)
            source = {
                "id": source_id, "role": role, "year_from_folder": year,
                "paper_code": code, "original_path": str(path.relative_to(ROOT)),
                "sha256": sha, "page_count": len(data["pages"]),
                "included_pages": [p["page"] for p in selected],
                "page_selection": selection,
            }
            if role == "Answers":
                header = "\n".join(page_text(p) for p in data["pages"][:3])
                internal_codes = sorted(set(
                    f"56/{m[1]}/{m[2]}" for m in CODE.finditer(header)
                ))
                source["internal_paper_codes"] = internal_codes
                if code not in internal_codes:
                    issues.append({
                        "severity": "warning", "code": "internal_paper_code_not_confirmed",
                        "source_id": source_id, "detected": internal_codes,
                    })
                printed_year_labels = [
                    match[0] for match in re.finditer(
                        r"(?:Examination[^\n]{0,20}|SCHEME\s+)(20\d{2})(?:\s*[-–/]\s*(\d{2,4}))?",
                        header, re.I,
                    )
                ]
                years = set()
                for label in printed_year_labels:
                    found = re.search(r"(20\d{2})(?:\s*[-–/]\s*(\d{2,4}))?", label)
                    start = int(found[1])
                    end = int(found[2]) if found[2] else start
                    if end < 100:
                        end += start // 100 * 100
                    years.add(end)
                years = sorted(years)
                source["printed_exam_years"] = years
                source["printed_year_labels"] = printed_year_labels
                if len(years) > 1:
                    issues.append({
                        "severity": "warning", "code": "conflicting_printed_years",
                        "source_id": source_id, "printed_years": years,
                        "note": "The original document contains inconsistent year labels; folder year retained.",
                    })
                elif years and year not in years and year - 1 not in years:
                    issues.append({
                        "severity": "warning", "code": "printed_year_differs_from_folder",
                        "source_id": source_id, "printed_years": years,
                    })
                elif years and year not in years:
                    issues.append({
                        "severity": "warning", "code": "previous_year_in_key_header",
                        "source_id": source_id, "printed_years": years,
                        "note": "May be an academic-session label or a stale template. Not silently corrected.",
                    })
            sources.append(source)
            pairs[key][role] = (path, data, selected, source)
    by_hash = defaultdict(list)
    for source in sources:
        by_hash[source["sha256"]].append(source["id"])
    for ids in by_hash.values():
        if len(ids) > 1:
            issues.append({"severity": "error", "code": "duplicate_source_files", "source_ids": ids})
    catalog = chapter_catalog()
    chapter_index = {c["id"]: [] for c in catalog}
    year_index, marks_index, type_index = defaultdict(list), defaultdict(list), defaultdict(list)
    shards, all_records = [], []
    extraction_details = []
    for (year, code), pair in sorted(pairs.items()):
        pattern = exam_pattern(year)
        expected_count = pattern[-1][1]
        paper_id = f"{year}-{code.replace('/', '-')}"
        problems = []
        if set(pair) != {"Questions", "Answers"}:
            raise ValueError(f"Unpaired source: {paper_id}")
        grouped = {}
        for role, (path, data, pages, source) in pair.items():
            anchors, rejected = find_anchors(pages, role, expected_count)
            found = sorted(set(a["number"] for a in anchors))
            missing = sorted(set(range(1, expected_count + 1)) - set(found))
            if missing:
                problems.append({
                    "severity": "error", "code": f"missing_{role.lower()}",
                    "question_numbers": missing,
                })
            extraction_details.append({
                "source_id": source["id"], "expected_count": expected_count,
                "found_count": len(found), "missing_numbers": missing,
                "anchors": anchors, "rejected_anchors": rejected,
            })
            with pymupdf.open(path) as doc:
                grouped[role] = segments_for(pages, anchors, doc, source["id"], images)
            # Keep all included source text as a standalone fallback, including anything
            # preceding a missed anchor. These files are not needed for normal playback.
            dump(f"source-pages/{paper_id}-{role.lower()}.json", {
                "source_id": source["id"],
                "pages": [{
                    "page": p["page"], "extraction": p["extraction"],
                    "width": p["width"], "height": p["height"],
                    "text": page_text(p), "lines": p["lines"],
                } for p in pages],
            })
            source["extracted_pages_file"] = f"source-pages/{paper_id}-{role.lower()}.json"
        qpath, _, qpages, qsource = pair["Questions"]
        with pymupdf.open(qpath) as doc:
            shared_instructions = assertion_instructions(qpages, doc, qsource["id"], images)
        records = []
        for number in range(1, expected_count + 1):
            qsegs, asegs = grouped["Questions"][number], grouped["Answers"][number]
            qtext = "\n".join(s["text"] for s in qsegs)
            atext = "\n".join(s["text"] for s in asegs)
            instruction_start = re.search(r"\bFor\s+questions?\b|Given below are", qtext, re.I)
            if instruction_start and "Assertion" in qtext[instruction_start.start():]:
                qtext = qtext[:instruction_start.start()].rstrip()
            _, _, marks, section, kind = next(
                part for part in pattern if part[0] <= number <= part[1]
            )
            tags = chapter_tags(qtext, atext)
            flags = ["text_and_formula_transcription_not_manually_verified",
                     "chapter_classification_not_manually_verified"]
            if any("ocr" in s["extraction"] for s in qsegs + asegs):
                flags.append("ocr_used_check_source_images")
            if not qsegs:
                flags.append("missing_question")
            if not asegs:
                flags.append("missing_answer")
            if tags["primary"] == "unclassified":
                flags.append("chapter_unclassified")
            correct_options = answer_options(asegs) if kind == "mcq" else []
            option = correct_options[0] if len(correct_options) == 1 else None
            options = detected_options(qtext) if kind == "mcq" else []
            is_assertion = kind == "mcq" and bool(re.search(r"\b(?:Assertion|Reason)\b", qtext, re.I))
            if is_assertion and shared_instructions:
                options = detected_options(shared_instructions["text"])
            no_correct_option = bool(re.search(r"no correct option", atext, re.I))
            if kind == "mcq" and not correct_options and not no_correct_option:
                flags.append("mcq_key_option_not_extracted")
            if correct_options and not set(correct_options) <= set(options):
                flags.append("mcq_option_labels_require_image_review")
            concession = bool(re.search(
                r"full mark|printing error|award.*mark.*attempt|bonus|marks? to be awarded",
                atext, re.I,
            ))
            if concession:
                flags.append("marking_scheme_concession_or_printing_error")
            record_id = f"chem-{paper_id}-q{number:02}"
            override = curation["chapter_overrides"].get(record_id)
            if override:
                tags = {
                    "primary": override["chapter_ids"][0],
                    "chapter_ids": override["chapter_ids"],
                    "method": "manual_source_image_review", "confidence": "high",
                    "evidence": [override["reason"]], "review_required": False,
                }
                flags = [flag for flag in flags if flag not in {
                    "chapter_classification_not_manually_verified", "chapter_unclassified",
                }]
            record = {
                "id": record_id, "paper_id": paper_id, "year": year,
                "exam_term": "term_ii" if year == 2022 else "annual",
                "paper_code": code, "series_group": int(code.split("/")[1]),
                "set": int(code.split("/")[2]), "question_number": number,
                "section": section, "marks": marks, "question_type": kind,
                "is_mcq": kind == "mcq",
                "mcq_subtype": (
                    "assertion_reason" if is_assertion
                    else "single_correct"
                ) if kind == "mcq" else None,
                "mark_category": f"{marks}_mark" if marks == 1 else f"{marks}_marks",
                "marks_basis": "question_paper_section_instructions",
                "chapter": tags, "language": "en",
                "question": {
                    "text": qtext, "segments": clean_segments(qsegs),
                    "has_internal_choice": bool(re.search(r"\bOR\b", qtext)),
                    "detected_mcq_options": options,
                    "shared_instructions": shared_instructions if is_assertion else None,
                },
                "answer": {
                    "text": atext, "segments": clean_segments(asegs),
                    "steps": steps_from(asegs),
                    "steps_basis": "source_value_point_lines_in_reading_order_not_new_solutions",
                    "correct_option": option, "has_marking_concession": concession,
                    "correct_options": correct_options,
                    "option_acceptance": (
                        "any_option_due_to_key_concession"
                        if kind == "mcq" and re.search(r"any (?:given )?option", atext, re.I)
                        else "as_stated_in_key"
                    ) if kind == "mcq" else None,
                    "mark_allocations": mark_allocations(asegs),
                },
                "review": {
                    "status": "needs_review", "video_ready": False, "flags": flags,
                    "scientific_correctness": "not_exhaustively_verified",
                    "pairing": "same_year_and_paper_code_and_question_number",
                },
            }
            records.append(record)
        relative = f"papers/{year}/{code.replace('/', '-')}.json"
        marks_total = sum(record["marks"] for record in records)
        expected_marks = 35 if year == 2022 else 70
        if marks_total != expected_marks:
            problems.append({
                "severity": "error", "code": "marks_total_mismatch",
                "actual": marks_total, "expected": expected_marks,
            })
        dump(relative, {
            "schema_version": SCHEMA_VERSION, "paper_id": paper_id,
            "year": year, "paper_code": code, "maximum_marks": expected_marks,
            "expected_question_count": expected_count,
            "source_ids": [pair[role][3]["id"] for role in ("Questions", "Answers")],
            "sanity_issues": problems, "questions": records,
        })
        for record in records:
            ref = {
                "id": record["id"], "file": relative,
                "question_number": record["question_number"],
                "year": year, "paper_code": code, "marks": record["marks"],
                "is_mcq": record["is_mcq"], "question_type": record["question_type"],
                "primary_chapter": record["chapter"]["primary"],
            }
            year_index[year].append(ref)
            marks_index[record["marks"]].append(ref)
            type_index[record["question_type"]].append(ref)
            for chapter in record["chapter"]["chapter_ids"]:
                chapter_index[chapter].append(ref)
        for problem in problems:
            issues.append({"paper_id": paper_id, **problem})
        shards.append({
            "paper_id": paper_id, "year": year, "paper_code": code,
            "series_group": int(code.split("/")[1]), "set": int(code.split("/")[2]),
            "file": relative, "question_count": len(records),
            "maximum_marks": expected_marks,
            "bytes": (OUT / relative).stat().st_size,
            "sha256": hashlib.sha256((OUT / relative).read_bytes()).hexdigest(),
        })
        all_records.extend(records)
        print(f"{paper_id}: {len(records)} questions; {len(problems)} extraction issues", flush=True)
    chapter_files = []
    for chapter in catalog:
        refs = chapter_index[chapter["id"]]
        file = dump(f"indexes/chapters/{chapter['id']}.json", {
            "chapter_id": chapter["id"], "question_count": len(refs), "questions": refs,
        })
        chapter_files.append({**chapter, "index_file": file, "question_count": len(refs)})
    years = []
    for year, refs in sorted(year_index.items()):
        file = dump(f"indexes/years/{year}.json", {"year": year, "questions": refs})
        years.append({
            "year": year, "index_file": file, "question_count": len(refs),
            "paper_count": sum(s["year"] == year for s in shards),
            "exam_term": "term_ii" if year == 2022 else "annual",
        })
    marks_files = []
    for marks, refs in sorted(marks_index.items()):
        file = dump(f"indexes/marks/{marks}.json", {"marks": marks, "questions": refs})
        marks_files.append({"marks": marks, "index_file": file, "question_count": len(refs)})
    type_files = []
    for kind, refs in sorted(type_index.items()):
        file = dump(f"indexes/question-types/{kind}.json", {"question_type": kind, "questions": refs})
        type_files.append({"question_type": kind, "index_file": file, "question_count": len(refs)})
    dump("sources.json", {"sources": sources})
    dump("chapters.json", {"chapters": chapter_files})
    dump("reports/extraction.json", {"sources": extraction_details})
    flag_counts = Counter(flag for record in all_records for flag in record["review"]["flags"])
    records_by_id = {record["id"]: record for record in all_records}
    for identifier in curation["chapter_overrides"]:
        if identifier not in records_by_id:
            raise ValueError(f"Unknown curated question ID: {identifier}")
    sample_findings = []
    for sample in curation["sanity_samples"]:
        record = records_by_id[sample["id"]]
        result = dict(sample)
        if sample.get("key_option") and sample["key_option"] not in record["answer"]["correct_options"]:
            result["status"] = "extraction_disagrees_with_reviewed_key"
            issues.append({
                "severity": "error", "code": "curated_key_option_disagreement",
                "question_id": record["id"], "expected": sample["key_option"],
                "extracted": record["answer"]["correct_options"],
            })
        record["review"]["sample_sanity_check"] = result
        sample_findings.append(result)
    # Persist sample findings inside canonical shards as well as in the report.
    for shard in shards:
        paper = json.loads((OUT / shard["file"]).read_text(encoding="utf-8"))
        paper["questions"] = [records_by_id[q["id"]] for q in paper["questions"]]
        dump(shard["file"], paper)
        shard["bytes"] = (OUT / shard["file"]).stat().st_size
        shard["sha256"] = hashlib.sha256((OUT / shard["file"]).read_bytes()).hexdigest()
    report = {
        "scope": "Automated structural checks, not a scientific certification of every solution.",
        "paper_count": len(shards), "question_count": len(all_records),
        "issues": issues, "review_flag_counts": dict(flag_counts),
        "source_pairing_checks": [
            "year and normalized paper code", "source SHA-256 duplicates",
            "internal answer-key paper code", "printed answer-key year",
            "question and answer number coverage", "section marks total",
            "MCQ key letter occurs among detected question options",
        ],
        "question_texts_present": sum(bool(r["question"]["text"]) for r in all_records),
        "answer_texts_present": sum(bool(r["answer"]["text"]) for r in all_records),
        "unclassified_question_count": sum(
            r["chapter"]["primary"] == "unclassified" for r in all_records
        ),
        "sample_checks": sample_findings,
        "sample_checked_question_count": len(sample_findings),
    }
    dump("reports/sanity-checks.json", report)
    dump("meta.json", {
        "schema_version": SCHEMA_VERSION, "subject": "Chemistry",
        "subject_code": "043", "board": "CBSE", "grade": 12, "language": "en",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "standalone": True, "pdf_required_for_consumption": False,
        "entry_points": {
            "chapters": "chapters.json", "sources": "sources.json",
            "sanity_report": "reports/sanity-checks.json",
            "extraction_report": "reports/extraction.json",
            "usage": "README.txt",
            "curation": "curation.json",
            "validation": "reports/validation.json",
        },
        "path_base": "All data and asset paths are relative to the database directory.",
        "storage": {
            "strategy": "canonical question and answer records per year/paper code; reference-only indexes",
            "images": "content-addressed lossless WebP source crops at 144 dpi",
            "formula_policy": "Source crops are authoritative when PDF text or OCR loses symbols.",
        },
        "counts": {"papers": len(shards), "questions": len(all_records), "sources": len(sources)},
        "years": years, "chapters": chapter_files, "marks": marks_files,
        "question_types": type_files,
        "papers": shards,
        "limitations": [
            "All records need human review before video publication.",
            "Chapter tags are provisional keyword classifications and may span several chapters.",
            "OCR and native PDF text can lose chemical notation; use the local source images.",
            "Steps preserve marking-key reading order, not a manually authored pedagogical solution.",
            "2022 contains Term II papers only; no Term I files were supplied.",
            "Different sets can repeat questions; stable occurrence IDs preserve each set's provenance.",
        ],
    })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--no-images", action="store_true", help="Diagnostic build only")
    args = parser.parse_args()
    report = build(args.cache, images=not args.no_images)
    print(json.dumps({key: value for key, value in report.items()
                      if key not in {"issues", "source_pairing_checks", "sample_checks"}}, indent=2))
    if any(issue["severity"] == "error" for issue in report["issues"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
