"""Merge standalone section/question MP4 clips into a single continuous video.

Works with any subject (Maths, Physics, Chemistry) and mode (PYQ or Textbook).
Supports:
  - Merging from an engine-generated manifest.<lang>.json (or --chapter chXX --part partX)
  - Automatic resolution/fps-matched ThankYou.mp4 end bookend from Output/common (welcome.mp4 is ignored; welcome greeting lives in intro)
  - Merging an explicit ordered list of .mp4 files
  - Fast lossless stream copy when clips match, or --reencode for mixed specs
  - Automatic MP4 chapter markers (ffmetadata) and merged provenance metadata

Examples:
  python Source\\engine\\merge_videos.py --chapter ch02 --part part1
  python Source\\engine\\merge_videos.py --manifest Output\\PYQ\\Maths\\ch01_Relations_and_Functions\\part1_mcqs\\manifest.en.json
  python Source\\engine\\merge_videos.py --manifest manifest.en.json --year 2024 --marks 1 --output 2024_1mark.mp4
  python Source\\engine\\merge_videos.py --inputs clip1.mp4 clip2.mp4 --output merged.mp4
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import imageio_ffmpeg

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from batch_paths import COMMON_DIR, COMMON_THANKYOU, resolve_batch_dir, resolve_textbook_dir  # noqa: E402


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_clip(path: Path) -> dict:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    res = subprocess.run(
        [ff, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    info = res.stderr.decode("utf-8", errors="replace")
    dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    duration = 0.0
    if dur_m:
        duration = int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3))
    v_m = re.search(r"Video:\s*([^\s,]+).*?,\s*(\d{3,4}x\d{3,4})\b.*?(\d+(?:\.\d+)?)\s*fps", info)
    a_m = re.search(r"Audio:\s*([^\s,]+).*?(\d+)\s*Hz,\s*([^,\s]+)", info)
    return {
        "duration": round(duration, 3),
        "video_codec": v_m.group(1) if v_m else None,
        "resolution": v_m.group(2) if v_m else None,
        "fps": v_m.group(3) if v_m else None,
        "audio_codec": a_m.group(1) if a_m else None,
        "sample_rate": a_m.group(2) if a_m else None,
        "channels": a_m.group(3) if a_m else None,
    }


def _escape_ffmeta(value: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def write_ffmetadata(chapters: list[dict], target: Path):
    lines = [";FFMETADATA1"]
    for ch in chapters:
        start_ms = int(round(ch["start_seconds"] * 1000))
        end_ms = max(start_ms + 1, int(round(ch["end_seconds"] * 1000)))
        lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={end_ms}",
            f"title={_escape_ffmeta(ch['title'])}",
        ])
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def filter_manifest_clips(
    clips: list[dict],
    ids: list[str] | None = None,
    years: list[int] | None = None,
    marks: list[int] | None = None,
    kinds: list[str] | None = None,
    exclude_kinds: list[str] | None = None,
) -> list[dict]:
    selected = list(clips)
    if ids:
        order = {cid: idx for idx, cid in enumerate(ids)}
        selected = [c for c in selected if c["clip_id"] in order]
        selected.sort(key=lambda c: order[c["clip_id"]])
    if kinds:
        allowed = set(kinds)
        selected = [c for c in selected if c.get("kind") in allowed]
    if exclude_kinds:
        blocked = set(exclude_kinds)
        selected = [c for c in selected if c.get("kind") not in blocked]
    if years:
        y_set = set(years)
        selected = [
            c for c in selected
            if c.get("kind") in ("intro", "section", "outro")
            or bool(y_set.intersection(c.get("years", [])))
        ]
    if marks:
        m_set = set(marks)
        selected = [
            c for c in selected
            if c.get("kind") in ("intro", "section", "outro")
            or c.get("marks") in m_set
        ]
    return selected


def prepare_common_clip(
    src_path: Path,
    width: int,
    height: int,
    fps: int = 30,
    cache_dir: Path | None = None,
) -> Path:
    """Convert a common bookend clip (welcome/ThankYou) to match target resolution, fps, and audio specs."""
    src_path = Path(src_path).resolve()
    if not src_path.exists():
        raise FileNotFoundError(f"Common bookend clip not found: {src_path}")

    cache_root = (cache_dir or (COMMON_DIR / ".cache")).resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    src_hash = sha256_file(src_path)[:10]
    cached = cache_root / f"{src_path.stem}_{width}x{height}_{fps}fps_{src_hash}.mp4"
    if cached.exists() and cached.stat().st_size > 0:
        return cached

    probe = probe_clip(src_path)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    tmp_out = cached.with_suffix(".tmp.mp4")
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"fps={fps},setsar=1"
    )
    is_720p = width <= 1280
    crf = "20" if is_720p else "17"
    preset = "fast" if is_720p else "medium"

    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src_path)]
    if not probe.get("audio_codec"):
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])
        cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-shortest"])
    else:
        cmd.extend(["-map", "0:v:0", "-map", "0:a:0"])

    cmd.extend([
        "-vf", vf,
        "-c:v", "libx264", "-profile:v", "high", "-preset", preset, "-crf", crf,
        "-pix_fmt", "yuv420p", "-video_track_timescale", "15360",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(tmp_out),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    tmp_out.replace(cached)
    return cached


def _parse_resolution(res: str | None) -> tuple[int, int]:
    if res and "x" in res:
        w, h = res.lower().split("x", 1)
        return int(w), int(h)
    return 1280, 720


def _norm_fps(fps_val: str | None) -> int:
    try:
        return int(round(float(fps_val or 30)))
    except ValueError:
        return 30


def merge_clips(
    clip_entries: list[dict],
    output_mp4: Path,
    reencode: bool = False,
    metadata_extra: dict | None = None,
) -> dict:
    if not clip_entries:
        raise ValueError("No video clips selected to merge.")

    resolved = []
    specs = set()
    for entry in clip_entries:
        path = Path(entry["path"]).resolve()
        if not path.exists():
            raise FileNotFoundError(f"Clip missing: {path}")
        info = probe_clip(path)
        specs.add((
            info["video_codec"], info["resolution"], _norm_fps(info["fps"]),
            info["audio_codec"], info["sample_rate"], info["channels"],
        ))
        resolved.append({**entry, "abs_path": path, "probe": info})

    must_reencode = reencode or len(specs) > 1
    output_mp4 = output_mp4.resolve()
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    # Build chapter timeline
    chapters = []
    cursor = 0.0
    for item in resolved:
        dur = item["probe"]["duration"] or float(item.get("duration_seconds", 0.0))
        chapters.append({
            "clip_id": item.get("clip_id", item["abs_path"].stem),
            "kind": item.get("kind", "clip"),
            "title": item.get("title", item["abs_path"].stem),
            "start_seconds": round(cursor, 3),
            "end_seconds": round(cursor + dur, 3),
            "duration_seconds": round(dur, 3),
            "marks": item.get("marks"),
            "years": item.get("years", []),
            "sources": item.get("sources", []),
        })
        cursor += dur

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        concat_file = tmp_dir / "concat.txt"
        lines = []
        for item in resolved:
            escaped = item["abs_path"].as_posix().replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        ffmeta_file = tmp_dir / "chapters.ffmeta"
        write_ffmetadata(chapters, ffmeta_file)

        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(ffmeta_file),
            "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", "1",
        ]
        if must_reencode:
            cmd.extend([
                "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            ])
        else:
            cmd.extend(["-c", "copy"])
        cmd.extend(["-movflags", "+faststart", str(output_mp4)])
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    final_probe = probe_clip(output_mp4)
    meta = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "video_file": output_mp4.name,
        "video_sha256": sha256_file(output_mp4),
        "video_size_mb": round(output_mp4.stat().st_size / (1024 * 1024), 2),
        "merge_mode": "reencoded" if must_reencode else "lossless_stream_copy",
        "clip_count": len(resolved),
        "duration_seconds": final_probe["duration"],
        "resolution": final_probe["resolution"],
        "fps": final_probe["fps"],
        "chapters": chapters,
        **(metadata_extra or {}),
    }
    meta_path = output_mp4.with_suffix(".meta.json")
    save_json(meta_path, meta)
    return meta


def merge_from_manifest(
    manifest_path: Path,
    output_mp4: Path | None = None,
    reencode: bool = False,
    ids: list[str] | None = None,
    years: list[int] | None = None,
    marks: list[int] | None = None,
    kinds: list[str] | None = None,
    exclude_kinds: list[str] | None = None,
    include_bookends: bool = True,
    welcome_path: Path | None = None,
    thankyou_path: Path | None = None,
) -> dict:
    manifest_path = manifest_path.resolve()
    manifest = load_json(manifest_path)
    base_dir = manifest_path.parent
    selected = filter_manifest_clips(
        manifest["clips"], ids=ids, years=years, marks=marks,
        kinds=kinds, exclude_kinds=exclude_kinds,
    )
    entries = [{**c, "path": str((base_dir / c["file"]).resolve())} for c in selected]
    if not entries:
        raise ValueError("No video clips selected to merge.")

    bookends_meta = {"welcome": False, "thankyou": False}
    excluded_set = set(exclude_kinds or [])
    if include_bookends:
        first_probe = probe_clip(Path(entries[0]["path"]))
        target_w, target_h = _parse_resolution(first_probe.get("resolution"))
        target_fps = _norm_fps(first_probe.get("fps"))

        # welcome.mp4 is intentionally ignored by default (welcome greeting is narrated in the intro clip).
        t_src = Path(thankyou_path) if thankyou_path else COMMON_THANKYOU

        has_thankyou = entries[-1].get("clip_id") == "common_thankyou" or entries[-1].get("kind") == "thankyou"
        if not has_thankyou and "thankyou" not in excluded_set and t_src.exists():
            t_norm = prepare_common_clip(t_src, target_w, target_h, target_fps)
            entries.append({
                "clip_id": "common_thankyou",
                "kind": "thankyou",
                "title": "Thank You",
                "path": str(t_norm),
            })
            bookends_meta["thankyou"] = True

    if output_mp4 is None:
        default_name = manifest.get("default_merged_filename") or f"{manifest_path.stem}_merged.mp4"
        output_mp4 = base_dir / default_name
    extra = {
        "subject": manifest.get("subject"),
        "mode": manifest.get("mode"),
        "language": manifest.get("language"),
        "chapter_id": manifest.get("chapter_id"),
        "chapter_title": manifest.get("chapter_title"),
        "source_manifest": manifest_path.name,
        "voice": manifest.get("voice"),
        "rate": manifest.get("rate"),
        "bookends": bookends_meta,
    }
    return merge_clips(entries, output_mp4, reencode=reencode, metadata_extra=extra)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", help="Path to manifest.<lang>.json produced by video_engine.py")
    parser.add_argument("--mode", choices=["pyq", "textbook"], default="pyq", help="Mode when resolving --chapter (default: pyq)")
    parser.add_argument("--chapter", help="Shorthand chapter ID (e.g., ch01..ch14, mindmap, or 1..14)")
    parser.add_argument("--part", help="Shorthand batch part (e.g., part1, part2; required for pyq mode)")
    parser.add_argument("--lang", default="en", help="Language code when resolving --chapter/--part (default: en)")
    parser.add_argument("--subject", default="Maths", help="Subject folder under Output/PYQ or Output/textbook (default: Maths)")
    parser.add_argument("--inputs", nargs="+", help="Explicit ordered list of .mp4 files to merge")
    parser.add_argument("--output", help="Destination merged .mp4 path")
    parser.add_argument("--reencode", action="store_true", help="Force H.264/AAC re-encoding instead of stream copy")
    parser.add_argument("--no-bookends", action="store_true", help="Skip appending Output/common/ThankYou.mp4")
    parser.add_argument("--ids", nargs="+", help="Merge only these clip_ids (in the order given)")
    parser.add_argument("--year", type=int, nargs="+", help="Filter manifest clips by exam year(s)")
    parser.add_argument("--marks", type=int, nargs="+", help="Filter manifest clips by mark value(s)")
    parser.add_argument("--kind", nargs="+", help="Include only clip kinds (intro, section, mcq, subjective, concept, outro)")
    parser.add_argument("--exclude-kind", nargs="+", help="Exclude clip kinds (e.g., intro outro welcome thankyou)")
    args = parser.parse_args()

    manifest_path: Path | None = None
    if args.manifest:
        manifest_path = Path(args.manifest)
    elif args.mode == "textbook" and args.chapter:
        _, _, ch_dir = resolve_textbook_dir(args.chapter, subject=args.subject)
        manifest_path = ch_dir / f"manifest.{args.lang}.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    elif args.chapter and args.part:
        _, _, _, batch_dir = resolve_batch_dir(args.chapter, args.part, subject=args.subject)
        manifest_path = batch_dir / f"manifest.{args.lang}.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    elif not args.inputs:
        parser.error("Provide --chapter & --part (or --mode textbook --chapter), OR --manifest, OR --inputs.")

    if manifest_path:
        result = merge_from_manifest(
            manifest_path,
            output_mp4=Path(args.output) if args.output else None,
            reencode=args.reencode,
            ids=args.ids,
            years=args.year,
            marks=args.marks,
            kinds=args.kind,
            exclude_kinds=args.exclude_kind,
            include_bookends=not args.no_bookends,
        )
    else:
        if not args.output:
            raise SystemExit("--output is required when using --inputs")
        entries = [{"clip_id": Path(p).stem, "title": Path(p).stem, "path": p} for p in args.inputs]
        result = merge_clips(entries, Path(args.output), reencode=args.reencode)

    print(json.dumps({
        "output": result["video_file"],
        "clip_count": result["clip_count"],
        "duration_seconds": result["duration_seconds"],
        "size_mb": result["video_size_mb"],
        "resolution": result["resolution"],
        "merge_mode": result["merge_mode"],
        "bookends": result.get("bookends"),
    }, indent=2))


if __name__ == "__main__":
    main()
