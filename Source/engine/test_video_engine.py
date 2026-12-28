"""Focused tests for the reusable multi-subject Track A video engine and merge utility."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import imageio_ffmpeg

sys.path.insert(0, str(Path(__file__).resolve().parent))

from merge_videos import filter_manifest_clips, merge_clips, merge_from_manifest, probe_clip
from prep_batch import prepare_batch
from video_engine import (
    compute_clip_signature,
    normalize_spoken_text,
    plan_clips,
    resolve_narration_segment,
    save_json,
    validate_narration,
    validate_project,
    verify_source_chapter,
)


def make_tiny_mp4(path: Path, color: str = "navy", seconds: float = 0.6):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000",
        "-shortest", str(path),
    ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class VideoEngineTests(unittest.TestCase):
    def test_narration_validation_and_pronunciation_normalization(self):
        narration = {
            "language": "en",
            "voice_profile": {"voice": "en-US-AndrewNeural", "rate": "+8%"},
            "voice_instructions": {"tone": "Warm teacher"},
            "pronunciation_glossary": {"CBSE": "C B S E", "MCQ": "M C Q"},
            "segments": {
                "intro": {"text": "Welcome to CBSE MCQ\u2014let's solve!", "rate_override": "+10%"}
            },
        }
        validate_narration(narration)
        seg = resolve_narration_segment(narration, "intro")
        self.assertEqual(seg["text"], "Welcome to C B S E M C Q, let's solve!")
        self.assertEqual(seg["rate"], "+10%")
        self.assertEqual(normalize_spoken_text("A\u2013B\u2026C"), "A, B, C")

        bad = {**narration, "voice_instructions": {}}
        with self.assertRaises(ValueError):
            validate_narration(bad)

        multilingual_en = {
            **narration,
            "voice_profile": {"voice": "en-US-AndrewMultilingualNeural", "rate": "+8%"},
        }
        with self.assertRaises(ValueError):
            validate_narration(multilingual_en)

        mismatch_locale = {
            **narration,
            "segments": {"intro": {"text": "Hello", "voice_override": "fr-FR-HenriNeural"}},
        }
        with self.assertRaises(ValueError):
            validate_narration(mismatch_locale)

    def test_plan_clips_creates_separate_clip_per_section_question_and_concept(self):
        scenes = {
            "intro": {"title": "Ch 01"},
            "items": [
                {"kind": "section", "id": "sec_mcq", "title": "Section A: MCQs"},
                {"kind": "mcq", "id": "q01", "marks": 1, "sources": [{"year": 2024}], "prompt": {"question_line": "Q1"}},
                {"kind": "concept", "id": "topic_1_2", "title": "Equivalence Relations"},
            ],
            "outro": {"title": "Recap"},
        }
        clips = plan_clips(scenes)
        self.assertEqual([c["clip_id"] for c in clips], ["intro", "sec_mcq", "q01", "topic_1_2", "outro"])
        self.assertEqual([c["filename"] for c in clips], [
            "00_intro.mp4", "01_sec_mcq.mp4", "02_q01.mp4", "03_topic_1_2.mp4", "04_outro.mp4",
        ])

    def test_clip_signature_changes_when_language_or_narration_changes(self):
        clip = {"clip_id": "q01", "payload": {"id": "q01"}}
        en = {
            "language": "en",
            "voice_profile": {"voice": "en-US-AndrewNeural", "rate": "+8%"},
            "segments": {"q01.prompt": {"text": "Hello"}},
        }
        hi = {
            "language": "hi",
            "voice_profile": {"voice": "hi-IN-MadhurNeural", "rate": "+8%"},
            "segments": {"q01.prompt": {"text": "Namaste"}},
        }
        self.assertNotEqual(
            compute_clip_signature(clip, en, 1920, 1080, 30),
            compute_clip_signature(clip, hi, 1920, 1080, 30),
        )

    def test_verify_source_chapter_supports_items_and_collapsed_repeats(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ch_path = root / "ch01.json"
            save_json(ch_path, {
                "questions": [
                    {
                        "id": "q-a",
                        "answer": {"correct_option": "D"},
                        "source_occurrences": [{"id": "occ-1"}],
                    },
                    {
                        "id": "q-b",
                        "answer": {"correct_option": None},
                        "source_occurrences": [{"id": "occ-2"}],
                    },
                ]
            })
            scenes_path = root / "scenes.json"
            scenes = {
                "source_chapter_file": "ch01.json",
                "items": [
                    {"kind": "section", "id": "sec1", "title": "Section A"},
                    {
                        "kind": "mcq",
                        "id": "q-a",
                        "correct_option": "D",
                        "sources": [{"source_id": "occ-1"}, {"source_id": "occ-2"}],
                    },
                    {
                        "kind": "mcq",
                        "id": "q-b",
                        "correct_option": "B",
                        "sources": [{"source_id": "occ-2"}],
                    },
                    {
                        "kind": "subjective",
                        "id": "q-b__a",
                        "source_question_id": "q-b",
                        "sources": [{"source_id": "occ-2"}],
                    },
                    {
                        "kind": "subjective",
                        "id": "q-b__b",
                        "source_question_id": "q-b",
                        "sources": [{"source_id": "occ-2"}],
                    },
                ],
            }
            verify_source_chapter(scenes, scenes_path)

            bad = {
                "source_chapter_file": "ch01.json",
                "items": [
                    {"kind": "mcq", "id": "q-a", "correct_option": "A", "sources": [{"source_id": "occ-1"}]},
                ],
            }
            with self.assertRaises(ValueError):
                verify_source_chapter(bad, scenes_path)

    def test_validate_project_checks_keys_hygiene_and_720p_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ch_path = root / "ch02.json"
            save_json(ch_path, {
                "questions": [
                    {"id": "q1", "answer": {"correct_option": "A"}, "source_occurrences": [{"id": "occ1"}]}
                ]
            })
            scenes_path = root / "scenes.json"
            narration_path = root / "narration.en.json"
            save_json(scenes_path, {
                "source_chapter_file": "ch02.json",
                "intro": {"clip_id": "intro", "narration_key": "intro", "title": "Intro"},
                "items": [
                    {
                        "id": "q1", "kind": "mcq", "marks": 1, "is_mcq": True, "correct_option": "A",
                        "sources": [{"source_id": "occ1", "year": 2024, "paper_code": "65/1/1", "question_number": 1, "marks": 1}],
                        "prompt": {"narration_key": "q1.prompt", "math_line": "sin^-1(1)", "question_line": "Value?"},
                        "options": [{"label": "A", "text": "pi/2"}],
                        "reveal": {"narration_key": "q1.reveal", "headline": "Option A"},
                        "solution_beats": [{"narration_key": "q1.beat.0", "tag": "STEP 1", "tokens": []}],
                    }
                ],
                "outro": {"clip_id": "outro", "narration_key": "outro", "title": "Done"},
            })
            base_narration = {
                "language": "en",
                "voice_profile": {"voice": "en-US-AndrewNeural", "rate": "+8%"},
                "voice_instructions": {"tone": "Crisp teacher"},
                "segments": {
                    "intro": {"text": "Welcome."},
                    "q1.prompt": {"text": "Question one."},
                    "q1.reveal": {"text": "Option A."},
                    "q1.beat.0": {"text": "Step one."},
                    "outro": {"text": "Done."},
                },
            }
            save_json(narration_path, base_narration)
            report = validate_project(scenes_path, narration_path)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["resolution"], "1280x720")
            self.assertEqual(report["clip_count"], 3)
            self.assertEqual(report["source_occurrences"], 1)

            # Reject Unicode em-dash in narration text
            bad_narr = {**base_narration, "segments": {**base_narration["segments"], "q1.beat.0": {"text": "Step\u2014one."}}}
            save_json(narration_path, bad_narr)
            with self.assertRaises(ValueError):
                validate_project(scenes_path, narration_path)

            # Reject missing narration key
            missing_narr = {**base_narration, "segments": {k: v for k, v in base_narration["segments"].items() if k != "q1.reveal"}}
            save_json(narration_path, missing_narr)
            with self.assertRaises(KeyError):
                validate_project(scenes_path, narration_path)

            # Image asset validation fails closed on missing src and passes when present
            save_json(narration_path, base_narration)
            scenes_with_missing_img = load_json = __import__("json").loads(scenes_path.read_text(encoding="utf-8"))
            scenes_with_missing_img["items"][0]["diagram"] = {"kind": "image_diagram", "src": "missing_circuit.png"}
            save_json(scenes_path, scenes_with_missing_img)
            with self.assertRaises(FileNotFoundError):
                validate_project(scenes_path, narration_path)

            (root / "valid_circuit.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            scenes_with_missing_img["items"][0]["diagram"] = {"kind": "image_diagram", "src": "valid_circuit.png", "theme": "invert"}
            save_json(scenes_path, scenes_with_missing_img)
            self.assertEqual(validate_project(scenes_path, narration_path)["status"], "ok")

            # Split (a) and (b) clips sharing source_question_id validate with deduplicated source_occurrences
            save_json(scenes_path, {
                "source_chapter_file": "ch02.json",
                "intro": {"clip_id": "intro", "narration_key": "intro", "title": "Intro"},
                "items": [
                    {
                        "id": "q1__a", "source_question_id": "q1", "kind": "subjective", "marks": 3, "is_mcq": False,
                        "sources": [{"source_id": "occ1", "year": 2024, "paper_code": "65/1/1", "question_number": 1, "marks": 3}],
                        "prompt": {"narration_key": "q1__a.prompt", "math_line": "Part (a) full text."},
                        "solution_beats": [{"narration_key": "q1__a.beat.0", "tag": "STEP 1", "tokens": []}],
                    },
                    {
                        "id": "q1__b", "source_question_id": "q1", "kind": "subjective", "marks": 3, "is_mcq": False,
                        "sources": [{"source_id": "occ1", "year": 2024, "paper_code": "65/1/1", "question_number": 1, "marks": 3}],
                        "prompt": {"narration_key": "q1__b.prompt", "math_line": "Part (b) full text."},
                        "solution_beats": [{"narration_key": "q1__b.beat.0", "tag": "STEP 1", "tokens": []}],
                    },
                ],
                "outro": {"clip_id": "outro", "narration_key": "outro", "title": "Done"},
            })
            save_json(narration_path, {
                **base_narration,
                "segments": {
                    "intro": {"text": "Welcome."},
                    "q1__a.prompt": {"text": "Part a."},
                    "q1__a.beat.0": {"text": "Step one a."},
                    "q1__b.prompt": {"text": "Part b."},
                    "q1__b.beat.0": {"text": "Step one b."},
                    "outro": {"text": "Done."},
                },
            })
            split_rep = validate_project(scenes_path, narration_path)
            self.assertEqual(split_rep["question_count"], 2)
            self.assertEqual(split_rep["source_occurrences"], 1)

    def test_prep_batch_filters_marks_and_generates_compact_sheets(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir = root / "db"
            ch_dir = db_dir / "cleaned" / "chapters"
            img_dir = db_dir / "assets" / "aa"
            ch_dir.mkdir(parents=True)
            img_dir.mkdir(parents=True)
            crop = img_dir / "sample.webp"
            Image.new("RGB", (400, 120), (240, 240, 250)).save(crop)

            save_json(ch_dir / "ch02.json", {
                "chapter_number": 2,
                "chapter_title": "Inverse Trigonometric Functions",
                "questions": [
                    {
                        "id": "q-1m", "marks": 1, "is_mcq": True, "mcq_subtype": "single_correct",
                        "review": {"status": "needs_review", "flags": ["ocr_formula_transcription_requires_visual_review"]},
                        "question": {"text": "Find sin^-1(1/2)", "options": []},
                        "answer": {"correct_option": "A", "text": "(A) pi/6"},
                        "source_occurrences": [{
                            "id": "occ-1m", "year": 2024, "paper_code": "65/1/1", "series_group": 1, "set": 1,
                            "question_number": 1, "marks": 1,
                            "question": {"segments": [{"image": {"path": "../assets/aa/sample.webp"}}]},
                            "answer": {"segments": [{"image": {"path": "../assets/aa/sample.webp"}}]},
                        }],
                    },
                    {
                        "id": "q-5m", "marks": 5, "is_mcq": False,
                        "review": {"status": "needs_review", "flags": []},
                        "question": {"text": "Prove...", "options": []},
                        "answer": {"correct_option": None, "text": "Proof"},
                        "source_occurrences": [{
                            "id": "occ-5m", "year": 2024, "paper_code": "65/1/1", "series_group": 1, "set": 1,
                            "question_number": 32, "marks": 5,
                            "question": {"segments": []}, "answer": {"segments": []},
                        }],
                    },
                ],
            })
            out_dir = root / "batch_out"
            inv = prepare_batch("ch02", {1}, out_dir, db_dir=db_dir, per_sheet=9, sheet_width=1280)
            self.assertEqual(inv["group_count"], 1)
            self.assertEqual(inv["total_source_occurrences"], 1)
            self.assertEqual(inv["contact_sheets"], ["sheet_01.jpg"])
            self.assertTrue((out_dir / "_prep" / "batch_inventory.json").exists())
            self.assertTrue((out_dir / "_prep" / "sheet_01.jpg").exists())

    def test_merge_videos_stream_copy_chapter_markers_and_manifest_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips_dir = root / "clips" / "en"
            clips_dir.mkdir(parents=True)
            c1, c2, c3 = clips_dir / "00_intro.mp4", clips_dir / "01_q1.mp4", clips_dir / "02_q2.mp4"
            make_tiny_mp4(c1, "navy", 0.5)
            make_tiny_mp4(c2, "teal", 0.6)
            make_tiny_mp4(c3, "maroon", 0.7)

            manifest = {
                "subject": "Physics", "mode": "pyq", "language": "en",
                "chapter_id": "ch01", "chapter_title": "Electric Charges",
                "default_merged_filename": "ch01_merged.mp4",
                "clips": [
                    {"clip_id": "intro", "kind": "intro", "title": "Intro", "file": "clips/en/00_intro.mp4", "years": [], "marks": None},
                    {"clip_id": "q1", "kind": "mcq", "title": "Q1 (2024)", "file": "clips/en/01_q1.mp4", "years": [2024], "marks": 1},
                    {"clip_id": "q2", "kind": "subjective", "title": "Q2 (2025)", "file": "clips/en/02_q2.mp4", "years": [2025], "marks": 3},
                ],
            }
            mpath = root / "manifest.en.json"
            save_json(mpath, manifest)

            filtered = filter_manifest_clips(manifest["clips"], years=[2024])
            self.assertEqual([c["clip_id"] for c in filtered], ["intro", "q1"])

            meta = merge_from_manifest(mpath, years=[2024], output_mp4=root / "only_2024.mp4", include_bookends=False)
            self.assertEqual(meta["clip_count"], 2)
            self.assertEqual(meta["merge_mode"], "lossless_stream_copy")
            self.assertEqual(meta["resolution"], "320x180")
            self.assertTrue((root / "only_2024.mp4").exists())
            self.assertTrue((root / "only_2024.meta.json").exists())
            self.assertGreaterEqual(probe_clip(root / "only_2024.mp4")["duration"], 0.9)

            # Bookends ignore welcome.mp4 and only append ThankYou.mp4
            ty_clip = root / "ThankYou.mp4"
            w_clip = root / "welcome.mp4"
            make_tiny_mp4(ty_clip, "black", 0.4)
            make_tiny_mp4(w_clip, "blue", 0.4)
            meta_bk = merge_from_manifest(
                mpath, years=[2024], output_mp4=root / "with_bookends.mp4",
                include_bookends=True, welcome_path=w_clip, thankyou_path=ty_clip,
            )
            self.assertEqual(meta_bk["bookends"], {"welcome": False, "thankyou": True})
            self.assertEqual([ch["clip_id"] for ch in meta_bk["chapters"]], ["intro", "q1", "common_thankyou"])

            # Direct inputs merge
            direct = merge_clips(
                [{"clip_id": "a", "title": "Part A", "path": str(c2)},
                 {"clip_id": "b", "title": "Part B", "path": str(c3)}],
                root / "direct.mp4",
            )
            self.assertEqual(direct["clip_count"], 2)
            self.assertEqual([ch["title"] for ch in direct["chapters"]], ["Part A", "Part B"])

    def test_renderer_prompt_deduplication_and_math_ast(self):
        import asyncio
        import json
        from aiohttp import web
        from video_engine import RENDERER_HTML, SUBJECT_THEMES, find_browser, find_free_port

        browser = find_browser()
        timeline = {
            "width": 1280, "height": 720, "logical_width": 1920, "logical_height": 1080,
            "fps": 30, "total_duration": 1.0, "total_frames": 1,
            "theme": SUBJECT_THEMES["Mathematics"],
            "scenes": [],
        }
        html = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(timeline, ensure_ascii=False))
        test_js = """
