Run all commands in PowerShell from C:\AI-Projects\CBSE-Videos:

======================================================================
0. COMMON BOOKEND & SUBJECT MINDMAPS
======================================================================
# Common ThankYou outro (1080p, no bookends):
python Source\engine\video_engine.py --scenes Output\common\scenes.json --no-bookends --merge

# Subject Book Mindmaps (Chemistry / Maths / Physics):
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter mindmap --validate-only
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter mindmap --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Maths --chapter mindmap --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Physics --chapter mindmap --skip-existing --workers 3 --merge

======================================================================
1. PYQ VIDEOS (Output\PYQ\<Subject>\<chXX_Chapter_Name>\<partX>\)
   Supported --subject values: Maths (ch01..ch13), Physics (ch01..ch14), Chemistry (ch01..ch10)
   Supported --part values:    part1 (1M MCQs & A-R), part2 (2M/3M/4M/5M Subjective)
======================================================================

# 1A. Prep batch locally (0 AI credits — builds _prep\ inventory + contact sheets):
python Source\engine\prep_batch.py --subject Maths --chapter ch09 --part part1
python Source\engine\prep_batch.py --subject Maths --chapter ch01 --part part2
python Source\engine\prep_batch.py --subject Physics --chapter ch01 --part part1
python Source\engine\prep_batch.py --subject Physics --chapter ch01 --part part2
python Source\engine\prep_batch.py --subject Chemistry --chapter ch01 --part part1
python Source\engine\prep_batch.py --subject Chemistry --chapter ch01 --part part2

# 1B. Prompt for fresh AI chat:
Follow START_PHASE2_INSTRUCTIONS.md for <Subject> <chXX> <partX>. Stop after --validate-only passes.

# 1C. Validate scenes + narration locally (0 credits):
python Source\engine\video_engine.py --subject Maths --chapter ch09 --part part1 --validate-only
python Source\engine\video_engine.py --subject Physics --chapter ch01 --part part1 --validate-only
python Source\engine\video_engine.py --subject Chemistry --chapter ch01 --part part1 --validate-only

# 1D. Render & merge locally (0 credits, auto-appends Output\common\ThankYou.mp4):
python Source\engine\video_engine.py --subject Maths --chapter ch09 --part part1 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --subject Physics --chapter ch01 --part part1 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --subject Chemistry --chapter ch01 --part part1 --skip-existing --workers 3 --merge

# 1E. Cleanup _prep\ after final merge:
python Source\engine\prep_batch.py --cleanup --subject Maths --chapter ch09 --part part1
python Source\engine\prep_batch.py --cleanup --subject Physics --chapter ch01 --part part1
python Source\engine\prep_batch.py --cleanup --subject Chemistry --chapter ch01 --part part1

======================================================================
2. MERGE COMMANDS FOR PYQs & TEXTBOOKS (Source\engine\merge_videos.py)
======================================================================

# Re-merge an entire PYQ batch by shorthand (auto-appends ThankYou.mp4, lossless copy):
python Source\engine\merge_videos.py --subject Maths --chapter ch03 --part part1
python Source\engine\merge_videos.py --subject Maths --chapter ch01 --part part2
python Source\engine\merge_videos.py --subject Physics --chapter ch01 --part part1
python Source\engine\merge_videos.py --subject Chemistry --chapter ch01 --part part1

# Re-merge an entire Textbook chapter or Mindmap by shorthand:
python Source\engine\merge_videos.py --mode textbook --subject Chemistry --chapter ch01
python Source\engine\merge_videos.py --mode textbook --subject Physics --chapter ch01
python Source\engine\merge_videos.py --mode textbook --subject Maths --chapter ch01
python Source\engine\merge_videos.py --mode textbook --subject Chemistry --chapter mindmap

# Merge from an explicit manifest file (any language --lang or custom path):
python Source\engine\merge_videos.py --manifest Output\PYQ\Maths\ch01_Relations_and_Functions\part1_mcqs\manifest.en.json
python Source\engine\merge_videos.py --manifest Output\PYQ\Physics\ch01_Electric_Charges_and_Fields\part1_mcqs\manifest.en.json
python Source\engine\merge_videos.py --manifest Output\PYQ\Chemistry\ch01_Solutions\part1_mcqs\manifest.en.json
python Source\engine\merge_videos.py --manifest Output\textbook\Chemistry\ch01_Solutions\manifest.en.json

# Filter PYQ clips by year, marks, kind, or specific clip IDs:
python Source\engine\merge_videos.py --subject Maths --chapter ch01 --part part2 --year 2025 2026 --output Output\PYQ\Maths\ch01_Relations_and_Functions\ch01_2025_2026_sub.mp4
python Source\engine\merge_videos.py --subject Physics --chapter ch01 --part part2 --marks 3 5 --output Output\PYQ\Physics\ch01_Electric_Charges_and_Fields\ch01_3m_5m.mp4
python Source\engine\merge_videos.py --manifest Output\PYQ\Chemistry\ch01_Solutions\part1_mcqs\manifest.en.json --year 2026 --marks 1 --output Output\PYQ\Chemistry\ch01_Solutions\ch01_2026_mcqs.mp4
python Source\engine\merge_videos.py --manifest <manifest.en.json> --ids intro q01 q02 outro --output custom_subset.mp4

