"""Local zero-credit textbook preparation tool for NCERT Lecture Series.

Extracts chapter text, section headings, tables, figures, solved examples,
intext questions, exercises, and exercise answers from NCERT PDFs into
<_prep/chapter_inventory.json>, renders compact JPEG page contact sheets,
extracts figure regions into <assets/>, and optionally downloads verified web
images locally so Chrome rendering stays fast and deterministic.

Usage:
  python Source\\engine\\prep_textbook.py --subject Chemistry --chapter ch01 --pdf docs\\Chemistry\\Part-1\\lech101.pdf --answers docs\\Chemistry\\Part-1\\lech1an.pdf
  python Source\\engine\\prep_textbook.py --cleanup --subject Chemistry --chapter ch01
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import re
import shutil
import sys
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw
import pymupdf

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from batch_paths import REPO_ROOT, resolve_textbook_dir  # noqa: E402


def extract_unit_answers(answers_pdf: Path, chapter_num: int) -> dict:
    """Extract chapter/unit answers from NCERT Chemistry (UNIT N), Physics (CHAPTER N), or Maths (EXERCISE N.k) PDFs."""
    doc = pymupdf.open(answers_pdf)
    full_text = "\n".join(page.get_text("text") for page in doc)

    # 1. Chemistry ("UNIT N") or Physics ("CHAPTER N")
    unit_m = re.search(rf"(?im)^(?:UNIT|CHAPTER)\s+{chapter_num}\b", full_text)
    if unit_m:
        next_m = re.search(rf"(?im)^(?:UNIT|CHAPTER)\s+{chapter_num + 1}\b", full_text[unit_m.end():])
        chunk = full_text[unit_m.start():] if not next_m else full_text[unit_m.start():unit_m.end() + next_m.start()]
        answers: dict[str, str] = {}
        cur_q: str | None = None
        buf: list[str] = []
        q_re = re.compile(rf"^({chapter_num}\.\d+)\b\s*(.*)$")
        for raw_line in chunk.splitlines():
            line = raw_line.strip()
            if not line or line.upper().startswith(("UNIT ", "CHAPTER ", "ANSWERS", "REPRINT ", "PHYSICS", "CHEMISTRY")) or line.isdigit():
                continue
            m = q_re.match(line)
            if m:
                if cur_q:
                    answers[cur_q] = re.sub(r"\s+", " ", " ".join(buf)).strip()
                cur_q = m.group(1)
                buf = [m.group(2)] if m.group(2) else []
            elif cur_q:
                buf.append(line)
        if cur_q:
            answers[cur_q] = re.sub(r"\s+", " ", " ".join(buf)).strip()
        return {"unit": chapter_num, "raw_text": chunk.strip(), "answers": answers}

    # 2. Maths ("EXERCISE N.1", ..., "Miscellaneous Exercise on Chapter N")
    ex_m = re.search(rf"(?im)^(?:EXERCISE\s+{chapter_num}\.\d+|MISCELLANEOUS\s+EXERCISE\s+ON\s+CHAPTER\s+{chapter_num})\b", full_text)
    if ex_m:
        next_ch_m = re.search(
            rf"(?im)^(?:EXERCISE\s+{chapter_num + 1}\.\d+|MISCELLANEOUS\s+EXERCISE\s+ON\s+CHAPTER\s+{chapter_num + 1})\b",
            full_text[ex_m.end():],
        )
        chunk = full_text[ex_m.start():] if not next_ch_m else full_text[ex_m.start():ex_m.end() + next_ch_m.start()]
        answers = {}
        cur_section = f"{chapter_num}.1"
        cur_q = None
        buf = []
        sec_re = re.compile(rf"(?i)^(?:EXERCISE\s+({chapter_num}\.\d+)|MISCELLANEOUS\s+EXERCISE\s+ON\s+CHAPTER\s+{chapter_num})\b")
        q_re = re.compile(r"^(\d+)\.\s*(.*)$")
        for raw_line in chunk.splitlines():
            line = raw_line.strip()
            if not line or line.upper() in ("ANSWERS", "MATHEMATICS") or line.startswith("Reprint ") or line.isdigit():
                continue
            sm = sec_re.match(line)
            if sm:
                if cur_q:
                    answers[cur_q] = re.sub(r"\s+", " ", " ".join(buf)).strip()
                    cur_q = None
                    buf = []
                cur_section = sm.group(1) if sm.group(1) else f"{chapter_num}.Misc"
                continue
            qm = q_re.match(line)
            if qm:
                if cur_q:
                    answers[cur_q] = re.sub(r"\s+", " ", " ".join(buf)).strip()
                cur_q = f"{cur_section} Q{qm.group(1)}"
                buf = [qm.group(2)] if qm.group(2) else []
            elif cur_q:
                buf.append(line)
        if cur_q:
            answers[cur_q] = re.sub(r"\s+", " ", " ".join(buf)).strip()
        return {"unit": chapter_num, "raw_text": chunk.strip(), "answers": answers}

    return {"unit": chapter_num, "raw_text": "", "answers": {}}


def render_page_sheets(doc: pymupdf.Document, prep_dir: Path, per_sheet: int = 4, sheet_width: int = 1400, quality: int = 80) -> list[str]:
    """Pack textbook pages into compact 2x2 JPEG contact sheets for quick inspection."""
    for old in prep_dir.glob("pages_*.jpg"):
        old.unlink(missing_ok=True)
    sheet_files: list[str] = []
    cols = 2
    pad = 12
    cell_w = (sheet_width - pad * (cols + 1)) // cols

    for s_idx in range(0, len(doc), per_sheet):
        chunk_indices = list(range(s_idx, min(len(doc), s_idx + per_sheet)))
        rendered_cells: list[tuple[int, Image.Image]] = []
        for p_idx in chunk_indices:
            pix = doc[p_idx].get_pixmap(dpi=115, alpha=False)
            im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            nh = max(1, int(im.height * cell_w / im.width))
            im = im.resize((cell_w, nh), Image.Resampling.LANCZOS)
            rendered_cells.append((p_idx + 1, im))

        rows = (len(rendered_cells) + cols - 1) // cols
        row_heights = []
        for r in range(rows):
            row_items = rendered_cells[r * cols:(r + 1) * cols]
            row_heights.append(max(x[1].height for x in row_items) + 26)
        total_h = sum(row_heights) + pad * (rows + 1)
        canvas = Image.new("RGB", (sheet_width, total_h), (235, 239, 245))
        draw = ImageDraw.Draw(canvas)

        y = pad
        for r in range(rows):
            row_items = rendered_cells[r * cols:(r + 1) * cols]
            for c, (pno, im) in enumerate(row_items):
                x = pad + c * (cell_w + pad)
                draw.rectangle([x, y, x + cell_w, y + 22], fill=(20, 32, 58))
                draw.text((x + 8, y + 5), f"Page {pno}", fill=(255, 255, 255))
                canvas.paste(im, (x, y + 24))
            y += row_heights[r] + pad

        sname = f"pages_{(s_idx // per_sheet) + 1:02d}.jpg"
        canvas.save(prep_dir / sname, format="JPEG", quality=quality, optimize=True)
        sheet_files.append(sname)
    return sheet_files


def crop_pdf_region(pdf_path: Path, page_number: int, rect_frac: tuple[float, float, float, float], out_path: Path, dpi: int = 240) -> Path:
    """Render a normalized [x0, y0, x1, y1] (0..1) region of a textbook PDF page to a crisp PNG."""
    doc = pymupdf.open(pdf_path)
    page = doc[page_number - 1]
    r = page.rect
    x0, y0, x1, y1 = rect_frac
    clip = pymupdf.Rect(r.x0 + x0 * r.width, r.y0 + y0 * r.height, r.x0 + x1 * r.width, r.y0 + y1 * r.height)
    pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_path))
    return out_path


ROYALTY_FREE_LICENSES = {"public domain", "cc0", "cc-zero", "pd-usgov", "pd-old", "pd-self"}


def is_royalty_free_license(license_short: str | None, allow_cc_by: bool = False) -> bool:
    """Return True only for Public Domain / CC0 (or optionally CC-BY without NC/ND/SA restrictions)."""
    low = (license_short or "").strip().lower()
    if not low:
        return False
    if any(tok in low for tok in ("public domain", "cc0", "cc-zero", "pd-")):
        return True
    if allow_cc_by and low.startswith("cc by") and "sa" not in low and "nc" not in low and "nd" not in low:
        return True
    return False


def verify_wikimedia_royalty_free(file_titles: list[str], allow_cc_by: bool = False, timeout: int = 15) -> dict[str, dict]:
    """Query Wikimedia Commons API and verify every requested file is free-to-use / royalty-free."""
    params = urllib.parse.urlencode({
        "action": "query",
        "titles": "|".join(file_titles),
        "prop": "imageinfo",
        "iiprop": "extmetadata|url",
        "format": "json",
    })
    req = urllib.request.Request(
        f"https://commons.wikimedia.org/w/api.php?{params}",
        headers={"User-Agent": "CBSE-Videos-AssetFetcher/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    results: dict[str, dict] = {}
    for page in (data.get("query", {}).get("pages") or {}).values():
        title = page.get("title", "")
        ii = (page.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not is_royalty_free_license(lic, allow_cc_by=allow_cc_by):
            raise ValueError(f"Rejected non-royalty-free web image {title!r}: license={lic!r}")
        results[title] = {
            "license": lic,
            "page_url": ii.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{title.replace(' ', '_')}",
            "direct_url": ii.get("url"),
        }
    return results


def download_web_image(url: str, out_path: Path, timeout: int = 20) -> Path:
    """Download a web image and verify it opens cleanly via Pillow before saving to assets/."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "CBSE-Videos-AssetFetcher/1.0 (+https://github.com/)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    im = Image.open(io.BytesIO(data))
    im.verify()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return out_path


def prepare_textbook(
    subject: str,
    chapter_id: str,
    pdf_path: Path,
    out_dir: Path,
    answers_pdf: Path | None = None,
    per_sheet: int = 4,
    dpi_crops: int = 240,
) -> dict:
    if not pdf_path.exists():
        raise FileNotFoundError(f"Textbook PDF not found: {pdf_path}")

    prep_dir = out_dir / "_prep"
    assets_dir = out_dir / "assets"
    prep_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(pdf_path)
    ch_num_m = re.search(r"(\d+)", chapter_id)
    ch_num = int(ch_num_m.group(1)) if ch_num_m else 1

    pages_info: list[dict] = []
    figures: list[dict] = []
    tables: list[dict] = []
    examples: list[str] = []

    fig_re = re.compile(rf"\bFig\.\s*{ch_num}\.\d+[^\n]*")
    tab_re = re.compile(rf"\bTable\s*{ch_num}\.\d+[^\n]*")
    ex_re = re.compile(rf"\bExample\s*{ch_num}\.\d+\b")

    for idx, page in enumerate(doc, 1):
        txt = page.get_text("text")
        pages_info.append({
            "page": idx,
            "drawing_count": len(page.get_drawings()),
            "text": txt,
        })
        for f in dict.fromkeys(fig_re.findall(txt)):
            figures.append({"page": idx, "caption": re.sub(r"\s+", " ", f).strip()})
        for tb in dict.fromkeys(tab_re.findall(txt)):
            tables.append({"page": idx, "caption": re.sub(r"\s+", " ", tb).strip()})
        for ex in dict.fromkeys(ex_re.findall(txt)):
            if ex not in examples:
                examples.append(ex)

    ans_data = extract_unit_answers(answers_pdf, ch_num) if (answers_pdf and answers_pdf.exists()) else {"unit": ch_num, "answers": {}}
    sheet_files = render_page_sheets(doc, prep_dir, per_sheet=per_sheet)

    inventory = {
        "subject": subject,
        "chapter_id": chapter_id,
        "chapter_number": ch_num,
        "pdf_source": str(pdf_path.relative_to(REPO_ROOT)) if pdf_path.is_relative_to(REPO_ROOT) else str(pdf_path),
        "answers_source": str(answers_pdf.relative_to(REPO_ROOT)) if (answers_pdf and answers_pdf.is_relative_to(REPO_ROOT)) else (str(answers_pdf) if answers_pdf else None),
        "page_count": len(doc),
        "figures_detected": figures,
        "tables_detected": tables,
        "examples_detected": examples,
        "exercise_answers": ans_data.get("answers", {}),
        "page_contact_sheets": sheet_files,
        "assets_dir": str(assets_dir),
        "pages": pages_info,
    }
    inv_path = prep_dir / "chapter_inventory.json"
    inv_path.write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", default="Chemistry", help="Subject (Chemistry, Physics, Maths)")
    parser.add_argument("--chapter", required=True, help="Chapter ID (e.g., ch01..ch14)")
    parser.add_argument("--pdf", help="Path to textbook chapter PDF (e.g., docs\\Chemistry\\Part-1\\lech101.pdf)")
    parser.add_argument("--answers", help="Optional path to answers PDF (e.g., docs\\Chemistry\\Part-1\\lech1an.pdf)")
    parser.add_argument("--out", help="Override target output directory under Output/textbook/...")
    parser.add_argument("--per-sheet", type=int, default=4, help="Pages per contact sheet (default: 4)")
    parser.add_argument("--cleanup", action="store_true", help="Remove the _prep folder (preserves assets/)")
    args = parser.parse_args()

    subj, cid, auto_dir = resolve_textbook_dir(args.chapter, subject=args.subject)
    out_dir = Path(args.out).resolve() if args.out else auto_dir.resolve()

    if args.cleanup:
        prep_dir = out_dir / "_prep"
        if prep_dir.exists():
            shutil.rmtree(prep_dir)
            print(f"Cleaned up {prep_dir}")
        else:
            print(f"Nothing to clean at {prep_dir}")
        return

    if not args.pdf:
        parser.error("--pdf is required unless --cleanup is set.")

    inv = prepare_textbook(
        subject=subj,
        chapter_id=cid,
        pdf_path=Path(args.pdf).resolve(),
        out_dir=out_dir,
        answers_pdf=Path(args.answers).resolve() if args.answers else None,
        per_sheet=args.per_sheet,
    )
    print(json.dumps({
        "subject": inv["subject"],
        "chapter_id": inv["chapter_id"],
        "pages": inv["page_count"],
        "examples_count": len(inv["examples_detected"]),
        "exercise_answers_count": len(inv["exercise_answers"]),
        "contact_sheets": inv["page_contact_sheets"],
        "inventory_file": str(out_dir / "_prep" / "chapter_inventory.json"),
    }, indent=2))


if __name__ == "__main__":
    main()
