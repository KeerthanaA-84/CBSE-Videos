import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf

from build_database import (
    Builder, answer_blocks, answer_options, find_anchors, navigation_anchors,
    refine_answer_anchors, refine_question_anchors, restore_native_answer_labels,
    select_pages, value_lines,
)
from extract_sources import extract_one
from subjects import exam_pattern


def line(text, y, x=70):
    return {"text": text, "bbox": [x, y, x + 120, y + 10]}


def page(number, lines):
    return {"page": number, "width": 600, "height": 800, "lines": lines,
            "extraction": "ocr", "english_score": 50}


def segment(lines):
    return {"page_width": 600, "lines": lines}


class ExtractionTests(unittest.TestCase):
    def test_answer_table_does_not_start_at_evaluator_policy_value_points(self):
        pages = [
            page(1, [line("1. The marking scheme carries suggested value points for answers.", 80),
                     line("2. Evaluation policy must be followed.", 140)]),
            page(2, [line("Questions in SECTION A carry one mark.", 100)]),
            page(3, [line("EXPECTED OUTCOMES/VALUE POINTS", 50),
                     line("SECTION A", 80), line("1. Actual mathematics question", 120)]),
        ]
        selected, details = select_pages(pages, "Answers")
        self.assertEqual([p["page"] for p in selected], [3])
        self.assertEqual(details["start_page"], 3)
        with self.assertRaisesRegex(ValueError, "Answer table"):
            select_pages(pages[:2], "Answers")

    def test_answer_table_accepts_reversed_expected_answer_column_header(self):
        pages = [page(1, [line("The marking scheme carries only suggested value points.", 100)]),
                 page(3, [line("VALUE POINTS/EXPECTED ANSWERS", 100)])]
        selected, info = select_pages(pages, "Answers")
        self.assertEqual(selected[0]["page"], 3)
        self.assertEqual(info["start_page"], 3)

    def test_merged_key_uses_internal_set_boundaries(self):
        pages = [page(1, [line("55/1/1", 50)]), page(2, [line("continued", 50)]),
                 page(3, [line("55/1/2", 50)])]
        blocks = answer_blocks(pages, "55", "merged.pdf")
        self.assertEqual([p["page"] for p in blocks["55/1/1"]], [1, 2])
        self.assertEqual([p["page"] for p in blocks["55/1/2"]], [3])

    def test_question_labels_recover_ocr_eleven_and_comma(self):
        pages = [page(3, [line("SECTION A", 40), line("1. Find", 100),
                          line("2, Calculate", 150), line("ll. Find", 300)])]
        anchors, _ = find_anchors(pages, "Questions", 14, "65")
        self.assertEqual([a["number"] for a in anchors], [1, 2, 11])

    def test_reprinted_options_are_not_answers(self):
        segments = [segment([line("(A) question option", 50),
                             line("(B) question option", 70),
                             line("Sol. (D) correct value", 130)])]
        self.assertEqual(answer_options(segments, require_marker=True), ["D"])
        self.assertNotIn("question option", " ".join(l["text"] for _, l in value_lines(segments)))

    def test_missing_solution_marker_is_not_a_guessed_option(self):
        self.assertEqual(answer_options([segment([line("(A) prompt", 50)])],
                                        require_marker=True), [])

    def test_numbered_answer_row_is_not_confused_with_reprinted_options(self):
        segments = [segment([line("Q5.", 40, 58), line("(A) question option", 70, 105),
                             line("(C) official answer", 171, 105), line("A5.", 173, 58)])]
        self.assertEqual(answer_options(segments, require_marker=True), ["C"])
        self.assertNotIn("question option", " ".join(l["text"] for _, l in value_lines(segments)))
        self.assertEqual(answer_options([segment([line("A5. (B) zero", 100, 58)])],
                                        require_marker=True), ["B"])

    def test_native_margin_labels_repair_ocr_without_replacing_math(self):
        document = MagicMock()
        document.__getitem__.return_value.get_text.return_value = {"blocks": [{
            "lines": [
                {"bbox": [58, 100, 80, 115], "spans": [{"text": "Q5."}]},
                {"bbox": [58, 200, 80, 215], "spans": [{"text": "A5."}]},
            ],
        }]}
        document.__getitem__.return_value.rect.width = 600
        document.__getitem__.return_value.rect.height = 800
        document.__getitem__.return_value.get_image_info.return_value = []
        pages = [page(3, [line("QS.", 101, 58), line("x^2 + 5x + 1", 130, 110),
                          line("AS.", 201, 58)])]
        repaired = restore_native_answer_labels(document, pages)
        texts = [l["text"] for l in repaired[0]["lines"]]
        self.assertIn("Q5.", texts)
        self.assertIn("A5.", texts)
        self.assertIn("x^2 + 5x + 1", texts)
        self.assertNotIn("QS.", texts)
        self.assertEqual(pages[0]["lines"][0]["text"], "QS.")

    def test_answer_boundary_includes_matrix_above_printed_question_label(self):
        document = MagicMock()
        page_mock = document.__getitem__.return_value
        page_mock.rect.width = 600
        page_mock.rect.height = 800
        page_mock.get_image_info.return_value = [
            {"bbox": [85, 145, 500, 300]}, {"bbox": [85, 320, 500, 360]},
        ]
        anchors = refine_answer_anchors(document, [
            {"number": 6, "page": 4, "x": 54, "y": 174},
        ])
        self.assertEqual(anchors[0]["y"], 145)
        values = value_lines([segment([
            line("wrong reprinted option", 145), line("first numerator", 305),
            {**line("Sol.", 325, 54), "value_top": 304}, line("denominator", 335),
        ])])
        self.assertIn("first numerator", [l["text"] for _, l in values])
        self.assertNotIn("wrong reprinted option", [l["text"] for _, l in values])

    def test_native_math_rows_expand_start_but_not_to_previous_options(self):
        document = MagicMock()
        document.__getitem__.return_value.get_text.return_value = {"blocks": [{
            "lines": [
                {"bbox": [110, 440, 150, 457], "spans": [{"text": "previous option"}]},
                {"bbox": [110, 470, 150, 487], "spans": [{"text": "1 3 1"}]},
                {"bbox": [110, 490, 150, 507], "spans": [{"text": "k 0 1"}]},
            ],
        }]}
        anchors = refine_question_anchors(document, [page(7, [])], [
            {"number": 13, "page": 7, "x": 29, "y": 490},
        ])
        self.assertEqual(anchors[0]["y"], 470)

    def test_native_math_expansion_does_not_absorb_previous_question_or_case_study(self):
        document = MagicMock()
        document.__getitem__.return_value.get_text.return_value = {"blocks": [{
            "lines": [
                {"bbox": [70, 260, 400, 280], "spans": [{"text": "23. Find all the vectors"}]},
                {"bbox": [70, 281, 400, 300], "spans": [{"text": "i + j + k"}]},
                {"bbox": [70, 301, 500, 320], "spans": [{"text": "Position vectors of A, B and C"}]},
            ],
        }]}
        anchors = refine_question_anchors(document, [page(11, [])], [
            {"number": 24, "page": 11, "x": 29, "y": 308},
        ])
        self.assertEqual(anchors[0]["y"], 308)

    def test_adjacent_question_math_cannot_expand_across_previous_question_midpoint(self):
        document = MagicMock()
        document.__getitem__.return_value.get_text.return_value = {"blocks": [{
            "lines": [
                {"bbox": [110, 328, 150, 347], "spans": [{"text": "dy"}]},
                {"bbox": [110, 349, 150, 367], "spans": [{"text": "dx"}]},
                {"bbox": [110, 370, 150, 387], "spans": [{"text": "3"}]},
            ],
        }]}
        anchors = refine_question_anchors(document, [page(11, [])], [
            {"number": 22, "page": 11, "x": 68, "y": 335},
            {"number": 23, "page": 11, "x": 68, "y": 371},
        ])
        self.assertGreaterEqual(anchors[1]["y"], 353)

    def test_shared_assertion_options_cannot_become_previous_answer(self):
        segments = [segment([line("Sol.", 100), line("unreadable option", 103),
                             line("Assertion - Reason Based Questions", 150),
                             line("(A) Both are true", 180)])]
        self.assertEqual(answer_options(segments, require_marker=True), [])

    def test_explicit_value_and_inline_number_are_supported(self):
        self.assertEqual(answer_options([segment([line("1. (B) zero", 100)])]), ["B"])
        self.assertEqual(answer_options([segment([line("Ans. (A) or (C)", 100)])],
                                        require_marker=True), ["A", "C"])

    def test_navigation_keeps_first_internal_choice_and_partial_coverage(self):
        document = pymupdf.open()
        document.new_page()
        document.new_page()
        source = document[0]
        for number in range(1, 10):
            y = number * 24
            source.insert_text((30, y), f"{number}.")
            source.insert_link({"kind": pymupdf.LINK_GOTO,
                                "from": pymupdf.Rect(25, y - 15, 55, y + 3),
                                "page": 1, "to": pymupdf.Point(60, number * 30)})
        source.insert_text((30, 260), "2.")
        source.insert_link({"kind": pymupdf.LINK_GOTO,
                            "from": pymupdf.Rect(25, 245, 55, 263),
                            "page": 1, "to": pymupdf.Point(60, 700)})
        with pymupdf.open(stream=document.tobytes(), filetype="pdf") as reopened:
            anchors = navigation_anchors(reopened, 10)
        document.close()
        self.assertEqual(len(anchors), 9)
        self.assertEqual(anchors[1]["y"], 60)

    def test_anchored_image_only_row_is_not_discarded(self):
        builder = Builder("Physics", Path("."), images=False)
        p = page(3, [])
        anchors = [{"number": 1, "page": 3, "y": 100},
                   {"number": 2, "page": 3, "y": 140}]
        segments = builder.segments([p], anchors, None, {"id": "test", "sha256": "test"})
        self.assertEqual(len(segments[1]), 1)
        self.assertEqual(segments[1][0]["text"], "")

    def test_english_region_clamps_crop_padding(self):
        builder = Builder("Maths", Path("."), images=False)
        p = {**page(3, [line("1. English", 205)]), "content_top": 200, "content_bottom": 250}
        segments = builder.segments([p], [{"number": 1, "page": 3, "y": 205}],
                                    None, {"id": "test", "sha256": "test"})
        box = segments[1][0]["bbox_pdf_points"]
        self.assertGreaterEqual(box[1], 200)
        self.assertLessEqual(box[3], 250)

    def test_physics_2023_has_three_assertion_questions_not_four(self):
        builder = Builder("Physics", Path("."), images=False)
        p = page(3, [line("15. Ordinary MCQ", 100),
                     line("Note: In question number 16 to 18 two statements are given", 160),
                     line("Assertion (A) and Reason (R)", 180),
                     line("(A) Both are true", 200), line("16. Assertion", 300)])
        anchors = [{"number": 15, "page": 3, "y": 100},
                   {"number": 16, "page": 3, "y": 300}]
        context = builder.shared_instructions([p], anchors, None,
                                               {"id": "test"}, exam_pattern("Physics", 2023))
        self.assertEqual(context["question_numbers"], [16, 17, 18])
        self.assertIn("(A) Both are true", context["text"])
        self.assertNotIn("Ordinary MCQ", context["text"])

    def test_vector_only_page_uses_full_ocr_without_embedded_images(self):
        p = MagicMock()
        p.number, p.rect = 0, pymupdf.Rect(0, 0, 600, 800)
        p.get_images.return_value = []
        p.get_drawings.return_value = [{"type": "s"}]
        p.get_text.side_effect = [
            "", {"blocks": [{"lines": [{"bbox": [20, 40, 100, 60],
                                       "spans": [{"text": "SECTION A"}]}]}]},
        ]
        document = MagicMock()
        document.__enter__.return_value = [p]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vector.pdf"
            path.write_bytes(b"test PDF represented by mock")
            with patch("extract_sources.pymupdf.open", return_value=document):
                extract_one((str(path), directory, "local-tessdata"))
        p.get_textpage_ocr.assert_called_once_with(
            language="eng", dpi=220, full=True, tessdata="local-tessdata",
        )

    def test_recovery_excludes_actual_solution_and_requires_marker(self):
        builder = Builder("Maths", Path("."), images=False)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.pdf"
            with pymupdf.open() as document:
                document.new_page()
                document.save(path)
            builder.source_paths["key"] = path
            original = {**segment([line("38. Exact prompt", 60), line("Ans", 150),
                                   line("Solution value", 180)]),
                        "source_id": "key", "page": 1, "bbox_pdf_points": [12, 50, 580, 220],
                        "text": "prompt and solution", "image": None}
            recovered = builder.recover_prompt([original])
            self.assertEqual(recovered[0]["text"], "38. Exact prompt")
            self.assertLess(recovered[0]["bbox_pdf_points"][3], 150)
            with self.assertRaisesRegex(ValueError, "Cannot safely isolate"):
                builder.recover_prompt([{**original, "lines": [line("Prompt without marker", 60)]}])


if __name__ == "__main__":
    unittest.main()
