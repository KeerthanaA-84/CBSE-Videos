"""Verify local PDFs against the official CBSE subject archives."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile


BASE = "https://www.cbse.gov.in/cbsenew/"
ARCHIVES = {
    ("Maths", "Questions", 2023): "question-paper/2023/XII/MATHEMATICS.zip",
    ("Maths", "Questions", 2024): "question-paper/2024/XII/MATHEMATICS.zip",
    ("Maths", "Questions", 2025): "question-paper/2025/XII/MATHEMATICS.zip",
    ("Maths", "Questions", 2026): "question-paper/2026/XII/Mathematics.zip",
    ("Maths", "Answers", 2025): "Marking-Scheme/2025/XII/Math.zip",
    ("Maths", "Answers", 2026): "marking-scheme/2026/XII/Mathematics.zip",
    ("Physics", "Questions", 2026): "question-paper/2026/XII/Physics.zip",
    ("Physics", "Answers", 2026): "marking-scheme/2026/XII/Physics_UPD_U.zip",
}


def verify(subject, downloads):
    root = Path(__file__).resolve().parent.parent / subject
    local = {}
    for role in ("Questions", "Answers"):
        for path in (root / role).rglob("*.pdf"):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            local.setdefault((role, digest), []).append(path)
    verified, missing, excluded = [], [], []
    for (name, role, year), relative in ARCHIVES.items():
        if name != subject:
            continue
        url = BASE + relative
        archive = downloads / f"{subject}-{role}-{year}.zip"
        if not archive.exists():
            temporary = archive.with_suffix(".download")
            subprocess.run([
                "curl.exe", "-L", "--fail", "--silent", "--show-error",
                "--max-time", "300", url, "-o", str(temporary),
            ], check=True)
            temporary.replace(archive)
        with zipfile.ZipFile(archive) as source:
            for entry in source.infolist():
                if not entry.filename.lower().endswith(".pdf"):
                    continue
                if re.search(r"hindi|applied\s*math|visually|(?:55|65)[\s_(]*B|-B-0",
                             entry.filename, re.I):
                    excluded.append({
                        "official_archive_url": url, "archive_member": entry.filename,
                        "reason": "outside_english_regular_subject_paper_scope",
                    })
                    continue
                content = source.read(entry)
                digest = hashlib.sha256(content).hexdigest()
                matches = local.get((role, digest), [])
                if not matches:
                    # Preserve user files; missing official PDFs have their own directory.
                    destination = root / role / "verified" / str(year) / Path(entry.filename).name
                    if destination.exists() and destination.read_bytes() != content:
                        raise ValueError(f"Different content at {destination}")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(content)
                    matches = [destination]
                    missing.append(str(destination.relative_to(root)))
                verified.append({
                    "role": role, "verified_exam_year": year,
                    "sha256": digest, "official_archive_url": url,
                    "archive_member": entry.filename,
                    "local_paths": [str(path.relative_to(root)).replace("\\", "/")
                                    for path in matches],
                })
        print(f"{subject} {role} {year}: archive verified", flush=True)
    result = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "method": "byte_identical_sha256_against_official_cbse_zip_members",
        "listing_urls": [BASE + "question-paper.html", BASE + "marking-scheme.html"],
        "verified_sources": verified, "downloaded_missing_sources": missing,
        "excluded_archive_members": excluded,
    }
    output = root / "database" / "source-verification.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{len(verified)} official PDFs verified; {len(missing)} missing files downloaded",
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", choices=["Physics", "Maths"], required=True)
    parser.add_argument("--downloads", type=Path, required=True)
    args = parser.parse_args()
    args.downloads.mkdir(parents=True, exist_ok=True)
    verify(args.subject, args.downloads)


if __name__ == "__main__":
    main()
