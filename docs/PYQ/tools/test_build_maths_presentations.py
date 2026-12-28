import copy
from fractions import Fraction
import unittest

from pptx import Presentation
from pptx.util import Inches

from build_maths_presentations import (
    CONTENT, DATABASE, build_inventory, candidate_key, digest,
    load_json, make_metadata, make_plan, read_database, render_slide, validate_content,
)


class ProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = load_json(CONTENT)
        cls.meta, cls.questions = read_database()
        cls.meta_hash = digest((DATABASE / "meta.json").read_bytes())
        cls.chapters = load_json(DATABASE / "chapters.json")["chapters"]

    def test_curated_coverage_does_not_claim_unreviewed_archive(self):
        reviewed = validate_content(self.content, self.questions, self.meta_hash)
        inventory = build_inventory(self.questions, reviewed)
        self.assertEqual(inventory["question_count"], 2604)
        self.assertEqual(inventory["reviewed_source_questions"], 13)
        self.assertEqual(inventory["pending_source_questions"], 2591)
        self.assertEqual(len(inventory["questions"]), 2604)
        metadata = make_metadata(
            self.content, self.meta, self.questions, self.chapters,
            make_plan(self.content, self.questions, self.chapters), inventory, "planned_not_generated",
        )
        self.assertEqual(len(metadata["chapters"]), 13)
        self.assertNotIn("unclassified", [c["id"] for c in metadata["chapters"]])
        self.assertEqual(metadata["unclassified_source_questions"], 260)
        self.assertFalse(metadata["complete"])

    def test_changed_source_and_missing_mcq_options_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "database changed"):
            validate_content(self.content, self.questions, "changed")
        broken = copy.deepcopy(self.content)
        broken["items"][0]["options"].pop()
        with self.assertRaisesRegex(ValueError, "four options"):
            validate_content(broken, self.questions, self.meta_hash)

    def test_question_sequences_are_sorted_and_have_exact_thinking_gap(self):
        plan = make_plan(self.content, self.questions, self.chapters)[0]
        questions = [f for f in plan["slides"] if f["role"] == "question"]
        marks = [q["marks"] for q in questions]
        self.assertEqual(marks, sorted(marks))
        for index, frame in enumerate(plan["slides"]):
            if frame["role"] == "think":
                self.assertEqual(frame["duration_seconds"], 3.0)
                self.assertEqual(frame["narration"], "")
                before, after = plan["slides"][index - 1:index + 2:2]
                self.assertEqual(before["role"], "question")
                self.assertEqual(after["role"], "answer")
                self.assertEqual(before["options"], frame["options"])
                self.assertEqual(len(frame["options"]), 4)
                self.assertNotIn("correct_option", frame)

    def test_duplicate_candidates_preserve_formula_signs_and_marks(self):
        q = copy.deepcopy(self.questions["math-2024-65-1-1-q01"])
        original = candidate_key(q)
        q["question"]["text"] = q["question"]["text"].replace("4x + 3", "4x - 3")
        self.assertNotEqual(candidate_key(q), original)
        q["marks"] = 2
        self.assertNotEqual(candidate_key(q), original)

    def test_all_authored_frames_fit_native_slide_layout(self):
        slides = make_plan(self.content, self.questions, self.chapters)[0]["slides"]
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333333), Inches(7.5)
        for frame in slides:
            frame["duration_seconds"] = frame.get("duration_seconds", 10)
            render_slide(prs, frame, len(slides), self.questions)
        self.assertEqual(len(prs.slides), len(slides))

    def test_reviewed_case_study_answers_by_exhaustive_relation_checks(self):
        a = {1, 2, 3}
        relations = [
            {(2, 3), (3, 2)},
            {(1, 2), (1, 3), (3, 2)},
            {(1, 2), (2, 1), (1, 1)},
            {(1, 1), (1, 2), (3, 3), (2, 2)},
            {(1, 1), (1, 2), (3, 3), (2, 2), (2, 1), (2, 3), (3, 2)},
        ]
        def properties(r):
            return (
                all((x, x) in r for x in a),
                all((y, x) in r for x, y in r),
                all((x, z) in r for x, y in r for v, z in r if y == v),
            )
        self.assertEqual(properties(relations[0]), (False, True, False))
        self.assertEqual(properties(relations[2]), (False, True, False))
        self.assertEqual(properties(relations[3]), (True, False, True))
        self.assertEqual(properties(relations[4]), (True, True, False))
        additions = {(1, 1), (2, 2), (3, 3), (2, 1), (3, 1), (2, 3)}
        self.assertEqual(properties(relations[1] | additions), (True, True, True))
        self.assertEqual(len(relations[1] | additions), 9)

    def test_authored_extra_rational_steps_are_exact(self):
        for y in [Fraction(-5), Fraction(0), Fraction(2, 3), Fraction(7, 4), Fraction(10)]:
            x = (3 * y - 2) / (y - 1)
            self.assertEqual(x - 3, 1 / (y - 1))
            self.assertEqual((x - 2) / (x - 3), y)
            x = (3 * y + 2) / (5 * y - 3)
            self.assertEqual(x - Fraction(3, 5), 19 / (5 * (5 * y - 3)))
            self.assertEqual((3 * x + 2) / (5 * x - 3), y)


if __name__ == "__main__":
    unittest.main()