async function runExport() {
  const out = {
    red_e9: resolvePromptDisplay({
      math_line: "∫ (e⁹ˡᵒᵍ ˣ − e⁸ˡᵒᵍ ˣ) / (e⁶ˡᵒᵍ ˣ − e⁵ˡᵒᵍ ˣ) dx = ?",
      question_line: "∫ (e⁹ˡᵒᵍ ˣ − e⁸ˡᵒᵍ ˣ) / (e⁶ˡᵒᵍ ˣ − e⁵ˡᵒᵍ ˣ) dx is equal to:",
    }),
    red_tan: resolvePromptDisplay({
      math_line: "tan((x + y)/(x − y)) = k   ⇒   dy/dx = ?",
      question_line: "If tan((x + y)/(x − y)) = k, then dy/dx is equal to:",
    }),
    red_odd: resolvePromptDisplay({
      math_line: "f(x) odd   ⇒   ∫_(−π/2)^(π/2) f(x) cos³ x dx = ?",
      question_line: "If f(x) is an odd function, then ∫_(−π/2)^(π/2) f(x) cos³ x dx equals:",
    }),
    nonred_rel: resolvePromptDisplay({
      math_line: "R = {(a, b) ∈ ℕ × ℕ : a = b − 2,  b > 6}",
      question_line: "Which ordered pair belongs to R?",
    }),
    ast_cos2x: parseRichAST("∫ (2 cos 2x − 1) / (1 + 2 sin x) dx is equal to:"),
    ast_def_sqrt: parseRichAST("∫₀² √(4 − x²) dx equals:"),
    ast_ex_paren: parseRichAST("∫ e⁻ˣ ((x + 1) / x²) dx is equal to:"),
    ast_unit: parseRichAST("rate of 1.5 cm/s and 314 m³/h, a/an"),
    ast_paren_deriv_pow: parseRichAST("1 + (d³y/dx³)³ = λ(d²y/dx²)¹ + (dy/dx)³"),
    ast_sup_frac: parseRichAST("∫₀^(π/2) x^(1/2) dx + 2e^(dy/dx) + y⁻¹/² + e^(∫ (P/R) dy)"),
  };
  await fetch("/done", { method: "POST", body: JSON.stringify(out) });
}
"""
        i0 = html.index("async function runExport()")
        i1 = html.index("window.addEventListener(", i0)
        html = html[:i0] + test_js + html[i1:]

        async def run_browser_check():
            done = asyncio.Event()
            box = [None]

            async def h_idx(_r):
                return web.Response(text=html, content_type="text/html")

            async def h_done(req):
                box[0] = json.loads(await req.text())
                done.set()
                return web.Response(text="ok")

            async def h_err(req):
                box[0] = {"error": await req.text()}
                done.set()
                return web.Response(text="ok")

            app = web.Application()
            app.router.add_get("/", h_idx)
            app.router.add_post("/done", h_done)
            app.router.add_post("/error", h_err)
            port = find_free_port()
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
                proc = subprocess.Popen([
                    str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={prof}", "--window-size=640,360", f"http://127.0.0.1:{port}/",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(done.wait(), timeout=30)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            await runner.cleanup()
            return box[0]

        res = asyncio.run(run_browser_check())
        self.assertNotIn("error", res)
        self.assertTrue(res["red_e9"]["single"])
        self.assertIn("is equal to:", res["red_e9"]["primary"])
        self.assertTrue(res["red_tan"]["single"])
        self.assertTrue(res["red_odd"]["single"])
        self.assertFalse(res["nonred_rel"]["single"])

        self.assertEqual([n["kind"] for n in res["ast_cos2x"][:3]], ["int", "space", "frac"])
        def_sqrt_kinds = [n["kind"] for n in res["ast_def_sqrt"]]
        self.assertIn("int", def_sqrt_kinds)
        self.assertIn("sqrt", def_sqrt_kinds)
        int_node = next(n for n in res["ast_def_sqrt"] if n["kind"] == "int")
        self.assertEqual(int_node["lower"][0]["text"], "0")
        self.assertEqual(int_node["upper"][0]["text"], "2")

        ex_kinds = [n["kind"] for n in res["ast_ex_paren"]]
        self.assertIn("script", ex_kinds)
        self.assertIn("group", ex_kinds)
        grp_node = next(n for n in res["ast_ex_paren"] if n["kind"] == "group")
        self.assertEqual(grp_node["children"][0]["kind"], "frac")

        unit_kinds = [n["kind"] for n in res["ast_unit"]]
        self.assertNotIn("frac", unit_kinds)

        def collect_kinds(node):
            if isinstance(node, list):
                out = []
                for x in node:
                    out.extend(collect_kinds(x))
                return out
            if not isinstance(node, dict):
                return []
            out = [node.get("kind")]
            for k in ("children", "base", "sup", "sub", "num", "den", "lower", "upper"):
                if node.get(k) is not None:
                    out.extend(collect_kinds(node[k]))
            return out

        for key in ("ast_paren_deriv_pow", "ast_sup_frac"):
            self.assertNotIn("slash", collect_kinds(res[key]), f"Raw slash node leaked in {key}")

        deriv_scripts = [n for n in res["ast_paren_deriv_pow"] if n["kind"] == "script"]
        self.assertEqual(len(deriv_scripts), 3)
        for sc in deriv_scripts:
            self.assertEqual(sc["base"]["kind"], "group")
            self.assertEqual(sc["base"]["children"][0]["kind"], "frac")

        sup_nodes = [n for n in res["ast_sup_frac"] if n["kind"] in ("int", "script")]
        int_lim = next(n for n in sup_nodes if n["kind"] == "int")
        self.assertIn("/", [t.get("text") for t in int_lim["upper"]])
        for sc in [n for n in sup_nodes if n["kind"] == "script"]:
            sup_ops = [n.get("text") for n in sc["sup"] if n["kind"] == "op"]
            nested_ops = [n.get("text") for x in sc["sup"] if x["kind"] == "group" for n in x["children"] if n["kind"] == "op"]
            self.assertIn("/", sup_ops + nested_ops)

    def test_part2_batch_paths_and_matrix_highlight_and_subjective_paging(self):
        import asyncio
        import json
        from aiohttp import web
        from batch_paths import normalize_part, resolve_batch_dir
        from video_engine import RENDERER_HTML, SUBJECT_THEMES, find_browser, find_free_port

        pkey, folder, marks = normalize_part("part2")
        self.assertEqual(pkey, "part2")
        self.assertEqual(folder, "part2_subjective")
        self.assertEqual(marks, [2, 3, 4, 5])
        _, _, _, bdir = resolve_batch_dir("ch04", "part2")
        self.assertEqual(bdir.name, "part2_subjective")

        browser = find_browser()
        timeline = {
            "width": 1280, "height": 720, "logical_width": 1920, "logical_height": 1080,
            "fps": 30, "total_duration": 1.0, "total_frames": 1,
            "theme": SUBJECT_THEMES["Mathematics"],
            "scenes": [],
        }
        html = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(timeline, ensure_ascii=False))
        test_js = """