# Merge an explicit list of .mp4 files (e.g., cross-chapter marathon or part1 + part2):
python Source\engine\merge_videos.py --inputs clip1.mp4 clip2.mp4 clip3.mp4 --output Output\PYQ\Maths\ch01_Relations_and_Functions\ch01_complete.mp4

# Useful merge flags (combine with any command above):
#   --no-bookends    Do NOT append Output\common\ThankYou.mp4
#   --reencode       Force H.264/AAC re-encoding (needed only if combining different resolutions/fps)
#   --lang hi        Resolve manifest.hi.json instead of manifest.en.json
#   --exclude-kind intro outro thankyou

======================================================================
3. TEXTBOOK LECTURE VIDEOS (Output\textbook\<Subject>\<chXX_Chapter_Name>\)
======================================================================

# 3A. Prep textbook PDF + answers locally (0 AI credits — extracts pages/figures/answers into _prep\ & assets\):
python Source\engine\prep_textbook.py --subject Chemistry --chapter ch01 --pdf docs\Chemistry\Part-1\lech101.pdf --answers docs\Chemistry\Part-1\lech1an.pdf
python Source\engine\prep_textbook.py --subject Chemistry --chapter ch06 --pdf docs\Chemistry\Part-2\lech201.pdf --answers docs\Chemistry\Part-2\lech2an.pdf
python Source\engine\prep_textbook.py --subject Physics --chapter ch01 --pdf docs\Physics\Part-1\leph101.pdf --answers docs\Physics\Part-1\leph1an.pdf
python Source\engine\prep_textbook.py --subject Physics --chapter ch09 --pdf docs\Physics\Part-2\leph201.pdf --answers docs\Physics\Part-2\leph2an.pdf
python Source\engine\prep_textbook.py --subject Maths --chapter ch01 --pdf docs\Maths\Part-1\lemh101.pdf --answers docs\Maths\Part-1\lemh1an.pdf
python Source\engine\prep_textbook.py --subject Maths --chapter ch07 --pdf docs\Maths\Part-2\lemh201.pdf --answers docs\Maths\Part-2\lemh2an.pdf

# 3B. Prompt for fresh AI chat:
Follow START_PHASE2_INSTRUCTIONS.md (§6 Textbook Lectures) for <Subject> <chXX>. Stop after --validate-only passes.

# 3C. Validate scenes + narration locally:
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --validate-only
python Source\engine\video_engine.py --mode textbook --subject Physics --chapter ch01 --validate-only
python Source\engine\video_engine.py --mode textbook --subject Maths --chapter ch01 --validate-only

# 3D. Render & merge locally (0 credits, auto-appends Output\common\ThankYou.mp4):
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Physics --chapter ch01 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Maths --chapter ch01 --skip-existing --workers 3 --merge

# 3E. Cleanup _prep folder after final merge (preserves assets\):
python Source\engine\prep_textbook.py --cleanup --subject Chemistry --chapter ch01
python Source\engine\prep_textbook.py --cleanup --subject Physics --chapter ch01
python Source\engine\prep_textbook.py --cleanup --subject Maths --chapter ch01

======================================================================
4. SINGLE-CLIP RE-RENDER, TTS TUNING & ENGINE TESTS
======================================================================

# Re-render a single clip and re-merge (works with PYQ, Textbook, OR --scenes):
python Source\engine\video_engine.py --subject Maths --chapter ch03 --part part1 --only <clip_id> --merge
python Source\engine\video_engine.py --subject Physics --chapter ch01 --part part1 --only <clip_id> --merge
python Source\engine\video_engine.py --subject Chemistry --chapter ch01 --part part1 --only <clip_id> --merge
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --only <clip_id> --merge
python Source\engine\video_engine.py --mode textbook --subject Physics --chapter mindmap --only <clip_id> --merge

# Tune TTS concurrency or retry backoff (if Edge TTS is slow or flaky on your network):
python Source\engine\video_engine.py --subject Maths --chapter ch03 --part part1 --skip-existing --workers 3 --tts-workers 2 --tts-retry-wait 6 --merge
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --skip-existing --workers 3 --tts-workers 2 --tts-retry-wait 6 --merge

# Color theme preset (--theme blackboard [default] | blue):
#   blackboard = default theme: pure black background with white & fluorescent text (aliases: default, black, neon, fluorescent)
#   blue       = optional navy blue studio theme (aliases: navy, classic, studio)
#   Set in scenes.json via: "theme": { "preset": "blackboard" } (or "blue" when using the optional blue theme)
python Source\engine\video_engine.py --scenes Output\common\scenes.json --no-bookends --merge
python Source\engine\video_engine.py --subject Maths --chapter ch09 --part part1 --skip-existing --workers 3 --merge
python Source\engine\video_engine.py --mode textbook --subject Chemistry --chapter ch01 --theme blue --skip-existing --workers 3 --merge

# Run engine unit tests:
python -m unittest discover -s Source\engine -p "test_*.py" -v