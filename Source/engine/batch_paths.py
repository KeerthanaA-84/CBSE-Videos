"""Shared chapter, part, and common-asset path resolution for CBSE PYQ tools."""

from __future__ import annotations

from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parents[2]
PYQ_OUTPUT_ROOT = REPO_ROOT / "Output" / "PYQ"
TEXTBOOK_OUTPUT_ROOT = REPO_ROOT / "Output" / "textbook"
COMMON_DIR = REPO_ROOT / "Output" / "common"
COMMON_WELCOME = COMMON_DIR / "welcome.mp4"
COMMON_THANKYOU = COMMON_DIR / "ThankYou.mp4"

PYQ_CHAPTER_FOLDERS: dict[str, dict[str, str]] = {
    "Maths": {
        "ch01": "ch01_Relations_and_Functions",
        "ch02": "ch02_Inverse_Trigonometric_Functions",
        "ch03": "ch03_Matrices",
        "ch04": "ch04_Determinants",
        "ch05": "ch05_Continuity_and_Differentiability",
        "ch06": "ch06_Application_of_Derivatives",
        "ch07": "ch07_Integrals",
        "ch08": "ch08_Application_of_Integrals",
        "ch09": "ch09_Differential_Equations",
        "ch10": "ch10_Vector_Algebra",
        "ch11": "ch11_Three_Dimensional_Geometry",
        "ch12": "ch12_Linear_Programming",
        "ch13": "ch13_Probability",
    },
    "Physics": {
        "ch01": "ch01_Electric_Charges_and_Fields",
        "ch02": "ch02_Electrostatic_Potential_and_Capacitance",
        "ch03": "ch03_Current_Electricity",
        "ch04": "ch04_Moving_Charges_and_Magnetism",
        "ch05": "ch05_Magnetism_and_Matter",
        "ch06": "ch06_Electromagnetic_Induction",
        "ch07": "ch07_Alternating_Current",
        "ch08": "ch08_Electromagnetic_Waves",
        "ch09": "ch09_Ray_Optics_and_Optical_Instruments",
        "ch10": "ch10_Wave_Optics",
        "ch11": "ch11_Dual_Nature_of_Radiation_and_Matter",
        "ch12": "ch12_Atoms",
        "ch13": "ch13_Nuclei",
        "ch14": "ch14_Semiconductor_Electronics",
    },
    "Chemistry": {
        "ch01": "ch01_Solutions",
        "ch02": "ch02_Electrochemistry",
        "ch03": "ch03_Chemical_Kinetics",
        "ch04": "ch04_d_and_f_Block_Elements",
        "ch05": "ch05_Coordination_Compounds",
        "ch06": "ch06_Haloalkanes_and_Haloarenes",
        "ch07": "ch07_Alcohols_Phenols_and_Ethers",
        "ch08": "ch08_Aldehydes_Ketones_and_Carboxylic_Acids",
        "ch09": "ch09_Amines",
        "ch10": "ch10_Biomolecules",
    },
}

# Preserve CHAPTER_FOLDERS for backwards compatibility with Maths-default callers
CHAPTER_FOLDERS: dict[str, str] = PYQ_CHAPTER_FOLDERS["Maths"]

TEXTBOOK_CHAPTER_FOLDERS: dict[str, dict[str, str]] = {
    "Chemistry": PYQ_CHAPTER_FOLDERS["Chemistry"],
    "Maths": PYQ_CHAPTER_FOLDERS["Maths"],
    "Physics": PYQ_CHAPTER_FOLDERS["Physics"],
}

PART_SPECS: dict[str, dict] = {
    "part1": {"folder": "part1_mcqs", "marks": [1]},
    "part2": {"folder": "part2_subjective", "marks": [2, 3, 4, 5]},
}

_PART_ALIASES: dict[str, str] = {}
for _pk, _spec in PART_SPECS.items():
    _num = _pk.replace("part", "")
    _PART_ALIASES[_pk] = _pk
    _PART_ALIASES[_num] = _pk
    _PART_ALIASES[f"p{_num}"] = _pk
    _PART_ALIASES[_spec["folder"].lower()] = _pk


