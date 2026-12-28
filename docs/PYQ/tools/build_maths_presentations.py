"""Build source-reviewed Maths presentation batches, not unreviewed OCR decks.

Run from the repository root:
  python docs\\PYQ\\tools\\build_maths_presentations.py --plan-only
  python docs\\PYQ\\tools\\build_maths_presentations.py

The curated JSON pins the database metadata hash. Review additional questions in
that JSON before rebuilding. Unreviewed questions stay in the coverage inventory.
Edge TTS sends the authored narration to Microsoft's online speech service.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import re
import subprocess
import zipfile

import edge_tts
import imageio_ffmpeg
from lxml import etree
from PIL import Image, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt


MATHS = Path(__file__).resolve().parents[1] / "Maths"
DATABASE = MATHS / "database"
OUTPUT = MATHS / "PYQ" / "ppt"
CONTENT = OUTPUT / "reviewed-content.json"
BG, PANEL, WHITE = "090F1D", "121F32", "F0F5FA"
TEAL, GOLD, MUTED, RED = "50DFC8", "F4C56B", "A6B7CC", "FF8C96"
NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_database(root: Path = DATABASE):
    meta = load_json(root / "meta.json")
    questions = {}
    for paper in meta["papers"]:
        path = root / paper["file"]
        if digest(path.read_bytes()) != paper["sha256"]:
            raise ValueError(f"Database shard changed: {path}")
        for question in load_json(path)["questions"]:
            if question["id"] in questions:
                raise ValueError(f"Duplicate source ID: {question['id']}")
            questions[question["id"]] = question
    if len(questions) != meta["counts"]["questions"]:
        raise ValueError("Database question count does not match metadata")
    return meta, questions


def candidate_key(question):
    # Deliberately retain punctuation, formula tokens, option order and marks.
    text = re.sub(r"^\s*\d+[.)]\s*", "", question["question"]["text"])
    return question["marks"], question["is_mcq"], " ".join(text.split())


def validate_content(content, questions, meta_hash):
    if content["source_meta_sha256"] != meta_hash:
        raise ValueError("The database changed; re-review the curated content before building")
    if content["voice"] != "en-IN-NeerjaNeural":
        raise ValueError("This production was approved for en-IN-NeerjaNeural")
    if content.get("complete_chapter") is not False:
        raise ValueError("This batch builder does not certify complete chapter coverage")
    seen_sources, seen_items = set(), set()
    for item in content["items"]:
        if not re.fullmatch(r"ch(?:0[1-9]|1[0-3])", item["chapter_id"]):
            raise ValueError(f"Not one of the 13 curriculum chapters: {item['chapter_id']}")
        if item["id"] in seen_items:
            raise ValueError(f"Duplicate curated ID: {item['id']}")
        seen_items.add(item["id"])
        if item["review"]["status"] != "source_checked":
            raise ValueError(f"Unreviewed curated item: {item['id']}")
        if not item["source_ids"]:
            raise ValueError(f"Missing provenance: {item['id']}")
        for source_id in item["source_ids"]:
            q = questions[source_id]
            if source_id in seen_sources:
                raise ValueError(f"Source question assigned twice: {source_id}")
            seen_sources.add(source_id)
            if (q["marks"], q["is_mcq"]) != (item["marks"], item["is_mcq"]):
                raise ValueError(f"Source marks/type mismatch: {source_id}")
        if len(item["source_ids"]) > 1 and not item["review"].get("deduplication_basis"):
            raise ValueError(f"Missing duplicate-equivalence review: {item['id']}")
        if not item["question_frames"] or not item["solution_frames"]:
            raise ValueError(f"Missing question or solution: {item['id']}")
        for frame in item["question_frames"] + item["solution_frames"]:
            if not frame["narration"].strip() or not frame["body"]:
                raise ValueError(f"Empty slide content: {item['id']}")
        if item["is_mcq"]:
            if len(item["options"]) != 4 or item["correct_option"] not in "ABCD":
                raise ValueError(f"MCQ requires four options and a reviewed answer: {item['id']}")
            if len(item["question_frames"]) != 1:
                raise ValueError("MCQ question/options must remain together")
    return seen_sources


def make_plan(content, questions, chapters):
    plans = []
    for chapter in chapters:
        items = [i for i in content["items"] if i["chapter_id"] == chapter["id"]]
        if not items:
            continue
        items.sort(key=lambda i: (not i["is_mcq"], i["marks"], i["id"]))
        frames = [{
            "role": "title", "title": chapter["title"],
            "body": [
                f"CBSE CLASS XII  |  CHAPTER {chapter['number']:02}",
                "2022-2026 archive / reviewed selection",
                "REVIEW BATCH 01 - NOT THE COMPLETE CHAPTER",
                "Questions first. Think. Reveal. Understand.",
            ],
            "narration": (
                f"Welcome to {chapter['title']}, for C B S E Class Twelve Mathematics. "
                "This is the first source-reviewed production batch, not the complete chapter. "
                "The archive spans twenty twenty-two to twenty twenty-six. "
                "We begin with multiple choice questions, followed by two, three, four, and five mark questions. "
                "For each multiple choice question, listen to all four options. "
                "You will then have three silent seconds to choose, before the answer is revealed. "
                "Pause the presentation whenever you need more time."
            ),
        }]
        previous = None
        for item in items:
            section = "MCQ / 1 MARK" if item["is_mcq"] else f"{item['marks']} MARK QUESTIONS"
            if section != previous:
                frames.append({
                    "role": "section", "title": section,
                    "body": ["READ THE QUESTION", "PLAN THE METHOD", "EXPLAIN THE REASON"],
                    "narration": (
                        f"Now, {section.replace('/', ',')}. "
                        "Read carefully, identify the definition or condition, and justify the conclusion."
                    ),
                })
                previous = section
            sources = [questions[s] for s in item["source_ids"]]
            common = {
                "item_id": item["id"], "source_ids": item["source_ids"],
                "marks": item["marks"], "is_mcq": item["is_mcq"],
                "years": sorted({q["year"] for q in sources}),
                "question_type": "mcq" if item["is_mcq"] else sources[0]["question_type"],
            }
            for frame in item["question_frames"]:
                frames.append({**common, **frame, "role": "question",
                               "options": item.get("options", [])})
            if item["is_mcq"]:
                frames.append({
                    **common, **item["question_frames"][0],
                    "role": "think", "narration": "", "duration_seconds": 3.0,
                    "options": item["options"],
                })
            for index, frame in enumerate(item["solution_frames"]):
                frames.append({
                    **common, **frame,
                    "role": "answer" if index == 0 else "explanation",
                    "correct_option": item.get("correct_option"),
                    "options": item.get("options", []) if index == 0 and item["is_mcq"] else [],
                })
        frames.append({
            "role": "recap", "title": "The reasoning toolkit",
            "body": [
                "Reflexive: every element needs its own loop.",
                "Symmetric: every arrow needs a return arrow.",
                "Transitive: every two-step path needs its shortcut.",
                "One-one: equal outputs must force equal inputs.",
                "Onto: solve f(x) = y, then check the domain.",
                "A counterexample disproves; examples alone do not prove.",
            ],
            "narration": (
                "Before you finish, remember the reasoning toolkit. "
                "Reflexivity means every element is related to itself. "
                "Symmetry means every arrow has a reverse arrow. "
                "Transitivity means every two step path has a direct shortcut. "
                "For one to one functions, equal outputs must force equal inputs. "
                "For onto functions, choose any output in the codomain and find an allowed input. "
                "One valid counterexample disproves a universal property. "
                "A few successful examples can never replace a proof. "
                "This ends review batch one. The remaining archive questions are listed as pending in the production metadata."
            ),
        })
        for number, frame in enumerate(frames, 1):
            frame["slide_number"] = number
            frame["slide_id"] = f"{chapter['id']}-batch01-s{number:04}"
            frame["chapter_id"] = chapter["id"]
        plans.append({"chapter": chapter, "items": items, "slides": frames})
    return plans


def build_inventory(questions, reviewed):
    candidates = defaultdict(list)
    rows = []
    for q in questions.values():
        candidates[candidate_key(q)].append(q["id"])
        rows.append({
            "source_id": q["id"], "year": q["year"], "paper_code": q["paper_code"],
            "question_number": q["question_number"], "marks": q["marks"],
            "is_mcq": q["is_mcq"], "provisional_chapter": q["chapter"]["primary"],
            "candidate_chapters": q["chapter"]["chapter_ids"],
            "status": "included_in_review_batch" if q["id"] in reviewed else "pending_content_review",
            "source_review_flags": q["review"]["flags"],
        })
    return {
        "question_count": len(rows), "reviewed_source_questions": len(reviewed),
        "pending_source_questions": len(rows) - len(reviewed),
        "deduplication_policy": (
            "Only explicitly reviewed equivalent prompts are combined in decks. "
            "Exact normalized OCR matches below are candidates, not verified equivalence."
        ),
        "exact_text_duplicate_candidates": [ids for ids in candidates.values() if len(ids) > 1],
        "questions": rows,
    }


def ffmpeg(*args, binary=None):
    return subprocess.run(
        [binary or imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *map(str, args)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def loudness(path):
    result = ffmpeg("-i", path, "-af", "loudnorm=I=-16:TP=-2:LRA=7:print_format=json",
                    "-f", "null", "-")
    log = result.stderr.decode("utf-8", errors="replace")
    return json.loads(log[log.rfind("{"):log.rfind("}") + 1])


def pcm_duration(path):
    result = ffmpeg("-v", "error", "-i", path, "-ar", 48000, "-ac", 1,
                    "-f", "s16le", "-")
    return len(result.stdout) / 96000


async def synthesize(frame, config, folder):
    signature = digest(json.dumps({
        "text": frame["narration"], "voice": config["voice"],
        "rate": config["rate"], "mastering": "two-pass--16LUFS--2dBTP-48k-192k-v1",
    }, sort_keys=True).encode())
    target, report = folder / f"{signature}.mp3", folder / f"{signature}.json"
    if target.exists() and report.exists():
        cached = load_json(report)
        if cached["sha256"] != digest(target.read_bytes()):
            raise ValueError(f"Audio cache checksum mismatch: {target}")
        return {**cached, "file": target.relative_to(OUTPUT).as_posix()}
    raw = folder / f"{signature}.raw.mp3"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        await edge_tts.Communicate(
            frame["narration"], config["voice"], rate=config["rate"],
        ).save(str(raw))
        filtering = "highpass=f=70,lowpass=f=16000,"
        measurement = ffmpeg(
            "-i", raw, "-af", filtering + "loudnorm=I=-16:TP=-2:LRA=7:print_format=json",
            "-f", "null", "-",
        ).stderr.decode("utf-8", errors="replace")
        measured = json.loads(measurement[measurement.rfind("{"):measurement.rfind("}") + 1])
        normalize = (
            f"loudnorm=I=-16:TP=-2:LRA=7:measured_I={measured['input_i']}:"
            f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
            f"measured_thresh={measured['input_thresh']}:"
            f"offset={measured['target_offset']}:linear=true,"
            "aresample=48000,apad=pad_dur=0.25"
        )
        ffmpeg("-y", "-i", raw, "-af", filtering + normalize, "-ar", 48000,
               "-ac", 1, "-c:a", "libmp3lame", "-b:a", "192k", target)
        mastered = loudness(target)
        integrated, peak = float(mastered["input_i"]), float(mastered["input_tp"])
        if not math.isfinite(integrated) or abs(integrated + 16) > 1.0 or peak > -1.3:
            raise ValueError(f"Mastering threshold failed: {target}: {integrated} LUFS, {peak} dBTP")
        result = {
            "sha256": digest(target.read_bytes()), "voice": config["voice"],
            "duration_seconds": pcm_duration(target), "sample_rate_hz": 48000,
            "integrated_lufs": integrated, "true_peak_dbtp": peak,
        }
        save_json(report, result)
        return {**result, "file": target.relative_to(OUTPUT).as_posix()}
    finally:
        raw.unlink(missing_ok=True)


def color(hex_color):
    return RGBColor.from_string(hex_color)


def rect(slide, x, y, w, h, fill, rounded=False):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h),
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = color(fill)
    shape.line.fill.background()
    return shape


def font_path(bold=False):
    name = "arialbd.ttf" if bold else "arial.ttf"
    path = Path("C:\\Windows\\Fonts") / name
    if not path.exists():
        raise FileNotFoundError(f"Required presentation measurement font: {path}")
    return str(path)


def wrapped_lines(text, width, size, bold=False):
    font = ImageFont.truetype(font_path(bold), size=round(size * 4))
    available = width * 72 * 4
    result = []
    for source_line in text.split("\n"):
        line = ""
        for word in source_line.split():
            trial = f"{line} {word}".strip()
            if font.getlength(trial) <= available:
                line = trial
            else:
                if not line or font.getlength(word) > available:
                    raise ValueError(f"Unbreakable text does not fit: {word}")
                result.append(line)
                line = word
        result.append(line)
    return result


def textbox(slide, text, x, y, w, h, size=24, fill=WHITE, bold=False, minimum=None):
    for source, replacement in [
        ("<->", "\u2194"), ("->", "\u2192"), ("!=", "\u2260"), ("<=", "\u2264"),
        ("sqrt(2)", "\u221a2"), ("infinity", "\u221e"), ("^2", "\u00b2"),
        (" times ", " \u00d7 "), ("A x A", "A \u00d7 A"),
    ]:
        text = text.replace(source, replacement)
    selected = size
    while True:
        lines = wrapped_lines(text, w - 0.12, selected, bold)
        if len(lines) * selected * 1.22 / 72 <= h - 0.08:
            break
        selected -= 1
        if selected < (minimum if minimum is not None else size):
            raise ValueError(f"Slide text overflow ({w} x {h} inches): {text[:100]}")
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = shape.text_frame
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = Inches(0.06)
    tf.margin_top = tf.margin_bottom = Inches(0.04)
    for index, line in enumerate(lines):
        paragraph = tf.paragraphs[0] if index == 0 else tf.add_paragraph()
        paragraph.text = line
        paragraph.font.name = "Arial"
        paragraph.font.size = Pt(selected)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = color(fill)
        paragraph.line_spacing = Pt(selected * 1.22)
        paragraph.space_after = Pt(0)
    return shape


def connector(slide, x1, y1, x2, y2, fill=TEAL, dashed=False):
    line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2),
    )
    line.line.color.rgb = color(fill)
    line.line.width = Pt(2.4)
    properties = line._element.spPr.get_or_add_ln()
    if dashed:
        dash = OxmlElement("a:prstDash")
        dash.set("val", "dash")
        properties.append(dash)
    arrow = OxmlElement("a:tailEnd")
    arrow.set("type", "triangle")
    properties.append(arrow)


def draw_diagram(slide, diagram):
    x, y, w, h = 8.2, 1.8, 4.5, 4.9
    rect(slide, x, y, w, h, PANEL, True)
    textbox(slide, diagram["title"], x + .2, y + .15, w - .4, .7, 18, TEAL, True, 15)
    if diagram["kind"] == "classes":
        for number in range(11):
            dx, dy = number % 3, number // 3
            rect(slide, x + .3 + dx * 1.35, y + 1 + dy * .77, 1.12, .58, BG, True)
            textbox(slide, "{" + str(number) + "}", x + .42 + dx * 1.35,
                    y + 1.04 + dy * .77, 1, .48, 20, WHITE)
    elif diagram["kind"] == "relation":
        positions = [(x + .85, y + 1.6), (x + 3.55, y + 1.6), (x + 2.2, y + 3.2)]
        pairs = {tuple(pair) for pair in diagram.get("edges", []) + diagram.get("missing", [])}

        def relation_arrow(a, b, fill=TEAL, dashed=False):
            px, py = positions[a]
            qx, qy = positions[b]
            length = math.hypot(qx - px, qy - py)
            ux, uy = (qx - px) / length, (qy - py) / length
            offset = .1 if (b, a) in pairs else 0
            connector(slide, px + .36 * ux - offset * uy, py + .36 * uy + offset * ux,
                      qx - .36 * ux - offset * uy, qy - .36 * uy + offset * ux,
                      fill, dashed)

        for a, b in diagram.get("edges", []):
            relation_arrow(a, b)
        for a, b in diagram.get("missing", []):
            relation_arrow(a, b, RED, True)
        for index, (px, py) in enumerate(positions):
            node = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(px - .35),
                                           Inches(py - .35), Inches(.7), Inches(.7))
            node.fill.solid()
            node.fill.fore_color.rgb = color(BG)
            node.line.color.rgb = color(GOLD if index in diagram.get("loops", []) else TEAL)
            node.line.width = Pt(3 if index in diagram.get("loops", []) else 1)
            textbox(slide, diagram["nodes"][index], px - .33, py - .19, .8, .45, 16, WHITE, minimum=12)
        textbox(slide, diagram["caption"], x + .2, y + 3.9, w - .4, .8, 17, MUTED, minimum=14)
    elif diagram["kind"] == "mapping":
        for index, (left, right) in enumerate(diagram["pairs"]):
            py = y + 1.25 + index * .85
            textbox(slide, left, x + .25, py, 1.2, .5, 23, WHITE)
            connector(slide, x + 1.45, py + .2, x + 2.85, py + .2)
            textbox(slide, right, x + 3, py, 1.25, .5, 23, TEAL)
        textbox(slide, diagram["caption"], x + .2, y + 3.9, w - .4, .8, 17, MUTED, minimum=14)
    else:
        raise ValueError(f"Unknown editable diagram kind: {diagram['kind']}")


def set_transition(slide, duration_seconds, fade):
    transition = OxmlElement("p:transition")
    transition.set("spd", "fast")
    transition.set("advClick", "0")
    transition.set("advTm", str(round(duration_seconds * 1000)))
    if fade:
        transition.append(OxmlElement("p:fade"))
    slide._element.insert_element_before(transition, "p:timing", "p:extLst")


def embed_audio(slide, path):
    # python-pptx exposes movie packaging, but not its equivalent audio API.
    poster = io.BytesIO()
    Image.new("RGBA", (1, 1), (0, 0, 0, 0)).save(poster, format="PNG")
    poster.seek(0)
    shape = slide.shapes.add_movie(str(path), 0, 0, 1, 1,
                                   poster_frame_image=poster, mime_type="audio/mpeg")
    for element in shape._element.xpath(".//a:videoFile"):
        element.tag = f"{{{NS['a']}}}audioFile"
    for video in slide._element.xpath(".//p:video"):
        video.tag = f"{{{NS['p']}}}audio"
        media = video.find(f"{{{NS['p']}}}cMediaNode")
        media.set("vol", "100000")
        for condition in video.findall(".//p:cond", NS):
            condition.set("delay", "0")


def render_slide(prs, frame, total, questions):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color(BG)
    rect(slide, 0, 0, 13.333333, .06, TEAL)
    rect(slide, 0, 7.42, 13.333333 * frame["slide_number"] / total, .08, GOLD)
    role = frame["role"]
    label = {
        "title": "CBSE XII  /  MATHEMATICS", "section": "THE NEXT CHALLENGE",
        "question": "YOUR QUESTION", "think": "YOUR TURN  /  3 SILENT SECONDS",
        "answer": "ANSWER REVEAL", "explanation": "WHY THIS WORKS", "recap": "CHAPTER TOOLKIT",
    }[role]
    textbox(slide, label, .55, .28, 10.8, .4, 14, GOLD, True)
    textbox(slide, f"{frame['slide_number']:02} / {total:02}", 11.6, .28, 1.2, .4, 13, MUTED)
    textbox(slide, frame["title"], .55, .9, 12.2, .78, 32, WHITE, True, 24)
    diagram = frame.get("diagram")
    width = 7.0 if diagram else 12.1
    body = frame["body"]
    options = frame.get("options")
    if options:
        text_height = 1.65 if len(" ".join(body)) > 180 else 1.25
        textbox(slide, "\n".join(body), .65, 1.85, 12, text_height, 24, WHITE, minimum=18)
        option_top = 2.15 + text_height
        for index, option in enumerate(options):
            col, row = index % 2, index // 2
            x, y = .65 + col * 6.15, option_top + row * 1.12
            active = role == "answer" and chr(65 + index) == frame["correct_option"]
            box = rect(slide, x, y, 5.95, 1.0, "16483E" if active else PANEL, True)
            box.name = f"Option {chr(65 + index)}" + (" - correct" if active else "")
            textbox(slide, f"{chr(65 + index)}  {option}", x + .14, y + .1,
                    5.65, .82, 21, TEAL if active else WHITE, active, 15)
        if role == "think":
            textbox(slide, "Choose now. The answer is on the next slide.", .7, 6.25, 12, .5, 18, GOLD)
    else:
        slot = min(.91, 4.85 / len(body))
        for index, line in enumerate(body):
            line_y = 1.85 + index * slot
            rect(slide, .65, line_y + .12, .045, min(.45, slot - .14), TEAL)
            textbox(slide, line, .85, line_y, width - .2, slot - .04,
                    25 if len(body) < 5 else 22, WHITE, minimum=17)
    if diagram:
        draw_diagram(slide, diagram)
    sources = [questions[s] for s in frame.get("source_ids", [])]
    footer = "REVIEW BATCH 01 | Partial chapter coverage - see meta.json"
    if sources:
        footer = " | ".join(
            f"{q['year']}  {q['paper_code']} Q{q['question_number']}" for q in sources
        ) + f"  |  {frame['marks']} mark" + ("s" if frame["marks"] != 1 else "")
    textbox(slide, footer, .6, 6.98, 12.1, .33, 11, MUTED, minimum=9)
    notes = [
        frame["narration"] or "Exactly 3 seconds of silence. Do not reveal the answer here.",
        "", f"Stable slide ID: {frame['slide_id']}",
        f"Role: {role}; key basis: {frame.get('basis', 'authored teaching narration')}",
        "Sources: " + ", ".join(frame.get("source_ids", [])),
    ]
    slide.notes_slide.notes_text_frame.text = "\n".join(notes)
    if frame.get("audio"):
        embed_audio(slide, OUTPUT / frame["audio"]["file"])
    duration = frame.get("duration_seconds")
    if duration is None:
        duration = frame["audio"]["duration_seconds"] + .4
    frame["duration_seconds"] = duration
    set_transition(slide, duration, fade=role not in ("think", "answer"))
    return slide


def validate_package(path, slides):
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f"Corrupt presentation part: {bad}")
        names = archive.namelist()
        xml_slides = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        if len(xml_slides) != len(slides):
            raise ValueError("Presentation slide count mismatch")
        for frame in slides:
            xml = etree.fromstring(archive.read(f"ppt/slides/slide{frame['slide_number']}.xml"))
            transition = xml.find("p:transition", NS)
            if int(transition.get("advTm")) != round(frame["duration_seconds"] * 1000):
                raise ValueError("Slide advance does not match narration")
            if frame["role"] == "think":
                if transition.get("advTm") != "3000" or xml.findall(".//p:audio", NS):
                    raise ValueError("Thinking slide must contain exactly 3 silent seconds")
            elif len(xml.findall(".//p:audio", NS)) != 1:
                raise ValueError(f"Missing embedded audio on {frame['slide_id']}")
            for condition in xml.findall(".//p:audio//p:cond", NS):
                if condition.get("delay") != "0":
                    raise ValueError("Audio is not configured to autoplay")
        media = [n for n in names if n.startswith("ppt/media/")]
        for name in media:
            if name.endswith((".png", ".jpg", ".jpeg")):
                with Image.open(io.BytesIO(archive.read(name))) as image:
                    if image.size != (1, 1):
                        raise ValueError("A source raster image was embedded instead of an editable drawing")
        embedded_hashes = {digest(archive.read(n)) for n in media if n.endswith(".mp3")}
        expected_hashes = {f["audio"]["sha256"] for f in slides if f.get("audio")}
        if expected_hashes != embedded_hashes:
            raise ValueError("Embedded audio does not match the mastered narration")
    Presentation(path)
    return {"package_integrity": "passed", "slides_checked": len(slides),
            "audio_hashes_checked": len(expected_hashes), "source_images_embedded": 0}


def make_metadata(content, meta, questions, chapters, plans, inventory, state):
    groups = {name: defaultdict(list) for name in ("chapter", "year", "marks", "question_type", "question")}
    deck_rows = []
    for plan in plans:
        for frame in plan["slides"]:
            reference = {"deck": plan.get("file"), "slide_number": frame["slide_number"],
                         "slide_id": frame["slide_id"], "role": frame["role"]}
            groups["chapter"][frame["chapter_id"]].append(reference)
            if "item_id" in frame:
                groups["question"][frame["item_id"]].append(reference)
                groups["marks"][str(frame["marks"])].append(reference)
                groups["question_type"][frame["question_type"]].append(reference)
                for year in frame["years"]:
                    groups["year"][str(year)].append(reference)
        deck_rows.append({
            "chapter_id": plan["chapter"]["id"], "file": plan.get("file"),
            "status": "review_batch_only", "complete_chapter": False,
            "unique_questions": len(plan["items"]),
            "source_questions": sum(len(i["source_ids"]) for i in plan["items"]),
            "slide_count": len(plan["slides"]),
            "duration_seconds": sum(f.get("duration_seconds", 0) for f in plan["slides"]),
            "validation": plan.get("validation"),
            "slides": plan["slides"],
        })
    return {
        "schema_version": "1.0.0", "subject": "Maths", "subject_code": "041",
        "grade": 12, "board": "CBSE", "generated_at": datetime.now(timezone.utc).isoformat(),
        "production_status": state, "complete": False, "requested_final_decks": 13,
        "completed_final_decks": 0, "archive_years": sorted(map(int, meta["counts"]["questions_by_year"])),
        "source_meta": "../../database/meta.json", "source_meta_sha256": content["source_meta_sha256"],
        "coverage": {k: inventory[k] for k in (
            "question_count", "reviewed_source_questions", "pending_source_questions")},
        "chapters": [
            {"id": c["id"], "number": c["number"], "title": c["title"],
             "status": "partial_review_batch" if any(p["chapter"]["id"] == c["id"] for p in plans)
             else "pending_content_review",
             "provisional_primary_source_count": sum(
                 q["chapter"]["primary"] == c["id"] for q in questions.values())}
            for c in chapters if c["number"] is not None
        ],
        "unclassified_source_questions": sum(q["chapter"]["primary"] == "unclassified"
                                             for q in questions.values()),
        "audio": {
            "provider": "Microsoft Edge online TTS", "voice": content["voice"],
            "voice_gender": "female", "rate": content["rate"],
            "mastering": "two-pass EBU R128 normalization; 70 Hz high-pass; 16 kHz low-pass",
            "target_integrated_lufs": -16, "master_target_true_peak_dbtp": -2,
            "encoded_true_peak_ceiling_dbtp": -1.3, "sample_rate_hz": 48000,
            "format": "MP3 192 kbps mono", "embedded": state == "review_batch_generated",
            "human_review_of_every_pronunciation": False,
        },
        "mcq_thinking_seconds": 3,
        "ordering": ["mcq", "2_mark", "3_mark", "4_mark", "5_mark"],
        "deduplication": inventory["deduplication_policy"],
        "regrouping_notes": (
            "Each group references whole question sequences, including question, think, answer and explanation slides. "
            "Title/section/recap slides are chapter-only. Year groups retain repeated-paper provenance."
        ),
        "inventory": "source-inventory.json", "curated_content": "reviewed-content.json",
        "decks": deck_rows, "groups": groups,
        "production_notes": [
            "This is staged production, not delivery of 13 complete chapter decks.",
            "Do not publish unreviewed OCR, provisional chapter assignments or inferred answer options.",
            "The original database is unchanged; reviewed corrections live in reviewed-content.json.",
            "All mathematical drawings and text are editable native PowerPoint objects.",
            "A hidden 1-pixel transparent image is used only as the audio media poster.",
            "Play in desktop PowerPoint Slide Show with Use Timings enabled; browser viewers may not autoplay media.",
            "Question frames with internal choices preserve both alternatives and their worked solutions.",
            "Narration is synthetic neural speech; loudness mastering is not a substitute for pronunciation listening review.",
        ],
    }


async def build(plan_only=False):
    content = load_json(CONTENT)
    meta, questions = read_database()
    chapters = load_json(DATABASE / "chapters.json")["chapters"]
    reviewed = validate_content(content, questions, digest((DATABASE / "meta.json").read_bytes()))
    plans = make_plan(content, questions, chapters)
    inventory = build_inventory(questions, reviewed)
    save_json(OUTPUT / "source-inventory.json", inventory)
    save_json(OUTPUT / "meta.json", make_metadata(
        content, meta, questions, chapters, plans, inventory, "planned_not_generated"))
    if plan_only:
        print(f"Planned {sum(len(p['slides']) for p in plans)} slides; "
              f"{len(reviewed)} / {len(questions)} source questions reviewed.", flush=True)
        return
    for plan in plans:
        slides = plan["slides"]
        for frame in slides:
            if frame["role"] != "think":
                print(f"Audio {frame['slide_number']}/{len(slides)}: {frame['title']}", flush=True)
                frame["audio"] = await synthesize(frame, content, OUTPUT / "audio")
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333333), Inches(7.5)
        prs.core_properties.title = plan["chapter"]["title"] + " - reviewed batch 01 (partial)"
        prs.core_properties.subject = "CBSE XII Maths PYQs - source-reviewed production batch"
        prs.core_properties.author = "CBSE Maths video production"
        for frame in slides:
            render_slide(prs, frame, len(slides), questions)
        slug = re.sub(r"[^A-Za-z0-9]+", "_", plan["chapter"]["title"]).strip("_")
        plan["file"] = f"{plan['chapter']['id']}_{slug}_REVIEW_BATCH_01.pptx"
        target = OUTPUT / plan["file"]
        prs.save(target)
        plan["validation"] = validate_package(target, slides)
        print(f"Validated {target}", flush=True)
    save_json(OUTPUT / "meta.json", make_metadata(
        content, meta, questions, chapters, plans, inventory, "review_batch_generated"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan-only", action="store_true", help="Inventory and plan without online TTS or decks")
    args = parser.parse_args()
    asyncio.run(build(args.plan_only))
