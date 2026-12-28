"""Local zero-credit batch preparation tool for CBSE PYQ chapters.

Filters a cleaned chapter JSON (ch01.json..ch13.json) by mark band, writes a
compact batch_inventory.json, and packs unverified source question + official
marking-scheme crops into compact JPEG contact sheets (9-up, 1280px wide by
default) with candidate Set 1/2/3 repeats grouped adjacently.

Usage (shorthand — recommended):
  python Source\\engine\\prep_batch.py --chapter ch03 --part part1
  python Source\\engine\\prep_batch.py --subject Physics --chapter ch01 --part part1
  python Source\\engine\\prep_batch.py --subject Chemistry --chapter ch01 --part part2
  python Source\\engine\\prep_batch.py --cleanup --chapter ch03 --part part1

Legacy explicit paths are still supported:
  python Source\\engine\\prep_batch.py --chapter ch02 --marks 1 --out Output\\PYQ\\Maths\\ch02_Inverse_Trigonometric_Functions\\part1_mcqs
  python Source\\engine\\prep_batch.py --cleanup --out Output\\PYQ\\Maths\\ch02_Inverse_Trigonometric_Functions\\part1_mcqs
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

from PIL import Image, ImageDraw

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from batch_paths import (  # noqa: E402
    REPO_ROOT,
    normalize_chapter,
    normalize_subject,
    resolve_batch_dir,
    resolve_pyq_db_dir,
)

DB_DIR = REPO_ROOT / "docs" / "PYQ" / "Maths" / "database"
CHAPTERS_DIR = DB_DIR / "cleaned" / "chapters"


def normalize_fingerprint(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "", (text or "").lower())
    return s[:28]


def vstack_images(paths: list[Path], max_w: int, max_h: int) -> Image.Image:
    if not paths:
        im = Image.new("RGB", (max_w, 60), (245, 232, 232))
        ImageDraw.Draw(im).text((10, 22), "[NO IMAGE]", fill=(170, 20, 20))
        return im
    loaded = []
    for p in paths:
        if not p.exists():
            continue
        im = Image.open(p).convert("RGB")
        if im.width > max_w:
            nh = max(1, int(im.height * max_w / im.width))
            im = im.resize((max_w, nh), Image.Resampling.LANCZOS)
        loaded.append(im)
    if not loaded:
        im = Image.new("RGB", (max_w, 60), (245, 232, 232))
        ImageDraw.Draw(im).text((10, 22), "[MISSING IMAGE]", fill=(170, 20, 20))
        return im
    total_h = sum(im.height for im in loaded) + 3 * (len(loaded) - 1)
    w = max(im.width for im in loaded)
    out = Image.new("RGB", (w, total_h), (255, 255, 255))
    y = 0
    for im in loaded:
        out.paste(im, (0, y))
        y += im.height + 3
    if out.height > max_h:
        nw = max(1, int(out.width * max_h / out.height))
        out = out.resize((nw, max_h), Image.Resampling.LANCZOS)
    return out


def extract_crop_paths(segments: list[dict], db_dir: Path) -> list[Path]:
    paths: list[Path] = []
    for seg in segments or []:
        img = seg.get("image")
        if img and img.get("path"):
            rel = img["path"].replace("../", "")
            paths.append((db_dir / rel).resolve())
    return paths


def _load_chapter_groups(chapter_id: str, db_dir: Path) -> tuple[Path, int | None, str | None, list[dict]]:
    """Load chapter questions from cleaned/chapters/ (Maths) or indexes/chapters/ + papers/ (Physics/Chemistry)."""
    cleaned_path = db_dir / "cleaned" / "chapters" / f"{chapter_id}.json"
    if cleaned_path.exists():
        data = json.loads(cleaned_path.read_text(encoding="utf-8"))
        ch_meta = data.get("chapter") or {}
        return (
            cleaned_path,
            ch_meta.get("number") or data.get("chapter_number"),
            ch_meta.get("title") or data.get("chapter_title"),
            data.get("questions", []),
        )

    index_path = db_dir / "indexes" / "chapters" / f"{chapter_id}.json"
    if not index_path.exists():
        raise FileNotFoundError(
            f"Neither cleaned chapter JSON ({cleaned_path}) nor chapter index ({index_path}) was found."
        )

    ch_num = None
    ch_title = None
    chapters_meta_path = db_dir / "chapters.json"
    if chapters_meta_path.exists():
        chapters_meta = json.loads(chapters_meta_path.read_text(encoding="utf-8"))
        for c in chapters_meta.get("chapters", []):
            if c.get("id") == chapter_id:
                ch_num = c.get("number")
                ch_title = c.get("title")
                break

    idx_data = json.loads(index_path.read_text(encoding="utf-8"))
    paper_cache: dict[str, dict[str, dict]] = {}
    groups: list[dict] = []
    for ref in idx_data.get("questions", []):
        rel_file = ref["file"]
        if rel_file not in paper_cache:
            paper = json.loads((db_dir / rel_file).read_text(encoding="utf-8"))
            paper_cache[rel_file] = {q["id"]: q for q in paper.get("questions", [])}
        q = paper_cache[rel_file].get(ref["id"])
        if not q:
            continue
        groups.append({
            "id": q["id"],
            "marks": q.get("marks"),
            "is_mcq": q.get("is_mcq", False),
            "mcq_subtype": q.get("mcq_subtype"),
            "review": q.get("review", {}),
            "question": q.get("question", {}),
            "answer": q.get("answer", {}),
            "source_occurrences": [q],
        })
    return index_path, ch_num, ch_title, groups


def prepare_batch(
    chapter_id: str,
    marks_filter: set[int],
    out_dir: Path,
    db_dir: Path | None = None,
    subject: str = "Maths",
    per_sheet: int = 9,
    sheet_width: int = 1280,
    jpeg_quality: int = 82,
    include_checked: bool = False,
) -> dict:
    subj = normalize_subject(subject)
    resolved_db = db_dir if db_dir is not None else resolve_pyq_db_dir(subj)
    source_path, ch_num, ch_title, all_groups = _load_chapter_groups(chapter_id, resolved_db)
    matched_groups = [
        q for q in all_groups
        if q.get("marks") in marks_filter
    ]

    # Sort groups so same-year / same-series / similar-text candidate repeats sit adjacently
    def group_sort_key(q: dict):
        occs = q.get("source_occurrences", [])
        first = occs[0] if occs else {}
        return (
            q.get("marks", 0),
            q.get("mcq_subtype") or "",
            first.get("year", 0),
            first.get("series_group", 0),
            normalize_fingerprint(q.get("question", {}).get("text", "")),
            q["id"],
        )

    matched_groups.sort(key=group_sort_key)

    # Identify (year, series_group) pairs that have unverified questions, so checked siblings
    # from the same paper series are also included for repeat comparison.
    needs_review_series: set[tuple] = set()
    for q in matched_groups:
        rev = q.get("review", {})
        if rev.get("status") != "source_checked" or rev.get("flags"):
            for o in q.get("source_occurrences", []):
                needs_review_series.add((o.get("year"), o.get("series_group")))

    prep_dir = out_dir / "_prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    for old_sheet in prep_dir.glob("sheet_*.jpg"):
        old_sheet.unlink(missing_ok=True)

    rows_for_sheets: list[dict] = []
    inventory_groups: list[dict] = []
    total_occurrences = 0

    for q in matched_groups:
        rev = q.get("review", {})
        needs_visual = include_checked or rev.get("status") != "source_checked" or bool(rev.get("flags"))
        occs_out = []
        for o in q.get("source_occurrences", []):
            total_occurrences += 1
            in_review_series = (o.get("year"), o.get("series_group")) in needs_review_series
            occ_entry = {
                "source_id": o["id"],
                "year": o["year"],
                "paper_code": o["paper_code"],
                "series_group": o.get("series_group"),
                "set": o.get("set"),
                "question_number": o["question_number"],
                "marks": o["marks"],
                "sheet_ref": None,
            }
            if needs_visual or in_review_series:
                q_imgs = extract_crop_paths(o.get("question", {}).get("segments", []), resolved_db)
                a_imgs = extract_crop_paths(o.get("answer", {}).get("segments", []), resolved_db)
                rows_for_sheets.append({
                    "gid": q["id"],
                    "occ_ref": occ_entry,
                    "label": f"{o['year']} {o['paper_code']} Q{o['question_number']} ({o['marks']}M) | {q['id']}",
                    "q_imgs": q_imgs,
                    "a_imgs": a_imgs,
                })
            occs_out.append(occ_entry)

        qobj = q.get("question", {})
        aobj = q.get("answer", {})
        inventory_groups.append({
            "id": q["id"],
            "marks": q.get("marks"),
            "is_mcq": q.get("is_mcq", False),
            "mcq_subtype": q.get("mcq_subtype"),
            "review_status": rev.get("status"),
            "review_flags": rev.get("flags", []),
            "question_text": re.sub(r"\s+", " ", qobj.get("text", "")).strip(),
            "options": qobj.get("options", []),
            "extracted_correct_option": aobj.get("correct_option"),
            "extracted_answer_snippet": re.sub(r"\s+", " ", aobj.get("text", "")).strip()[:280],
            "source_occurrences": occs_out,
        })

    # Render compact JPEG contact sheets
    pad = 10
    col_w = (sheet_width - pad * 3) // 2
    max_row_h = 340 if 1 in marks_filter else 460
    sheet_files: list[str] = []

    for s_idx in range(0, len(rows_for_sheets), per_sheet):
        chunk = rows_for_sheets[s_idx:s_idx + per_sheet]
        sheet_num = s_idx // per_sheet + 1
        sheet_name = f"sheet_{sheet_num:02d}.jpg"
        rendered = []
        for row_idx, r in enumerate(chunk, 1):
            qi = vstack_images(r["q_imgs"], col_w, max_row_h)
            ai = vstack_images(r["a_imgs"], col_w, max_row_h)
            row_h = max(qi.height, ai.height) + 26
            rendered.append((row_idx, r["label"], qi, ai, row_h))
            r["occ_ref"]["sheet_ref"] = f"{sheet_name}#row{row_idx}"

        total_h = sum(x[4] + pad for x in rendered) + pad
        sheet = Image.new("RGB", (sheet_width, total_h), (236, 239, 245))
        draw = ImageDraw.Draw(sheet)
        y = pad
        for row_idx, label, qi, ai, row_h in rendered:
            draw.rectangle([pad, y, sheet_width - pad, y + 22], fill=(20, 32, 58))
            draw.text((pad + 8, y + 5), f"[#{row_idx}] {label}", fill=(255, 255, 255))
            sheet.paste(qi, (pad, y + 24))
            sheet.paste(ai, (pad * 2 + col_w, y + 24))
            mid_x = pad * 2 + col_w - pad // 2
            draw.line([mid_x, y + 22, mid_x, y + row_h], fill=(175, 182, 195), width=2)
            y += row_h + pad

        out_sheet = prep_dir / sheet_name
        sheet.save(out_sheet, format="JPEG", quality=jpeg_quality, optimize=True)
        sheet_files.append(sheet_name)

    try:
        rel_source = Path(os.path.relpath(source_path.resolve(), out_dir.resolve())).as_posix()
    except ValueError:
        rel_source = str(source_path)

    inventory = {
        "subject": subj,
        "chapter_id": chapter_id,
        "chapter_number": ch_num,
        "chapter_title": ch_title,
        "source_chapter_file": rel_source,
        "marks_filter": sorted(marks_filter),
        "group_count": len(inventory_groups),
        "total_source_occurrences": total_occurrences,
        "occurrences_packed_for_visual_review": len(rows_for_sheets),
        "contact_sheets": sheet_files,
        "groups": inventory_groups,
    }
    inv_path = prep_dir / "batch_inventory.json"
    inv_path.write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chapter", help="Chapter ID (e.g., ch01..ch14 or 1..14)")
    parser.add_argument("--part", help="Batch part shorthand (part1, part2 — auto-resolves --marks and --out)")
    parser.add_argument("--subject", default="Maths", help="Subject (Maths, Physics, Chemistry; default: Maths)")
    parser.add_argument("--marks", help="Override comma-separated mark values (e.g., 1, 2, 3,4, 5)")
    parser.add_argument("--out", help="Override target batch output folder")
    parser.add_argument("--per-sheet", type=int, default=9, help="Occurrences per contact sheet (default: 9)")
    parser.add_argument("--sheet-width", type=int, default=1280, help="Contact sheet width in px (default: 1280)")
    parser.add_argument("--quality", type=int, default=82, help="JPEG quality 1-95 (default: 82)")
    parser.add_argument("--include-checked", action="store_true", help="Include source_checked items on contact sheets too")
    parser.add_argument("--cleanup", action="store_true", help="Remove the _prep folder inside the batch folder")
    args = parser.parse_args()

    subj = normalize_subject(args.subject)
    resolved_chapter: str | None = None
    resolved_marks: list[int] | None = None
    out_dir: Path | None = Path(args.out).resolve() if args.out else None

    if args.chapter and args.part:
        resolved_chapter, _, resolved_marks, auto_out = resolve_batch_dir(
            args.chapter, args.part, subject=subj,
        )
        if out_dir is None:
            out_dir = auto_out.resolve()
    elif args.chapter:
        resolved_chapter, _ = normalize_chapter(args.chapter, subject=subj)

    if args.cleanup:
        if out_dir is None:
            parser.error("Provide --chapter & --part (or --out) with --cleanup.")
        prep_dir = out_dir / "_prep"
        if prep_dir.exists():
            shutil.rmtree(prep_dir)
            print(f"Cleaned up {prep_dir}")
        else:
            print(f"Nothing to clean at {prep_dir}")
        return

    if not resolved_chapter or out_dir is None:
        parser.error("Provide --chapter & --part (or --chapter, --marks, and --out).")

    if args.marks:
        marks_set = {int(m.strip()) for m in args.marks.split(",") if m.strip()}
    elif resolved_marks:
        marks_set = set(resolved_marks)
    else:
        parser.error("Provide --part (or --marks) to select mark bands.")

    inv = prepare_batch(
        chapter_id=resolved_chapter,
        marks_filter=marks_set,
        out_dir=out_dir,
        subject=subj,
        per_sheet=args.per_sheet,
        sheet_width=args.sheet_width,
        jpeg_quality=args.quality,
        include_checked=args.include_checked,
    )
    print(json.dumps({
        "subject": inv["subject"],
        "chapter": f"{inv['chapter_id']} — {inv['chapter_title']}",
        "marks": inv["marks_filter"],
        "groups": inv["group_count"],
        "total_occurrences": inv["total_source_occurrences"],
        "visual_review_occurrences": inv["occurrences_packed_for_visual_review"],
        "contact_sheets": inv["contact_sheets"],
        "inventory_file": str(out_dir / "_prep" / "batch_inventory.json"),
    }, indent=2))


if __name__ == "__main__":
    main()
