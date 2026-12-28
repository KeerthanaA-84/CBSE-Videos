"""Focused guards for loss-aware Maths cleanup and repeat provenance."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from clean_maths_database import (
    build_groups, classify, clean_text, fingerprint, option_blocks, prepare_record, relative_assets,
)
from validate_clean_maths_database import contained_path


def occurrence(identifier, code="65/1/1", text="What is x + 1?", image_hash="same"):
    paper = "2024-" + code.replace("/", "-")
    qsource, asource = paper + "-questions", paper + "-answers"
    segment = {"source_id": qsource, "page": 3, "image": {"sha256": image_hash}}
    return {
        "id": identifier, "paper_id": paper, "year": 2024, "exam_term": "annual",
        "paper_code": code, "series_group": int(code.split("/")[1]), "set": int(code.split("/")[2]),
        "question_number": 1, "section": "A", "marks": 1, "question_type": "mcq",
        "is_mcq": True, "mcq_subtype": "single_correct",
        "question": {"text": text, "segments": [segment], "shared_instructions_text": None},
        "answer": {"text": "(A) 2", "correct_options": ["A"],
                   "segments": [{**segment, "source_id": asource}]},
        "chapter": {"primary": "ch03", "chapter_ids": ["ch03"]},
        "review": {"flags": ["formula_and_answer_need_manual_source_review"], "video_ready": False},
        "cleanup": {"answer_text_changed": True},
    }


def catalog(*records):
    return {segment["source_id"]: {
        "id": segment["source_id"], "paper_code": q["paper_code"], "year": q["year"],
        "year_from_folder": 2025, "original_path": "Questions/original.pdf",
        "sha256": q["id"] + role,
    } for q in records for role in ("question", "answer") for segment in q[role]["segments"]}


class CleanupTests(unittest.TestCase):
    def test_symbol_cleanup_preserves_powers_and_unmapped_evidence(self):
        text, changes = clean_text("\uf070 \uf0a3 x\u00b2 \uf02d \uf8eb \ue123")
        self.assertEqual(text, "\u03c0 \u2264 x\u00b2 \u2212 \u239b \ue123")
        self.assertTrue(changes)
        self.assertNotEqual(text, "\u03c0 \u2264 x2 - (")

    def test_task_specific_chapters_override_incidental_function_and_matrix_words(self):
        original = {"primary": "unclassified"}
        cases = {
            "Differentiate sin-1 x with respect to x": "ch05",
            "Integrate cos-1 x dx": "ch07",
            "For a matrix A, find determinant of A": "ch04",
            "Maximize the objective function in a linear programming problem": "ch12",
            "Find the equation of the line in vector form": "ch11",
            "Find a unit vector perpendicular to both vectors": "ch10",
            "Find distance of point P(a,b,c) from y-axis": "ch11",
            "Find dy = x/y, if 5x + 5y = 5x+y, dx": "ch05",
            "Differentiate the determinant of this matrix with respect to x": "ch05",
            "Find the maximum area of a rectangle inscribed in the ellipse": "ch06",
            "Find a unit vector inclined at an angle to the other vectors": "ch10",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                chapter = classify(text, "", original)
                self.assertEqual(chapter["primary"], expected)
                self.assertTrue(chapter["review_required"])

    def test_all_options_come_from_this_papers_instructions(self):
        options = option_blocks(
            "Statements labelled Assertion (A) and Reason (R).\n"
            "(a) Both true, R explains A.\n(b) Both true, not explanation.\n"
            "(c) A true, R false.\n(d) Both false."
        )
        self.assertEqual([o["label"] for o in options], list("ABCD"))
        self.assertEqual(options[-1]["text"], "Both false.")

    def test_exact_repeat_retains_every_source_paper_and_is_not_silently_verified(self):
        first, second = occurrence("first"), occurrence("second", "65/1/2")
        groups = build_groups([first, second], catalog(first, second), {})
        self.assertEqual(len(groups), 1)
        self.assertEqual([o["paper_code"] for o in groups[0]["source_occurrences"]], ["65/1/1", "65/1/2"])
        for source in groups[0]["source_occurrences"]:
            self.assertEqual(source["question_sources"][0]["year_from_folder"], 2025)
            self.assertIn("original_path", source["question_sources"][0])
            self.assertIn("sha256", source["answer_sources"][0])
            self.assertTrue(source["cleanup"]["answer_text_changed"])
        self.assertFalse(groups[0]["review"]["video_ready"])
        self.assertEqual(groups[0]["deduplication"]["status"], "exact_text_candidate_not_verified")

    def test_sign_exponent_options_and_marks_are_not_fuzzy_merged(self):
        first = occurrence("first", text="x^2 + 1\n(A) 2\n(B) 3\n(C) 4\n(D) 5")
        for text, marks in [
            ("x^2 - 1\n(A) 2\n(B) 3\n(C) 4\n(D) 5", 1),
            ("x^3 + 1\n(A) 2\n(B) 3\n(C) 4\n(D) 5", 1),
            ("x^2 + 1\n(A) 3\n(B) 2\n(C) 4\n(D) 5", 1),
            (first["question"]["text"], 2),
        ]:
            other = deepcopy(first)
            other["question"]["text"], other["marks"] = text, marks
            self.assertNotEqual(fingerprint(first), fingerprint(other))

    def test_diagram_variants_require_identical_visual_evidence_for_candidate_grouping(self):
        first = occurrence("first", text="Find the area in the figure.", image_hash="one")
        second = occurrence("second", text="Find the area in the figure.", image_hash="two")
        self.assertNotEqual(fingerprint(first), fingerprint(second))
        first["question"]["text"] = second["question"]["text"] = "The graph of a function is as shown."
        self.assertNotEqual(fingerprint(first), fingerprint(second))

    def test_verified_repeat_does_not_certify_unreviewed_mathematics(self):
        first, second = occurrence("first"), occurrence("second", "65/1/2")
        duplicate = {"id": "reviewed-repeat", "basis": "Both source question crops compared."}
        groups = build_groups([first, second], catalog(first, second), {},
                              {"first": duplicate, "second": duplicate})
        self.assertEqual(groups[0]["deduplication"]["status"], "reviewed_equivalent")
        self.assertFalse(groups[0]["review"]["video_ready"])
        self.assertNotIn("duplicate_equivalence_requires_visual_confirmation",
                         groups[0]["review"]["flags"])

    def test_source_checked_key_repairs_letter_without_certifying_ocr_question(self):
        record = occurrence("checked-key")
        record["question"]["segments"][0]["extraction"] = "ocr"
        segments = [{
            "text": "Sol.\nunreadable", "source_id": record["paper_id"] + "-answers",
            "page": 3, "page_width": 600, "extraction": "ocr", "image": None,
            "bbox_pdf_points": [12, 90, 588, 130],
            "lines": [{"text": "Sol.", "bbox": [58, 100, 80, 115]},
                      {"text": "unreadable", "bbox": [105, 100, 200, 115]}],
        }]
        key = {"correct_options": ["C"], "text": "-4", "basis": "visual_official_key_check"}
        result = prepare_record(record, segments, None, {}, answer_key_override=key)
        self.assertEqual(result["answer"]["correct_option"], "C")
        self.assertEqual(result["answer"]["source_checked_key"], key)
        self.assertFalse(result["review"]["video_ready"])
        self.assertNotIn("official_mcq_option_not_extracted", result["review"]["flags"])
        with self.assertRaises(ValueError):
            prepare_record(record, segments, None, {}, answer_key_override={
                **key, "correct_options": ["E"],
            })

    def test_relocated_assets_are_nonmutating_and_cannot_escape_allowed_parent_assets(self):
        original = {"image": {"path": "assets/ab/example.webp"}}
        self.assertEqual(relative_assets(original)["image"]["path"], "../assets/ab/example.webp")
        self.assertEqual(original["image"]["path"], "assets/ab/example.webp")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(
                contained_path(root / "cleaned", "../assets/file.webp", root / "assets"),
                (root / "assets" / "file.webp").resolve(),
            )
            with self.assertRaises(ValueError):
                contained_path(root / "cleaned", "../../outside.webp", root / "assets")


if __name__ == "__main__":
    unittest.main()