async function runExport() {
  function checkHl(expr, tok) {
    const ast = parseRichAST(expr);
    const matched = resolveMatrixHighlight(expr, tok, ast, 1.0);
    const mat = ast.find(n => n.kind === "matrix");
    return { matched, hl: mat ? mat._highlight || null : null };
  }
  const hl_zero = checkHl("Δ = |6  0  -1 ; 2  1  4 ; 1  1  3|", "0");
  const hl_row2 = checkHl("Δ = |2  7  1 ; 1  1  1 ; 10  8  1|", "1  1  1");
  const hl_pair = checkHl("Δ = |8  2  7 ; 12  3  5 ; 16  4  3|", "8  2");
  const hl_full = checkHl("|a c e ; b d f ; 1 1 1|² = 4Δ²", "|a c e ; b d f ; 1 1 1|²");

  const subScene = {
    kind: "subjective",
    id: "q-sub-test",
    start: 0.0,
    end: 20.0,
    prompt_start: 0.0,
    prompt_end: 5.0,
    proof_start: 5.0,
    proof_end: 20.0,
    data: {
      number_label: "Q 01 / 20",
      marks: 4,
      summary_badge: "✓ ANS: 24 cm² • CBSE MS",
      prompt: {
        math_line: "A = [2  -1 ; 3  4]",
        question_line: "A rectangular garden case study problem with multiple sub-parts (i) Find the determinant, (ii) Verify adj(A), (iii) Compute A⁻¹ and interpret the area scaling factor in detail.",
        hint_line: "(i) 1M  •  (ii) 1M  •  (iii) 2M"
      },
      diagram: {
        kind: "key_points_panel",
        title: "Marking Scheme & Checks",
        cards: [{ heading: "CHECK", formula: "A·adj(A) = |A|I", note: "Quick verify", accent: "gold" }]
      }
    },
    beats: [0, 1, 2, 3, 4, 5].map(i => ({
      start: 5.0 + i * 2.0,
      end: 7.0 + i * 2.0,
      tag: `STEP ${i + 1}`,
      ms_badge: i === 5 ? "TRICK" : "CBSE MS • 1M",
      accent: i === 5 ? "gold" : "teal",
      is_trick: i === 5,
      tokens: [{ kind: "math", text: `x_${i} = ${i + 1}` }],
      sub: "Official marking scheme checkpoint with bridging step."
    }))
  };
  drawSubjectiveOrConceptScene(subScene, 2.0);
  drawSubjectiveOrConceptScene(subScene, 16.0);

  const longPlainPara = "A parallel plate capacitor with air between the plates has a capacitance of 8 pF. What will be the capacitance if the distance between the plates is reduced by half, and the space between them is filled with a substance of dielectric constant 6?\\nExplain clearly how the electric field inside the dielectric changes when the battery remains connected versus when it is disconnected.";
  const longPlainLay = layoutRichMathBlock(longPlainPara, 1540, 44, 18, 520, "600", '"Segoe UI", sans-serif');
  const longMathPara = "A classroom teacher writes five relations on A = {1, 2, 3}:\\nR₁ = {(2,3), (3,2)}, R₂ = {(1,2), (1,3), (3,2)}, R₃ = {(1,2), (2,1), (1,1)}\\n(i) Identify the relation which is reflexive, transitive but not symmetric.\\n(ii) Identify the relation which is reflexive and symmetric but not transitive.";
  const longMathLay = layoutRichMathBlock(longMathPara, 1540, 44, 18, 520, "700", '"Cambria Math", Cambria, serif');
  const longSubScene = {
    ...subScene,
    data: {
      ...subScene.data,
      prompt: {
        math_line: longMathPara,
        question_line: longPlainPara,
        hint_line: "4M Split: (i) 1M • (ii) 1M • (iii) 2M"
      }
    }
  };
  drawSubjectiveOrConceptScene(longSubScene, 2.0);

  await fetch("/done", { method: "POST", body: JSON.stringify({ hl_zero, hl_row2, hl_pair, hl_full, longPlainLay: { mode: longPlainLay.mode, lines: longPlainLay.lines.length, width: longPlainLay.width, height: longPlainLay.height }, longMathLay: { mode: longMathLay.mode, lines: longMathLay.lines.length, width: longMathLay.width, height: longMathLay.height }, ok: true }) });
}
"""
        i0 = html.index("async function runExport()")
        i1 = html.index("window.addEventListener(", i0)
        html = html[:i0] + test_js + html[i1:]

        async def run_browser_check():
            done = asyncio.Event()
            box = [None]

            async def h_idx(_r):
                return web.Response(text=html, content_type="text/html")

            async def h_done(req):
                box[0] = json.loads(await req.text())
                done.set()
                return web.Response(text="ok")

            async def h_err(req):
                box[0] = {"error": await req.text()}
                done.set()
                return web.Response(text="ok")

            app = web.Application()
            app.router.add_get("/", h_idx)
            app.router.add_post("/done", h_done)
            app.router.add_post("/error", h_err)
            port = find_free_port()
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
                proc = subprocess.Popen([
                    str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={prof}", "--window-size=640,360", f"http://127.0.0.1:{port}/",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(done.wait(), timeout=30)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            await runner.cleanup()
            return box[0]

        res = asyncio.run(run_browser_check())
        self.assertNotIn("error", res)
        self.assertTrue(res["ok"])
        self.assertEqual(res["hl_zero"]["hl"], {"r0": 0, "r1": 0, "c0": 1, "c1": 1, "alpha": 1})
        self.assertEqual(res["hl_row2"]["hl"], {"r0": 1, "r1": 1, "c0": 0, "c1": 2, "alpha": 1})
        self.assertEqual(res["hl_pair"]["hl"], {"r0": 0, "r1": 0, "c0": 0, "c1": 1, "alpha": 1})
        self.assertFalse(res["hl_full"]["matched"])
        self.assertEqual(res["longPlainLay"]["mode"], "plain_multi")
        self.assertGreaterEqual(res["longPlainLay"]["lines"], 3)
        self.assertLessEqual(res["longPlainLay"]["width"], 1540)
        self.assertLessEqual(res["longPlainLay"]["height"], 520)
        self.assertEqual(res["longMathLay"]["mode"], "rich")
        self.assertGreaterEqual(res["longMathLay"]["lines"], 4)
        self.assertLessEqual(res["longMathLay"]["width"], 1540)
        self.assertLessEqual(res["longMathLay"]["height"], 520)

    def test_textbook_lecture_features_and_prep_and_browser_render(self):
        import asyncio
        import json
        from aiohttp import web
        from batch_paths import resolve_textbook_dir
        from prep_textbook import extract_unit_answers, is_royalty_free_license
        from video_engine import RENDERER_HTML, SUBJECT_THEMES, find_browser, find_free_port

        self.assertTrue(is_royalty_free_license("Public domain"))
        self.assertTrue(is_royalty_free_license("CC0"))
        self.assertFalse(is_royalty_free_license("CC BY-SA 4.0"))
        self.assertFalse(is_royalty_free_license("CC BY-NC 4.0"))

        subj, cid, tb_dir = resolve_textbook_dir("1", subject="chem")
        self.assertEqual(subj, "Chemistry")
        self.assertEqual(cid, "ch01")
        self.assertEqual(tb_dir.name, "ch01_Solutions")

        ans_pdf = Path(__file__).resolve().parents[2] / "docs" / "Chemistry" / "Part-1" / "lech1an.pdf"
        if ans_pdf.exists():
            ans = extract_unit_answers(ans_pdf, 1)
            self.assertIn("1.4", ans["answers"])
            self.assertIn("1.41", ans["answers"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            (root / "assets" / "fig1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "assets" / "fig2.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            scenes_path = root / "scenes.json"
            narration_path = root / "narration.en.json"
            save_json(scenes_path, {
                "subject": "Chemistry",
                "mode": "textbook",
                "chapter_id": "ch01",
                "chapter_number": 1,
                "chapter_title": "Solutions",
                "intro": {"clip_id": "intro", "narration_key": "intro", "title": "Solutions"},
                "items": [
                    {
                        "id": "topic_henry",
                        "kind": "concept",
                        "number_label": "TOPIC 1.3",
                        "topic_tag": "HENRY'S LAW",
                        "hook_mode": True,
                        "prompt": {
                            "narration_key": "topic_henry.prompt",
                            "math_line": "Why do scuba divers fear 'the bends'?",
                            "question_line": "Pressure pushes more gas into liquid!",
                            "hint_line": "Real-life hook + 3M CBSE favorite",
                        },
                        "explanation_beats": [
                            {
                                "narration_key": "topic_henry.beat.0",
                                "tag": "VISUALIZE",
                                "tokens": [{"kind": "math", "text": "p = K_H x"}],
                                "sub": "Pressure doubles -> solubility doubles",
                                "diagram": {"kind": "image_diagram", "src": "assets/fig1.png", "theme": "light", "ken_burns": True},
                            },
                            {
                                "narration_key": "topic_henry.beat.1",
                                "tag": "EXAM TIP",
                                "accent": "gold",
                                "is_trick": True,
                                "tokens": [{"kind": "text", "text": "Higher K_H = Lower Solubility"}],
                                "sub": "Cold water holds more O2!",
                                "diagram": {"kind": "image_diagram", "src": "assets/fig2.png", "theme": "dark"},
                            },
                        ],
                    },
                    {
                        "id": "digest_intext",
                        "kind": "concept",
                        "layout": "full_slide",
                        "skip_prompt_card": True,
                        "number_label": "INTEXT 1.1-1.12",
                        "topic_tag": "SINGLE-PAGE DIGEST",
                        "summary_badge": "ALL 12 SOLVED",
                        "prompt": {"math_line": "Quick Intext Recap"},
                        "diagram": {
                            "kind": "exercise_digest",
                            "title": "Intext 1.1 - 1.12",
                            "rows": [
                                {"q": "1.1", "topic": "Mass % of benzene", "formula": "w / W_total x 100", "answer": "15.28%, 84.72%", "beat": 0, "hot": True},
                                {"q": "1.5", "topic": "KI density -> m, M, x", "formula": "m = moles/kg solvent", "answer": "1.5 m, 1.45 M", "beat": 0},
                            ],
                        },
                        "explanation_beats": [
                            {"narration_key": "digest_intext.beat.0", "tag": "CONCENTRATION", "tokens": [{"kind": "text", "text": "1.1 to 1.5"}], "sub": "Watch density unit conversion!"},
                        ],
                    },
                ],
                "outro": {"clip_id": "outro", "narration_key": "outro", "title": "Summary"},
            })
            save_json(narration_path, {
                "language": "en",
                "voice_profile": {"voice": "en-US-AndrewNeural", "rate": "+8%"},
                "voice_instructions": {"tone": "Energetic teacher"},
                "segments": {
                    "intro": {"text": "Welcome back to my channel, The Last Bench."},
                    "topic_henry.prompt": {"text": "Why do divers get the bends?"},
                    "topic_henry.beat.0": {"text": "Pressure increases solubility."},
                    "topic_henry.beat.1": {"text": "Higher K H means lower solubility."},
                    "digest_intext.beat.0": {"text": "First five intext questions."},
                    "outro": {"text": "Great job."},
                },
            })
            rep = validate_project(scenes_path, narration_path)
            self.assertEqual(rep["status"], "ok")
            self.assertEqual(rep["clip_count"], 4)

        # Verify browser canvas renders new table_panel, exercise_digest, full_slide, hook_mode & beat.diagram without JS errors
        browser = find_browser()
        timeline = {
            "width": 1280, "height": 720, "logical_width": 1920, "logical_height": 1080,
            "fps": 30, "total_duration": 10.0, "total_frames": 1,
            "theme": SUBJECT_THEMES["Chemistry"],
            "scenes": [],
        }
        html = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(timeline, ensure_ascii=False))
        test_js = """
