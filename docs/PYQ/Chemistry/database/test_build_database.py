import unittest

from build_database import (
    answer_options, chapter_tags, find_anchors, paper_code, select_pages, steps_from,
)


def line(text, x, y, width=80):
    return {"text": text, "bbox": [x, y, x + width, y + 12]}


def page(number, lines, score=40):
    return {"page": number, "width": 600, "height": 840,
            "english_score": score, "lines": lines}


class ExtractionTests(unittest.TestCase):
    def test_code_normalizes_irregular_set_filenames(self):
        self.assertEqual(paper_code("XII_043_Chemistry_MS_56_1- 2.pdf"), "56/1/2")
        self.assertEqual(paper_code("043_56_1_3_English.pdf"), "56/1/3")

    def test_numbered_general_instructions_are_not_questions(self):
        pages = [page(3, [
            line("1.", 80, 110), line("This question paper contains 12 questions", 105, 110),
            line("SECTION A", 250, 260),
            line("1.", 72, 290), line("Define rate of reaction.", 100, 290),
            line("2.", 72, 360), line("Write Nernst equation.", 100, 360),
        ])]
        anchors, _ = find_anchors(pages, "Questions", 12)
        self.assertEqual([(a["number"], a["y"]) for a in anchors], [(1, 290), (2, 360)])

    def test_displaced_mcq_value_point_belongs_to_second_row(self):
        pages = [page(3, [
            line("1.", 74, 190, 12), line("(a)", 99, 190),
            line("(c) / Award full mark if attempted", 99, 211),
            line("2.", 74, 217, 12), line("3.", 74, 238, 12),
            line("(d)", 99, 238),
        ])]
        anchors, _ = find_anchors(pages, "Answers", 35)
        self.assertEqual(anchors[1]["y"], 211)

    def test_dotted_alternative_labels_and_bottom_formula_are_preserved(self):
        pages = [page(3, [
            line("16.", 60, 390, 18), line("17.(A)", 52, 420, 35),
            line("17.(B)", 52, 570, 35), line("18.", 60, 745, 18),
            line("3", 300, 716, 6),
            line("MS-Chemistry/043/56-2-1", 42, 786, 160),
        ])]
        # The test starts at 16, so supply earlier row labels too.
        pages[0]["lines"][:0] = [line(f"{i}.", 60, 140 + i * 14, 18) for i in range(1, 16)]
        anchors, _ = find_anchors(pages, "Answers", 33)
        self.assertIn(18, [a["number"] for a in anchors])
        self.assertEqual(sum(a["number"] == 17 for a in anchors), 2)

    def test_multiple_mcq_answers_are_not_collapsed_to_one(self):
        self.assertEqual(answer_options([{"lines": [line("A/B", 100, 150)]}]), ["A", "B"])
        self.assertEqual(answer_options([{"lines": [line("Because of resonance", 100, 150)]}]), [])

    def test_ocr_table_border_noise_cannot_replace_the_key_letter(self):
        self.assertEqual(answer_options([{"lines": [
            line("a", 28, 128, 30), line("1", 33, 130, 8),
            line("(B)", 68, 130, 16), line("1", 528, 130, 8),
        ]}]), ["B"])

    def test_english_selection_rejects_unconfirmed_alternation(self):
        data = {"pages": [
            page(1, [], 40), page(2, [], 1),
            page(3, [line("GENERAL INSTRUCTIONS: question paper", 70, 100)], 50),
            page(4, [], 5), page(5, [], 45),
        ]}
        selected, _ = select_pages(data, "Questions")
        self.assertEqual([p["page"] for p in selected], [3, 5])
        data["pages"][3]["english_score"] = 100
        with self.assertRaises(ValueError):
            select_pages(data, "Questions")

    def test_historical_chapter_not_forced_into_current_syllabus(self):
        result = chapter_tags("Explain lyophilic colloids and coagulation.", "")
        self.assertEqual(result["primary"], "legacy-surface-chemistry")
        self.assertTrue(result["review_required"])

    def test_steps_exclude_number_and_marks_columns(self):
        segments = [{"lines": [
            line("6.", 82, 150, 12), line("t = 0.693/k", 107, 150, 150),
            line("1", 517, 150, 9),
        ]}]
        self.assertEqual([s["text"] for s in steps_from(segments)], ["t = 0.693/k"])


if __name__ == "__main__":
    unittest.main()
