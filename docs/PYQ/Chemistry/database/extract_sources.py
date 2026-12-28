"""Local PDF extraction. No source documents are sent to a service."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import re

import pymupdf


ROOT = Path(__file__).resolve().parent.parent
STOPWORDS = set(
    "the of in is to and a an which following for with on are what how "
    "write give explain calculate reaction solution compound compounds "
    "from why when at or has have this that rate acid".split()
)


def english_score(lines):
    words = re.findall(r"[a-z]+", " ".join(line["text"] for line in lines).lower())
    return sum(word in STOPWORDS for word in words)


def extract_one(args):
    path_string, cache_string, tessdata, ocr_mixed = args
    path, cache = Path(path_string), Path(cache_string)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    target = cache / f"{digest}.json"
    cached = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
    mixed_complete = cached and (
        cached.get("mixed_image_ocr_version") == 2
        or (path.parent.parent.name == "Questions" and cached.get("mixed_image_ocr"))
    )
    if cached and (not ocr_mixed or mixed_complete):
        return str(path.relative_to(ROOT)), "cached"
    pages = []
    with pymupdf.open(path) as doc:
        for page in doc:
            previous = cached["pages"][page.number] if cached else None
            mixed = (
                ocr_mixed and page.number >= 2
                and (path.parent.parent.name == "Answers" or page.number % 2 == 0)
                and len(page.get_text().strip()) >= 100 and page.get_images()
            )
            if previous and not mixed:
                pages.append(previous)
                continue
            method = "native"
            # A blank separator needs no OCR; scanned content normally fills the page.
            if len(page.get_text().strip()) < 100 and page.get_images():
                method = "ocr"
                textpage = page.get_textpage_ocr(
                    language="eng", dpi=220, full=True, tessdata=tessdata,
                )
                data = page.get_text("dict", textpage=textpage)
            elif mixed:
                method = "native_with_image_ocr"
                textpage = page.get_textpage_ocr(
                    language="eng", dpi=220, full=False, tessdata=tessdata,
                )
                data = page.get_text("dict", textpage=textpage)
            else:
                data = page.get_text("dict")
            lines = []
            for block in data["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(span["text"] for span in line["spans"]).strip()
                    if text:
                        lines.append({
                            "bbox": [round(n, 2) for n in line["bbox"]],
                            "text": text,
                        })
            lines.sort(key=lambda line: (round(line["bbox"][1] / 3), line["bbox"][0]))
            pages.append({
                "page": page.number + 1,
                "width": page.rect.width,
                "height": page.rect.height,
                "extraction": method,
                "english_score": english_score(lines),
                "embedded_image_count": len(page.get_images()),
                "lines": lines,
            })
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({
        "sha256": digest, "pages": pages, "mixed_image_ocr": ocr_mixed,
        "mixed_image_ocr_version": 2 if ocr_mixed else 0,
    }, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)
    return str(path.relative_to(ROOT)), f"{len(pages)} pages"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--tessdata", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--ocr-mixed", action="store_true",
                        help="Also OCR embedded images in English question pages and marking tables")
    args = parser.parse_args()
    if not (args.tessdata / "eng.traineddata").is_file():
        parser.error("--tessdata must contain eng.traineddata")
    args.cache.mkdir(parents=True, exist_ok=True)
    files = sorted((ROOT / "Answers").rglob("*.pdf"))
    files += sorted((ROOT / "Questions").rglob("*.pdf"))
    work = [(str(p), str(args.cache), str(args.tessdata), args.ocr_mixed) for p in files]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for name, result in pool.map(extract_one, work, chunksize=1):
            print(f"{name}: {result}", flush=True)


if __name__ == "__main__":
    main()
