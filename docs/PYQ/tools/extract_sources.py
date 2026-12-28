"""Extract PDF text and embedded-image text locally for a subject database."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re

import pymupdf


VERSION = 2
WORDS = set(
    "the of in is to and a an which following for with on are what how "
    "write give explain calculate from why when at or has have this that "
    "find given show prove function current field probability".split()
)


def english_score(lines):
    return sum(word in WORDS for word in re.findall(
        r"[a-z]+", " ".join(line["text"] for line in lines).lower(),
    ))


def extract_one(work):
    filename, cache_dir, tessdata = work
    path = Path(filename)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    target = Path(cache_dir) / f"{digest}.json"
    cached = None
    if target.exists():
        cached = json.loads(target.read_text(encoding="utf-8"))
        if cached.get("extraction_version") == VERSION:
            return filename, "cached"
    pages = []
    with pymupdf.open(path) as document:
        for page in document:
            native = page.get_text()
            images = len(page.get_images())
            vector_text = len(native.strip()) < 100 and not images and bool(page.get_drawings())
            if cached and not vector_text:
                pages.append(cached["pages"][page.number])
                continue
            method = "native"
            if len(native.strip()) < 100 and (images or vector_text):
                method = "ocr"
                textpage = page.get_textpage_ocr(
                    language="eng", dpi=220, full=True, tessdata=tessdata,
                )
                data = page.get_text("dict", textpage=textpage)
            elif images:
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
                    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
                    if text.strip():
                        lines.append({
                            "bbox": [round(value, 2) for value in line["bbox"]],
                            "text": text.strip(),
                        })
            lines.sort(key=lambda line: (round(line["bbox"][1] / 3), line["bbox"][0]))
            pages.append({
                "page": page.number + 1,
                "width": page.rect.width, "height": page.rect.height,
                "extraction": method, "embedded_image_count": images,
                "english_score": english_score(lines), "lines": lines,
            })
    # Identical PDFs can occur under different filenames in the same inventory.
    temporary = target.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({
        "sha256": digest, "extraction_version": VERSION, "pages": pages,
    }, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)
    return filename, f"{len(pages)} pages"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", choices=["Physics", "Maths"], required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    if not (args.tessdata / "eng.traineddata").is_file():
        parser.error("--tessdata must contain eng.traineddata")
    args.cache.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent / args.subject
    files = sorted((root / "Answers").rglob("*.pdf"))
    files += sorted((root / "Questions").rglob("*.pdf"))
    work = [(str(path), str(args.cache), str(args.tessdata)) for path in files]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for filename, result in pool.map(extract_one, work, chunksize=1):
            print(f"{Path(filename).relative_to(root)}: {result}", flush=True)


if __name__ == "__main__":
    main()