async function runExport() {
  const sHook = {
    kind: "concept", id: "c1", start: 0, end: 8, prompt_start: 0, prompt_end: 3, proof_start: 3, proof_end: 8,
    data: {
      number_label: "TOPIC 1.3", topic_tag: "HENRY'S LAW", hook_mode: true,
      prompt: { math_line: "Why does cold soda stay fizzy?", question_line: "Gas solubility drops when warm!", hint_line: "Exam favorite 2M question" },
      diagram: { kind: "table_panel", title: "Table 1.1", columns: [{label:"Type",width:0.3},{label:"Example",width:0.7}], rows: [{cells:["Gas in Liquid","O2 in Water"], beat: 0}] }
    },
    beats: [
      { start: 3, end: 5.5, tag: "CORE", tokens: [{kind:"math", text:"p = K_H x"}], sub: "Linear relation" },
      { start: 5.5, end: 8, tag: "TRAP", is_trick: true, accent: "gold", tokens: [{kind:"text", text:"K_H up -> Solubility down"}], sub: "Cold water holds more O2",
        diagram: { kind: "key_points_panel", title: "Trap", cards: [{heading:"TIP", formula:"p = K_H x", note:"Watch pressure units!", accent:"gold"}] } }
    ]
  };
  drawSubjectiveOrConceptScene(sHook, 1.5);
  drawSubjectiveOrConceptScene(sHook, 4.0);
  drawSubjectiveOrConceptScene(sHook, 6.5);

  const sDigest = {
    kind: "concept", id: "d1", start: 0, end: 6, skip_prompt_card: true, prompt_start: 0, prompt_end: 0, proof_start: 0, proof_end: 6,
    data: {
      layout: "full_slide", number_label: "EXERCISE", topic_tag: "SINGLE-PAGE DIGEST", summary_badge: "ALL SOLVED",
      prompt: { math_line: "Exercises 1.1 to 1.10" },
      diagram: { kind: "exercise_digest", title: "Quick Recap", rows: [{q:"1.4", topic:"68% HNO3 Molarity", formula:"M = (% x d x 10)/MM", answer:"16.23 M", beat:0, hot:true}], legend: "Verified from NCERT" }
    },
    beats: [{ start: 0, end: 6, tag: "1.4-1.10", tokens: [{kind:"text", text:"Quick formula check"}], sub: "Remember M = (10 x d x w%)/M2" }]
  };
  drawSubjectiveOrConceptScene(sDigest, 2.0);

  const sSingleEx = {
    kind: "concept", id: "ex1", start: 0, end: 8, skip_prompt_card: true, prompt_start: 0, prompt_end: 0, proof_start: 0, proof_end: 8,
    data: {
      layout: "single_page_exercise", number_label: "EXERCISE 1.19", topic_tag: "NCERT EXACT QUESTION", summary_badge: "✓ ANS: 23 g/mol, 3.53 kPa",
      prompt: {
        question_line: "A solution containing 30 g of non-volatile solute exactly in 90 g of water has a vapour pressure of 2.8 kPa at 298 K. Further, 18 g of water is then added to the solution and the new vapour pressure becomes 2.9 kPa at 298 K. Calculate: (i) molar mass of the solute (ii) vapour pressure of water at 298 K."
      },
      diagram: { kind: "key_points_panel", title: "Formula & Answer", cards: [{heading:"GIVEN", formula:"w2 = 30 g, w1 = 90 g -> 108 g", note:"Two RLVP equations", accent:"teal"}] }
    },
    beats: [
      { start: 0, end: 4, tag: "STEP 1 • SETUP", tokens: [{kind:"text", text:"(p0 - 2.8)/p0 = n2/(n2 + 5)"}], sub: "90 g water = 5 mol; +18 g = 6 mol" },
      { start: 4, end: 8, tag: "STEP 2 • SOLVE", accent: "gold", is_trick: true, tokens: [{kind:"text", text:"M2 = 23 g/mol, p0 = 3.53 kPa"}], sub: "Divide equations to eliminate p0 first!" }
    ]
  };
  drawSubjectiveOrConceptScene(sSingleEx, 5.0);
  await fetch("/done", { method: "POST", body: JSON.stringify({ ok: true }) });
}
"""
        i0 = html.index("async function runExport()")
        i1 = html.index("window.addEventListener(", i0)
        html = html[:i0] + test_js + html[i1:]

        async def run_browser_check():
            done = asyncio.Event()
            box = [None]

            async def h_idx(_r):
                return web.Response(text=html, content_type="text/html")

            async def h_done(req):
                box[0] = json.loads(await req.text())
                done.set()
                return web.Response(text="ok")

            async def h_err(req):
                box[0] = {"error": await req.text()}
                done.set()
                return web.Response(text="ok")

            app = web.Application()
            app.router.add_get("/", h_idx)
            app.router.add_post("/done", h_done)
            app.router.add_post("/error", h_err)
            port = find_free_port()
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
                proc = subprocess.Popen([
                    str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={prof}", "--window-size=640,360", f"http://127.0.0.1:{port}/",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(done.wait(), timeout=30)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            await runner.cleanup()
            return box[0]

        res = asyncio.run(run_browser_check())
        self.assertNotIn("error", res)
        self.assertTrue(res["ok"])

    def test_cinematic_mindmap_journey_and_chemistry_cinema_render(self):
        import asyncio
        import json
        from aiohttp import web
        from video_engine import RENDERER_HTML, SUBJECT_THEMES, find_browser, find_free_port

        browser = find_browser()
        timeline = {
            "width": 1280, "height": 720, "logical_width": 1920, "logical_height": 1080,
            "fps": 30, "total_duration": 20.0, "total_frames": 1,
            "theme": SUBJECT_THEMES["Chemistry"],
            "scenes": [],
        }
        html = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(timeline, ensure_ascii=False))
        test_js = """