def normalize_subject(subject: str) -> str:
    low = (subject or "Maths").strip().lower()
    if low in ("math", "maths", "mathematics"):
        return "Maths"
    if low in ("chem", "chemistry"):
        return "Chemistry"
    if low in ("phys", "physics"):
        return "Physics"
    return subject.strip()


def resolve_pyq_db_dir(subject: str = "Maths") -> Path:
    subj = normalize_subject(subject)
    return REPO_ROOT / "docs" / "PYQ" / subj / "database"


def normalize_chapter(value: str, subject: str = "Maths") -> tuple[str, str]:
    """Normalize 'ch3', '03', '3', 'ch03', or 'ch03_Matrices' -> ('ch03', 'ch03_Matrices')."""
    subj = normalize_subject(subject)
    folders = PYQ_CHAPTER_FOLDERS.get(subj)
    if not folders:
        raise ValueError(f"Unknown PYQ subject '{subject}'. Expected Maths, Physics, or Chemistry.")
    raw = (value or "").strip()
    low = raw.lower()
    for cid, folder in folders.items():
        if low == cid or low == folder.lower():
            return cid, folder
    m = re.fullmatch(r"(?:ch)?0*(\d{1,2})(?:_.*)?", low)
    if m:
        cid = f"ch{int(m.group(1)):02d}"
        if cid in folders:
            return cid, folders[cid]
    valid = ", ".join(folders.keys())
    raise ValueError(f"Unknown chapter '{value}' for subject '{subj}'. Expected one of: {valid}")


def normalize_part(value: str) -> tuple[str, str, list[int]]:
    """Normalize 'part1', '1', 'p1', or 'part1_mcqs' -> ('part1', 'part1_mcqs', [1])."""
    raw = (value or "").strip()
    key = _PART_ALIASES.get(raw.lower())
    if key:
        spec = PART_SPECS[key]
        return key, spec["folder"], list(spec["marks"])
    valid = ", ".join(f"{k} ({v['folder']})" for k, v in PART_SPECS.items())
    raise ValueError(f"Unknown part '{value}'. Expected one of: {valid}")


def resolve_chapter_dir(chapter: str, subject: str = "Maths") -> tuple[str, Path]:
    subj = normalize_subject(subject)
    cid, folder = normalize_chapter(chapter, subject=subj)
    return cid, PYQ_OUTPUT_ROOT / subj / folder


def resolve_batch_dir(chapter: str, part: str, subject: str = "Maths") -> tuple[str, str, list[int], Path]:
    subj = normalize_subject(subject)
    cid, ch_dir = resolve_chapter_dir(chapter, subject=subj)
    pkey, part_folder, marks = normalize_part(part)
    return cid, pkey, marks, ch_dir / part_folder


def normalize_textbook_chapter(chapter: str, subject: str = "Chemistry") -> tuple[str, str]:
    subj = normalize_subject(subject)
    folders = TEXTBOOK_CHAPTER_FOLDERS.get(subj, {})
    raw = (chapter or "").strip()
    low = raw.lower()
    if low == "mindmap":
        return "mindmap", "mindmap"
    for cid, folder in folders.items():
        if low == cid or low == folder.lower():
            return cid, folder
    m = re.fullmatch(r"(?:ch)?0*(\d{1,2})(?:_.*)?", low)
    if m:
        cid = f"ch{int(m.group(1)):02d}"
        if cid in folders:
            return cid, folders[cid]
        return cid, raw if "_" in raw else cid
    raise ValueError(f"Unknown textbook chapter '{chapter}' for subject '{subj}'.")


def resolve_textbook_dir(chapter: str, subject: str = "Chemistry") -> tuple[str, str, Path]:
    subj = normalize_subject(subject)
    cid, folder = normalize_textbook_chapter(chapter, subj)
    return subj, cid, TEXTBOOK_OUTPUT_ROOT / subj / folder


def ensure_all_chapter_dirs(subject: str = "Maths") -> list[Path]:
    subj = normalize_subject(subject)
    folders = PYQ_CHAPTER_FOLDERS.get(subj, {})
    root = PYQ_OUTPUT_ROOT / subj
    created = []
    for folder in folders.values():
        d = root / folder
        d.mkdir(parents=True, exist_ok=True)
        created.append(d)
    return created