async function runExport() {
  const mmScene = {
    kind: "concept", id: "mm_test", start: 0, end: 18, skip_prompt_card: true,
    prompt_start: 0, prompt_end: 0, proof_start: 0, proof_end: 18,
    data: {
      layout: "cinematic",
      number_label: "BIG PICTURE",
      topic_tag: "CLASS 12 CHEMISTRY MIND MAP",
      summary_badge: "3 WORLDS • 10 UNITS",
      diagram: {
        kind: "mindmap_journey",
        title: "CLASS 12 CHEMISTRY • ONE CONNECTED STORY",
        nodes: [
          { id: "hub", kind: "hub", x: 0.50, y: 0.11, w: 0.62, h: 0.11, accent: "teal", title: "CLASS 12 CHEMISTRY", subtitle: "Matter, Energy & Molecular Life" },
          { id: "p_phys_bg", kind: "pillar_bg", x: 0.18, y: 0.58, w: 0.29, h: 0.72, accent: "teal" },
          { id: "p_phys", kind: "pillar", x: 0.18, y: 0.27, w: 0.26, h: 0.095, accent: "teal", icon: "bolt", title: "PHYSICAL", subtitle: "How & why reactions happen" },
          { id: "u1", kind: "unit", pillar: "p_phys_bg", x: 0.18, y: 0.42, w: 0.25, h: 0.13, accent: "teal", badge: "UNIT 1", icon: "ring", title: "Solutions", prereq: "Mole concept", real_life: "Soda & Scuba" },
          { id: "p_inorg", kind: "pillar", x: 0.50, y: 0.27, w: 0.26, h: 0.095, accent: "emerald", icon: "atom", title: "INORGANIC", subtitle: "Elements & complexes" },
          { id: "p_org", kind: "pillar", x: 0.82, y: 0.27, w: 0.26, h: 0.095, accent: "gold", icon: "flask", title: "ORGANIC", subtitle: "Carbon & life" }
        ],
        edges: [
          { from: "hub", to: "p_phys", accent: "teal" },
          { from: "p_phys", to: "p_inorg", style: "bridge", accent: "emerald", label: "Redox Bridge" }
        ]
      }
    },
    beats: [
      { start: 0, end: 3, tag: "OVERVIEW", tokens: [{kind:"text", text:"3 Connected Worlds"}], sub: "Zoomed out full view", camera: { focus: "all", zoom: 1.0 } },
      { start: 3, end: 6, tag: "UNIT 1", tokens: [{kind:"math", text:"p = K_H x"}], sub: "Camera zooms to Unit 1", camera: { focus: "u1", zoom: 1.85 }, highlight_nodes: ["u1"] },
      { start: 6, end: 8, tag: "SALT", tokens: [{kind:"text", text:"Salt dissolves"}], sub: "Dissolution", diagram: { kind: "chemistry_cinema", preset: "salt_dissolution", title: "Solutions", equation: "NaCl -> Na+ + Cl-", prereq: "Mole concept", real_life: "Scuba" } },
      { start: 8, end: 10, tag: "CELL", tokens: [{kind:"text", text:"Battery"}], sub: "Galvanic", diagram: { kind: "chemistry_cinema", preset: "galvanic_cell", title: "Electrochemistry" } },
      { start: 10, end: 12, tag: "KINETICS", tokens: [{kind:"text", text:"Collisions"}], sub: "Ea", diagram: { kind: "chemistry_cinema", preset: "molecular_collision", title: "Kinetics" } },
      { start: 12, end: 14, tag: "D-BLOCK", tokens: [{kind:"text", text:"d-orbitals"}], sub: "Colors", diagram: { kind: "chemistry_cinema", preset: "d_orbital_crystal", mode: "coordination", title: "Coordination" } },
      { start: 14, end: 16, tag: "ORGANIC", tokens: [{kind:"text", text:"SN2 & C=O"}], sub: "Functional groups", diagram: { kind: "chemistry_cinema", preset: "haloalkane_substitution", mode: "haloalkane", title: "Haloalkanes" } },
      { start: 16, end: 18, tag: "LIFE", tokens: [{kind:"text", text:"DNA & Enzymes"}], sub: "Biomolecules", diagram: { kind: "chemistry_cinema", preset: "biomolecules_life", title: "Biomolecules" } }
    ]
  };
  for (const tVal of [1.0, 4.2, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0]) {
    drawSubjectiveOrConceptScene(mmScene, tVal);
  }
  drawChemistryCinema({ preset: "three_world_overview", title: "Overview" }, 2.0, 48, 84, 1824, 800, 0);
  drawChemistryCinema({ preset: "d_orbital_crystal", mode: "d_block", title: "d-Block" }, 2.0, 48, 84, 1824, 800, 0);
  drawChemistryCinema({ preset: "haloalkane_substitution", mode: "alcohol_phenol", title: "Alcohols" }, 2.0, 48, 84, 1824, 800, 0);
  drawChemistryCinema({ preset: "carbonyl_reaction", mode: "carbonyl", title: "Carbonyls" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "carbonyl_reaction", mode: "amines", title: "Amines", real_life_images: [{ label: "Dyes" }] }, 6.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "relations_waves", title: "Maths Rel" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "matrix_transform", title: "Maths Mat" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "calculus_motion", title: "Maths Calc" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "vectors_3d", title: "Maths Vec" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "lpp_opt", title: "Maths LPP" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "prob_bayes", title: "Maths Prob" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "electro_fields", title: "Phys E" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "circuits_mag", title: "Phys B" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "emi_waves", title: "Phys EM" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "optics_rays", title: "Phys Opt" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "quantum_nuclei", title: "Phys Q" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  drawChemistryCinema({ preset: "semiconductors", title: "Phys Semi" }, 2.0, 48, 84, 1824, 800, 0, 8.0);
  const logoOutro = {
    kind: "outro", start: 0, end: 8.0,
    data: {
      badge: "THE LAST BENCH", title: "Thanks!",
      logo: { src: "logo.png", size: 400, dot_s: 0.6, zoom_in_s: 1.0, zoom_out_s: 1.1 },
      summary: ["Like & Subscribe"]
    }
  };
  for (const lt of [0.2, 1.0, 4.0, 7.3, 7.9]) {
    drawOutro(logoOutro, lt);
  }

  // Verify single-image carousel shows one at a time, scrolls across images, and vanishes after rlEnd
  const mkColorImg = async (hex) => {
    const im = new Image();
    const url = "data:image/svg+xml;utf8," + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="560" height="350"><rect width="560" height="350" fill="${hex}"/></svg>`);
    await new Promise((res, rej) => { im.onload = res; im.onerror = rej; im.src = url; });
    MEDIA_CACHE.set(url, im);
    return url;
  };
  const u1 = await mkColorImg("#FF3333"), u2 = await mkColorImg("#33FF33"), u3 = await mkColorImg("#3333FF");
  const imgs3 = [
    { _asset_url: u1, label: "First Example" },
    { _asset_url: u2, label: "Second Example Alpha" },
    { _asset_url: u3, label: "Third Example Beta" },
  ];
  const sampleSpot = (tVal, imgs) => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.scale(OUT_W / W, OUT_H / H);
    drawChemistryCinema({
      preset: "electro_fields",
      title: "Carousel Test",
      real_life_delay: 2.0,
      real_life_each_s: 3.0,
      real_life_images: imgs,
    }, tVal, 48, 84, 1824, 800, 0, 15.0);
    ctx.restore();
    // Bottom-right spotlight area in 1280x720 output coordinates (covers both image box and label)
    const imgD = ctx.getImageData(930, 360, 280, 210).data;
    let sum = 0;
    for (let i = 0; i < imgD.length; i += 4) sum += imgD[i] * 3 + imgD[i + 1] * 5 + imgD[i + 2];
    return sum;
  };
  const sBefore = sampleSpot(0.5, imgs3);
  const sBeforeBase = sampleSpot(0.5, []);
  const sImg1 = sampleSpot(3.2, imgs3);
  const sImg1Base = sampleSpot(3.2, []);
  const sScroll = sampleSpot(5.15, imgs3);
  const sImg2 = sampleSpot(6.2, imgs3);
  const sImg3 = sampleSpot(9.2, imgs3);
  const sAfter = sampleSpot(12.5, imgs3);
  const sAfterBase = sampleSpot(12.5, []);
  const carouselOk = (sBefore === sBeforeBase)
    && (sImg1 !== sImg1Base)
    && (sImg1 !== sImg2)
    && (sImg2 !== sImg3)
    && (sScroll !== sImg1)
    && (sScroll !== sImg2)
    && (sAfter === sAfterBase);
  await fetch("/done", { method: "POST", body: JSON.stringify({ ok: carouselOk, sBefore, sBeforeBase, sImg1, sImg1Base, sScroll, sImg2, sImg3, sAfter, sAfterBase }) });
}
"""
        self.assertNotIn("REAL LIFE CONNECTION", RENDERER_HTML)
        i0 = html.index("async function runExport()")
        i1 = html.index("window.addEventListener(", i0)
        html = html[:i0] + test_js + html[i1:]

        async def run_browser_check():
            done = asyncio.Event()
            box = [None]

            async def h_idx(_r):
                return web.Response(text=html, content_type="text/html")

            async def h_done(req):
                box[0] = json.loads(await req.text())
                done.set()
                return web.Response(text="ok")

            async def h_err(req):
                box[0] = {"error": await req.text()}
                done.set()
                return web.Response(text="ok")

            app = web.Application()
            app.router.add_get("/", h_idx)
            app.router.add_post("/done", h_done)
            app.router.add_post("/error", h_err)
            port = find_free_port()
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
                proc = subprocess.Popen([
                    str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={prof}", "--window-size=640,360", f"http://127.0.0.1:{port}/",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(done.wait(), timeout=30)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            await runner.cleanup()
            return box[0]

        res = asyncio.run(run_browser_check())
        self.assertNotIn("error", res)
        self.assertTrue(res["ok"], f"Carousel check failed: {res}")

    def test_multi_subject_paths_prep_batch_and_answers(self):
        from PIL import Image
        from batch_paths import resolve_batch_dir, resolve_textbook_dir
        from prep_textbook import extract_unit_answers

        _, _, _, phys_dir = resolve_batch_dir("ch14", "part2", subject="phys")
        self.assertEqual(phys_dir.parts[-3:], ("Physics", "ch14_Semiconductor_Electronics", "part2_subjective"))

        _, _, _, chem_dir = resolve_batch_dir("3", "part1", subject="chem")
        self.assertEqual(chem_dir.parts[-3:], ("Chemistry", "ch03_Chemical_Kinetics", "part1_mcqs"))

        s_p, cid_p, tb_p = resolve_textbook_dir("9", subject="Physics")
        self.assertEqual((s_p, cid_p, tb_p.name), ("Physics", "ch09", "ch09_Ray_Optics_and_Optical_Instruments"))

        s_m, cid_m, tb_m = resolve_textbook_dir("mindmap", subject="Mathematics")
        self.assertEqual((s_m, cid_m, tb_m.name), ("Maths", "mindmap", "mindmap"))

        # Physics / Chemistry index+paper schema in prep_batch & verify_source_chapter
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "db"
            (db / "indexes" / "chapters").mkdir(parents=True)
            (db / "papers" / "2025").mkdir(parents=True)
            (db / "assets" / "ab").mkdir(parents=True)
            Image.new("RGB", (320, 100), (240, 240, 245)).save(db / "assets" / "ab" / "q1.webp")
            save_json(db / "chapters.json", {"chapters": [{"id": "ch01", "number": 1, "title": "Electric Charges and Fields"}]})
            save_json(db / "indexes" / "chapters" / "ch01.json", {
                "chapter_id": "ch01",
                "questions": [{
                    "id": "phys-2025-55-1-1-q01",
                    "file": "papers/2025/55-1-1.json",
                    "question_number": 1,
                    "year": 2025,
                    "paper_code": "55/1/1",
                    "marks": 1,
                    "is_mcq": True,
                }],
            })
            save_json(db / "papers" / "2025" / "55-1-1.json", {
                "questions": [{
                    "id": "phys-2025-55-1-1-q01",
                    "year": 2025,
                    "paper_code": "55/1/1",
                    "series_group": 1,
                    "set": 1,
                    "question_number": 1,
                    "marks": 1,
                    "is_mcq": True,
                    "mcq_subtype": "single_correct",
                    "review": {"status": "needs_review", "flags": ["ocr"]},
                    "question": {"text": "Force between two charges?", "segments": [{"image": {"path": "assets/ab/q1.webp"}}]},
                    "answer": {"correct_option": "B", "text": "(b) F/4", "segments": [{"image": {"path": "assets/ab/q1.webp"}}]},
                }],
            })
            out_dir = root / "out"
            inv = prepare_batch("ch01", {1}, out_dir, db_dir=db, subject="Physics")
            self.assertEqual(inv["subject"], "Physics")
            self.assertEqual(inv["group_count"], 1)
            self.assertEqual(inv["contact_sheets"], ["sheet_01.jpg"])

            scenes_path = out_dir / "scenes.json"
            verify_source_chapter({
                "source_chapter_file": "../db/indexes/chapters/ch01.json",
                "items": [{
                    "id": "phys-2025-55-1-1-q01",
                    "kind": "mcq",
                    "correct_option": "B",
                    "sources": [{"source_id": "phys-2025-55-1-1-q01"}],
                }],
            }, scenes_path)

            with self.assertRaises(ValueError):
                verify_source_chapter({
                    "source_chapter_file": "../db/indexes/chapters/ch01.json",
                    "items": [{
                        "id": "phys-2025-55-1-1-q01",
                        "kind": "mcq",
                        "correct_option": "A",
                        "sources": [{"source_id": "phys-2025-55-1-1-q01"}],
                    }],
                }, scenes_path)

        repo_root = Path(__file__).resolve().parents[2]
        phys_ans = repo_root / "docs" / "Physics" / "Part-1" / "leph1an.pdf"
        if phys_ans.exists():
            p_res = extract_unit_answers(phys_ans, 1)
            self.assertIn("1.1", p_res["answers"])
        math_ans = repo_root / "docs" / "Maths" / "Part-1" / "lemh1an.pdf"
        if math_ans.exists():
            m_res = extract_unit_answers(math_ans, 1)
            self.assertIn("1.1 Q1", m_res["answers"])

    def test_render_clip_mp4_retries_failed_fetch_without_duplicating_frames(self):
        import asyncio
        import wave
        import video_engine
        from video_engine import RENDERER_HTML, SUBJECT_THEMES, render_clip_mp4

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            wav_path = root / "silence.wav"
            out_mp4 = root / "clip.mp4"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(b"\x00\x00\x00\x00" * (48000 // 5))  # 0.2s -> 6 frames at 30fps

            resolved = {
                "fps": 30,
                "width": 320,
                "height": 180,
                "logical_width": 1920,
                "logical_height": 1080,
                "subject": "Mathematics",
                "mode": "pyq",
                "theme": SUBJECT_THEMES["Mathematics"],
                "total_duration": 0.2,
                "total_frames": 6,
                "audio_master": {},
                "scenes": [],
            }

            # Inject a fetch wrapper that simulates:
            # 1) pre-send TypeError('Failed to fetch') on frame 1 attempt 1
            # 2) post-write dropped response TypeError('Failed to fetch') on frame 2 attempt 1
            fault_script = """
const _origFetch = window.fetch.bind(window);
let _f1Dropped = false, _f2PostDropped = false;
window.fetch = async function(url, opts) {
  if (typeof url === "string" && url.includes("/frame?i=1") && !_f1Dropped) {
    _f1Dropped = true;
    throw new TypeError("Failed to fetch");
  }
  if (typeof url === "string" && url.includes("/frame?i=2") && !_f2PostDropped) {
    _f2PostDropped = true;
    await _origFetch(url, opts);
    throw new TypeError("Failed to fetch");
  }
  return _origFetch(url, opts);
};
async function postWithRetry"""
            patched_html = RENDERER_HTML.replace("async function postWithRetry", fault_script, 1)

            orig_html = video_engine.RENDERER_HTML
            video_engine.RENDERER_HTML = patched_html
            try:
                asyncio.run(render_clip_mp4(resolved, wav_path, out_mp4))
            finally:
                video_engine.RENDERER_HTML = orig_html

            self.assertTrue(out_mp4.exists())
            meta = probe_clip(out_mp4)
            self.assertEqual(meta["resolution"], "320x180")
            # Confirm exact 6 frames without duplication
            ff = imageio_ffmpeg.get_ffmpeg_exe()
            res = subprocess.run(
                [ff, "-hide_banner", "-i", str(out_mp4), "-map", "0:v:0", "-c", "copy", "-f", "null", "-"],
                capture_output=True, text=True, check=True,
            )
            self.assertRegex(res.stderr, r"frame=\s*6\b")

    def test_render_clip_mp4_cancellation_preserves_cancelled_error(self):
        import asyncio
        import wave
        from video_engine import SUBJECT_THEMES, render_clip_mp4

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            wav_path = root / "silence.wav"
            out_mp4 = root / "cancelled.mp4"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(b"\x00\x00\x00\x00" * (48000 * 10))

            resolved = {
                "fps": 30,
                "width": 640,
                "height": 360,
                "logical_width": 1920,
                "logical_height": 1080,
                "subject": "Mathematics",
                "mode": "pyq",
                "theme": SUBJECT_THEMES["Mathematics"],
                "total_duration": 10.0,
                "total_frames": 300,
                "audio_master": {},
                "scenes": [],
            }

            async def run_and_cancel():
                task = asyncio.create_task(render_clip_mp4(resolved, wav_path, out_mp4))
                await asyncio.sleep(0.6)
                task.cancel()
                await task

            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(run_and_cancel())
            self.assertFalse(out_mp4.exists())

    def test_blackboard_theme_preset_and_default_preservation(self):
        import asyncio
        import json
        from aiohttp import web
        from video_engine import (
            RENDERER_HTML,
            SUBJECT_THEMES,
            find_browser,
            find_free_port,
            resolve_project_theme,
        )

        # Default theme is blackboard (pure black background + fluorescent accents)
        def_theme = resolve_project_theme("Mathematics", {})
        self.assertEqual(def_theme["preset"], "blackboard")
        self.assertEqual(def_theme["bg1"], "#000000")
        self.assertEqual(def_theme["primary"], "#22F3FF")
        self.assertEqual(def_theme["secondary"], "#FFE44D")
        self.assertEqual(resolve_project_theme("Mathematics", {}, theme_preset="default")["preset"], "blackboard")

        # Explicit blackboard preset via CLI or scenes.json
        bb_cli = resolve_project_theme("Mathematics", {}, theme_preset="neon")
        bb_scene = resolve_project_theme("Physics", {"theme": {"preset": "blackboard"}})
        self.assertEqual(bb_cli["preset"], "blackboard")
        self.assertEqual(bb_cli["bg1"], "#000000")
        self.assertEqual(bb_scene["preset"], "blackboard")
        self.assertEqual(bb_scene["primary"], "#22F3FF")
        self.assertEqual(bb_scene["secondary"], "#FFE44D")

        # Existing blue studio theme remains available as optional preset
        blue_cli = resolve_project_theme("Mathematics", {}, theme_preset="blue")
        blue_scene = resolve_project_theme("Mathematics", {"theme": {"preset": "navy"}})
        self.assertEqual(blue_cli["preset"], "blue")
        self.assertEqual(blue_cli["primary"], SUBJECT_THEMES["Mathematics"]["primary"])
        self.assertEqual(blue_scene["preset"], "blue")

        with self.assertRaises(ValueError):
            resolve_project_theme("Mathematics", {}, theme_preset="unknown_theme")

        # Clip signature differs between default blackboard theme and optional blue theme
        clip = {"clip_id": "q01", "payload": {"id": "q01"}}
        narr = {"language": "en", "voice_profile": {"voice": "en-US-AndrewNeural", "rate": "+8%"}, "segments": {}}
        self.assertNotEqual(
            compute_clip_signature(clip, narr, 1280, 720, 30, theme=def_theme),
            compute_clip_signature(clip, narr, 1280, 720, 30, theme=blue_cli),
        )

        # Verify pure black background, no green reveal tint, and no brown exam-trick fill
        mcq_scene = {
            "kind": "mcq",
            "id": "bb_mcq_check",
            "start": 0.0,
            "end": 12.0,
            "prompt_start": 0.0,
            "prompt_end": 2.0,
            "think_start": 2.0,
            "think_end": 4.0,
            "reveal_start": 4.0,
            "reveal_end": 7.0,
            "proof_start": 7.0,
            "proof_end": 12.0,
            "data": {
                "number_label": "MCQ 01 / 01",
                "marks": 1,
                "prompt": {"question_line": "Sample question?"},
                "options": [
                    {"label": "A", "text": "Wrong"},
                    {"label": "B", "text": "Right"},
                ],
                "correct_option": "B",
                "reveal": {"headline": "Option B", "subline": "Explanation"},
                "solution_beats": [
                    {"tag": "EXAM TRICK", "accent": "gold", "is_trick": True, "tokens": [{"kind": "text", "text": "Trick body"}], "sub": "Sub note"},
                ],
                "diagram": {"kind": "key_points_panel", "title": "Summary", "cards": []},
            },
            "beats": [
                {"tag": "EXAM TRICK", "accent": "gold", "is_trick": True, "tokens": [{"kind": "text", "text": "Trick body"}], "sub": "Sub note", "start": 7.5, "end": 11.5},
            ],
        }
        timeline = {
            "width": 640, "height": 360, "logical_width": 1920, "logical_height": 1080,
            "fps": 30, "total_duration": 12.0, "total_frames": 1,
            "theme": bb_cli,
            "scenes": [mcq_scene],
        }
        html = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(timeline, ensure_ascii=False))
        test_js = """
async function runExport() {
  renderFrame(5.5);
  const corner = Array.from(ctx.getImageData(10, 350, 1, 1).data);
  const optBFill = Array.from(ctx.getImageData(540, 185, 1, 1).data);
  const officialFill = Array.from(ctx.getImageData(450, 320, 1, 1).data);
  renderFrame(9.0);
  const trickFill = Array.from(ctx.getImageData(250, 220, 1, 1).data);
  await fetch("/done", { method: "POST", body: JSON.stringify({ corner, optBFill, officialFill, trickFill, isBlackboard: IS_BLACKBOARD, bg1: C.bg1, teal: C.teal, gold: C.gold }) });
}
"""
        i0 = html.index("async function runExport()")
        i1 = html.index("window.addEventListener(", i0)
        html = html[:i0] + test_js + html[i1:]

        async def run_check():
            done = asyncio.Event()
            box = [None]

            async def h_idx(_r):
                return web.Response(text=html, content_type="text/html")

            async def h_done(req):
                box[0] = json.loads(await req.text())
                done.set()
                return web.Response(text="ok")

            app = web.Application()
            app.router.add_get("/", h_idx)
            app.router.add_post("/done", h_done)
            port = find_free_port()
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
                proc = subprocess.Popen([
                    str(find_browser()), "--headless=new", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={prof}", "--window-size=640,360", f"http://127.0.0.1:{port}/",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(done.wait(), timeout=30)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            await runner.cleanup()
            return box[0]

        res = asyncio.run(run_check())
        self.assertTrue(res["isBlackboard"])
        self.assertEqual(res["bg1"], "#000000")
        self.assertEqual(res["teal"], "#22F3FF")
        self.assertEqual(res["gold"], "#FFE44D")
        self.assertEqual(res["corner"], [0, 0, 0, 255])
        # Reveal option card and official answer banner retain dark black background (no green tint)
        self.assertLessEqual(max(res["optBFill"][:3]), 15)
        self.assertLessEqual(max(res["officialFill"][:3]), 15)
        # Exam trick card retains dark black background (no brown goldBg tint)
        self.assertLessEqual(max(res["trickFill"][:3]), 20)


if __name__ == "__main__":
    unittest.main()
