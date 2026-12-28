"""Reusable Track A animated video engine for CBSE Maths, Physics & Chemistry.

Supports both PYQ (MCQs, Assertion-Reason, 2M/3M/4M/5M subjective) and Textbook
Chapter Explanations. Visuals (scenes.json) are strictly decoupled from language
narration and voice director instructions (narration.<lang>.json), enabling
straightforward multi-language dubbing without touching animations.

Every section, question, or concept segment is rendered to its own standalone
MP4 clip under <out_dir>/clips/<lang>/ so individual clips can be reviewed,
edited, and re-rendered independently, then combined via merge_videos.py.

Usage (shorthand — recommended):
  python Source\\engine\\video_engine.py --chapter ch03 --part part1 --validate-only
  python Source\\engine\\video_engine.py --chapter ch03 --part part1 --skip-existing --workers 3 --merge

Legacy explicit paths are still supported:
  python Source\\engine\\video_engine.py --scenes <scenes.json> --narration <narration.en.json>
  python Source\\engine\\video_engine.py --scenes <scenes.json> --lang en --only 01_math-ch01-linear-domain-mcq
  python Source\\engine\\video_engine.py --scenes <scenes.json> --lang en --skip-existing --merge
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import socket
import subprocess
import sys
import tempfile
import time
import wave

import aiohttp
from aiohttp import web
import edge_tts
import imageio_ffmpeg
import numpy as np

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from batch_paths import resolve_batch_dir, resolve_textbook_dir  # noqa: E402
from merge_videos import merge_from_manifest, sha256_file  # noqa: E402


CHROME_PATHS = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
]
SAMPLE_RATE = 48000

SUBJECT_THEMES = {
    "Mathematics": {"primary": "#2DD4BF", "primaryGlow": "rgba(45, 212, 191, 0.22)", "secondary": "#FBBF24", "secondaryBg": "rgba(251, 191, 36, 0.13)", "accent2": "#818CF8"},
    "Maths": {"primary": "#2DD4BF", "primaryGlow": "rgba(45, 212, 191, 0.22)", "secondary": "#FBBF24", "secondaryBg": "rgba(251, 191, 36, 0.13)", "accent2": "#818CF8"},
    "Physics": {"primary": "#38BDF8", "primaryGlow": "rgba(56, 189, 248, 0.22)", "secondary": "#F59E0B", "secondaryBg": "rgba(245, 158, 11, 0.14)", "accent2": "#A78BFA"},
    "Chemistry": {"primary": "#34D399", "primaryGlow": "rgba(52, 211, 153, 0.22)", "secondary": "#F472B6", "secondaryBg": "rgba(244, 114, 182, 0.14)", "accent2": "#60A5FA"},
}

THEME_PRESET_ALIASES = {
    "default": "blackboard",
    "blackboard": "blackboard",
    "black": "blackboard",
    "neon": "blackboard",
    "neon_black": "blackboard",
    "neon-black": "blackboard",
    "fluorescent": "blackboard",
    "blue": "blue",
    "navy": "blue",
    "classic": "blue",
    "studio": "blue",
}

BLACKBOARD_THEME = {
    "preset": "blackboard",
    "bg0": "#000000",
    "bg1": "#000000",
    "primary": "#22F3FF",
    "primaryGlow": "rgba(34, 243, 255, 0.16)",
    "secondary": "#FFE44D",
    "secondaryBg": "rgba(255, 228, 77, 0.12)",
    "accent2": "#C084FC",
    "emerald": "#39FF88",
    "emeraldBg": "rgba(57, 255, 136, 0.14)",
    "coral": "#FF5E8E",
    "coralBg": "rgba(255, 94, 142, 0.15)",
    "textSecondary": "#67E8F9",
    "textWarm": "#FFE44D",
}


def normalize_theme_preset(value: str | None) -> str:
    if value is None or str(value).strip() == "":
        return "blackboard"
    key = str(value).strip().lower()
    if key not in THEME_PRESET_ALIASES:
        raise ValueError(f"Unknown theme preset '{value}'. Expected 'blackboard' (default) or 'blue'.")
    return THEME_PRESET_ALIASES[key]


def resolve_project_theme(subject: str, scenes: dict, theme_preset: str | None = None) -> dict:
    scene_theme = dict(scenes.get("theme") or {})
    raw_preset = theme_preset if theme_preset is not None else (scenes.get("theme_preset") or scene_theme.get("preset"))
    preset = normalize_theme_preset(raw_preset)
    scene_theme.pop("preset", None)
    if preset == "blackboard":
        return {**BLACKBOARD_THEME, **scene_theme, "preset": "blackboard"}
    return {**SUBJECT_THEMES.get(subject, SUBJECT_THEMES["Mathematics"]), **scene_theme, "preset": "blue"}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slugify(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", text).strip("_")[:64] or "clip"


def find_browser() -> Path:
    for candidate in CHROME_PATHS:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("Chrome or Edge executable is required for headless Canvas rendering.")


def run_ffmpeg(*args):
    return subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *map(str, args)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def decode_mp3_mono_float(path: Path) -> np.ndarray:
    res = run_ffmpeg(
        "-v", "error", "-i", path, "-ar", SAMPLE_RATE, "-ac", 1, "-f", "f32le", "-",
    )
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def measure_loudness(path: Path) -> dict:
    res = run_ffmpeg(
        "-i", path, "-af", "loudnorm=I=-16:TP=-1.5:LRA=7:print_format=json", "-f", "null", "-",
    )
    log = res.stderr.decode("utf-8", errors="replace")
    return json.loads(log[log.rfind("{"):log.rfind("}") + 1])


def normalize_spoken_text(text: str, glossary: dict[str, str] | None = None) -> str:
    spoken = text
    if glossary:
        for src, dst in glossary.items():
            spoken = spoken.replace(src, dst)
    # Replace typographic dashes/ellipsis that can trigger Edge TTS WS drops
    spoken = (
        spoken.replace("\u2014", ", ")
        .replace("\u2013", ", ")
        .replace("\u2026", ", ")
    )
    spoken = re.sub(r"\s+", " ", spoken).strip()
    return spoken


def resolve_narration_segment(narration: dict, key: str, fallback_text: str | None = None) -> dict:
    segments = narration.get("segments", {})
    entry = segments.get(key)
    if entry is None:
        if fallback_text is not None:
            entry = {"text": fallback_text}
        else:
            raise KeyError(f"Missing narration segment key '{key}' in narration.{narration.get('language', '?')}.json")
    if isinstance(entry, str):
        entry = {"text": entry}
    profile = narration["voice_profile"]
    return {
        "key": key,
        "text": normalize_spoken_text(entry["text"], narration.get("pronunciation_glossary")),
        "voice": entry.get("voice_override") or profile["voice"],
        "rate": entry.get("rate_override") or profile["rate"],
        "pitch": entry.get("pitch_override") or profile.get("pitch", "+0Hz"),
        "pause_after_s": entry.get("pause_after_s"),
    }


def _validate_voice_language(language: str, voice: str, context: str):
    lang_base = language.split("-")[0].lower()
    if lang_base == "en" and "MultilingualNeural" in voice:
        raise ValueError(
            f"Disallowed voice {voice!r} for English narration ({context}): "
            "Edge TTS MultilingualNeural voices auto-detect language per phrase and can switch out of English on math tokens. "
            "Use a monolingual English voice such as 'en-US-AndrewNeural'."
        )
    m = re.match(r"^([a-z]{2,3})-[A-Z]{2,}-", voice)
    if m and "MultilingualNeural" not in voice and m.group(1).lower() != lang_base:
        raise ValueError(
            f"Voice locale {voice!r} does not match narration language {language!r} ({context})."
        )


def validate_narration(narration: dict):
    language = narration.get("language")
    if not language:
        raise ValueError("Narration file must define 'language' (e.g., 'en', 'hi', 'ta').")
    profile = narration.get("voice_profile")
    if not isinstance(profile, dict) or not profile.get("voice") or not profile.get("rate"):
        raise ValueError("Narration file must define 'voice_profile' with 'voice' and 'rate'.")
    _validate_voice_language(language, profile["voice"], "voice_profile.voice")
    instructions = narration.get("voice_instructions")
    if not isinstance(instructions, dict) or not instructions.get("tone"):
        raise ValueError("Narration file must include 'voice_instructions' so future language conversions keep consistent delivery.")
    segments = narration.get("segments")
    if not isinstance(segments, dict) or not segments:
        raise ValueError("Narration file must contain a non-empty 'segments' map.")
    for seg_key, entry in segments.items():
        if isinstance(entry, dict) and entry.get("voice_override"):
            _validate_voice_language(language, entry["voice_override"], f"segments.{seg_key}.voice_override")


def verify_source_chapter(scenes: dict, scenes_path: Path):
    source_rel = scenes.get("source_chapter_file")
    if not source_rel:
        return
    chapter_path = (scenes_path.parent / source_rel).resolve()
    if not chapter_path.exists():
        raise FileNotFoundError(f"Referenced source_chapter_file missing: {chapter_path}")
    chapter_data = load_json(chapter_path)
    raw_questions = chapter_data.get("questions", [])
    if raw_questions and "file" in raw_questions[0] and "source_occurrences" not in raw_questions[0]:
        # Physics/Chemistry chapter index pointing to papers/<year>/<code>.json shards
        db_dir = chapter_path.parents[2]
        paper_cache: dict[str, dict[str, dict]] = {}
        by_id: dict[str, dict] = {}
        for ref in raw_questions:
            rel_file = ref["file"]
            if rel_file not in paper_cache:
                paper = load_json(db_dir / rel_file)
                paper_cache[rel_file] = {pq["id"]: pq for pq in paper.get("questions", [])}
            pq = paper_cache[rel_file].get(ref["id"])
            if pq:
                by_id[pq["id"]] = pq
        all_ref_sources = set(by_id.keys())
    else:
        by_id = {q["id"]: q for q in raw_questions}
        all_ref_sources = {
            o["id"]
            for q in raw_questions
            for o in q.get("source_occurrences", [])
        } or set(by_id.keys())
    entries = list(scenes.get("questions", [])) + [
        it for it in scenes.get("items", []) if it.get("kind") in ("mcq", "subjective")
    ]
    for q in entries:
        if q.get("skip_source_check"):
            continue
        lookup_id = q.get("source_question_id") or q["id"]
        ref = by_id.get(lookup_id)
        if not ref:
            raise ValueError(f"Question ID not found in source chapter JSON: {lookup_id}")
        ref_opt = (ref.get("answer") or {}).get("correct_option")
        if (q.get("is_mcq") or q.get("kind") == "mcq") and ref_opt is not None and ref_opt != q.get("correct_option"):
            raise ValueError(f"Correct option mismatch vs source JSON for {q['id']}: {q.get('correct_option')} != {ref_opt}")
        for src in q.get("sources", []):
            if src["source_id"] not in all_ref_sources:
                raise ValueError(f"Source provenance {src['source_id']} missing in {chapter_path.name} for {q['id']}")


def collect_clip_narration_keys(clip_spec: dict) -> list[tuple[str, str | None]]:
    """Return all (narration_key, fallback_text) tuples required by a planned clip."""
    kind = clip_spec["kind"]
    payload = clip_spec["payload"]
    cid = clip_spec["clip_id"]
    keys: list[tuple[str, str | None]] = []
    if kind == "intro":
        keys.append((payload.get("narration_key", "intro"), payload.get("narration")))
    elif kind == "section":
        keys.append((payload.get("narration_key", f"{cid}.narration"), payload.get("narration")))
    elif kind == "mcq":
        keys.append((payload["prompt"].get("narration_key", f"{cid}.prompt"), payload["prompt"].get("narration")))
        keys.append((payload["reveal"].get("narration_key", f"{cid}.reveal"), payload["reveal"].get("narration")))
        for b_idx, beat in enumerate(payload.get("solution_beats", [])):
            keys.append((beat.get("narration_key", f"{cid}.beat.{b_idx}"), beat.get("narration")))
    elif kind in ("subjective", "concept"):
        prompt_obj = payload.get("prompt") or {}
        has_prompt_narr = bool(prompt_obj.get("narration_key") or prompt_obj.get("narration"))
        auto_skip = bool(payload.get("skip_prompt_card")) or payload.get("layout") in ("single_page_exercise", "cinematic")
        if not (kind == "concept" and auto_skip and not has_prompt_narr):
            keys.append((prompt_obj.get("narration_key", f"{cid}.prompt"), prompt_obj.get("narration")))
        beat_list = payload.get("solution_beats") or payload.get("explanation_beats", [])
        for b_idx, beat in enumerate(beat_list):
            keys.append((beat.get("narration_key", f"{cid}.beat.{b_idx}"), beat.get("narration")))
    elif kind == "outro":
        keys.append((payload.get("narration_key", "outro"), payload.get("narration")))
    else:
        raise ValueError(f"Unsupported clip kind: {kind}")
    return keys


def collect_scene_image_assets(obj, scenes_dir: Path, asset_map: dict[str, Path] | None = None, mutate_urls: bool = False):
    """Recursively validate local image asset paths ('src') and optionally assign /asset?id=... URLs."""
    if isinstance(obj, list):
        for item in obj:
            collect_scene_image_assets(item, scenes_dir, asset_map, mutate_urls)
        return
    if not isinstance(obj, dict):
        return
    kind = obj.get("kind")
    if kind == "image_diagram" or (isinstance(obj.get("src"), str) and (kind in (None, "image", "image_diagram") or "image" in obj)):
        src = obj.get("src")
        if src and not src.startswith(("http://", "https://", "data:", "/asset")):
            resolved = (scenes_dir / src).resolve()
            if not resolved.exists():
                raise FileNotFoundError(f"Referenced diagram image not found: {resolved} (from src={src!r})")
            if asset_map is not None:
                aid = sha256_bytes(str(resolved).encode("utf-8"))[:16]
                asset_map[aid] = resolved
                if mutate_urls:
                    obj["_asset_url"] = f"/asset?id={aid}"
    if isinstance(obj.get("image"), str) and not obj["image"].startswith(("http://", "https://", "data:", "/asset")):
        src = obj["image"]
        resolved = (scenes_dir / src).resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Referenced option/figure image not found: {resolved} (from image={src!r})")
        if asset_map is not None:
            aid = sha256_bytes(str(resolved).encode("utf-8"))[:16]
            asset_map[aid] = resolved
            if mutate_urls:
                obj["_image_url"] = f"/asset?id={aid}"
    for v in obj.values():
        if isinstance(v, (dict, list)):
            collect_scene_image_assets(v, scenes_dir, asset_map, mutate_urls)


def validate_project(
    scenes_path: Path,
    narration_path: Path,
    draft_720p: bool = False,
    theme_preset: str | None = None,
) -> dict:
    """Fail-closed validation of scenes.json + narration.<lang>.json without TTS or rendering."""
    scenes_path = scenes_path.resolve()
    narration_path = narration_path.resolve()
    scenes = load_json(scenes_path)
    narration = load_json(narration_path)
    validate_narration(narration)
    verify_source_chapter(scenes, scenes_path)
    resolved_theme = resolve_project_theme(scenes.get("subject", "Mathematics"), scenes, theme_preset)
    collect_scene_image_assets(scenes, scenes_path.parent)

    planned = plan_clips(scenes)
    used_keys: list[str] = []
    source_ids: list[str] = []
    source_owners: dict[str, str] = {}
    question_count = 0
    raw_segments = narration.get("segments", {})
    for clip_spec in planned:
        if clip_spec["kind"] in ("mcq", "subjective"):
            question_count += 1
            owner_key = clip_spec["payload"].get("source_question_id") or clip_spec["clip_id"]
            seen_in_clip: set[str] = set()
            for s in clip_spec.get("sources", []):
                if "source_id" in s:
                    sid = s["source_id"]
                    if sid in seen_in_clip:
                        raise ValueError(f"Duplicate source_id {sid!r} within clip {clip_spec['clip_id']}")
                    seen_in_clip.add(sid)
                    prev_owner = source_owners.get(sid)
                    if prev_owner is not None and prev_owner != owner_key:
                        raise ValueError("Duplicate source_id found across clips in scenes.json")
                    source_owners[sid] = owner_key
                    source_ids.append(sid)
        for key, fallback in collect_clip_narration_keys(clip_spec):
            seg = resolve_narration_segment(narration, key, fallback)
            if not seg["text"]:
                raise ValueError(f"Empty narration text for key '{key}'")
            raw_entry = raw_segments.get(key)
            raw_txt = raw_entry["text"] if isinstance(raw_entry, dict) else (raw_entry or "")
            for bad_ch in ("\u2014", "\u2013", "\u2026"):
                if bad_ch in raw_txt:
                    raise ValueError(f"Disallowed Unicode dash/ellipsis {bad_ch!r} in narration segment '{key}'")
            used_keys.append(key)

    width = 1280 if draft_720p else int(scenes.get("width", 1280))
    height = 720 if draft_720p else int(scenes.get("height", 720))
    return {
        "status": "ok",
        "scenes_file": str(scenes_path),
        "narration_file": str(narration_path),
        "language": narration["language"],
        "clip_count": len(planned),
        "question_count": question_count,
        "source_occurrences": len(source_owners),
        "narration_segments_verified": len(used_keys),
        "resolution": f"{width}x{height}",
        "fps": int(scenes.get("fps", 30)),
        "theme_preset": resolved_theme.get("preset", "blackboard"),
    }


def plan_clips(scenes: dict) -> list[dict]:
    """Expand scenes.json into ordered standalone clip specs (intro, sections, questions/concepts, outro)."""
    clips: list[dict] = []
    order = 0

    def add(clip_id: str, kind: str, title: str, payload: dict, extra: dict | None = None):
        nonlocal order
        slug = f"{order:02d}_{slugify(clip_id)}"
        clips.append({
            "order": order,
            "clip_id": clip_id,
            "filename": f"{slug}.mp4",
            "kind": kind,
            "title": title,
            "payload": payload,
            **(extra or {}),
        })
        order += 1

    if scenes.get("intro"):
        intro = scenes["intro"]
        add(intro.get("clip_id", "intro"), "intro", intro.get("title", "Introduction"), intro)

    # Support explicit ordered 'items' (for mixed PYQ sections + textbook concepts) OR classic 'questions' list
    if scenes.get("items"):
        for item in scenes["items"]:
            kind = item["kind"]
            cid = item.get("id") or item.get("clip_id") or f"{kind}_{order}"
            title = item.get("title") or item.get("number_label") or cid
            sources = item.get("sources", [])
            add(cid, kind, title, item, {
                "marks": item.get("marks"),
                "years": sorted({s["year"] for s in sources if "year" in s}),
                "sources": sources,
            })
    else:
        for q in scenes.get("questions", []):
            kind = q.get("kind") or ("mcq" if q.get("is_mcq", True) else "subjective")
            sources = q.get("sources", [])
            title = f"{q.get('number_label', q['id'])} — {q['prompt'].get('question_line', q['id'])[:60]}"
            add(q["id"], kind, title, q, {
                "marks": q.get("marks"),
                "years": sorted({s["year"] for s in sources if "year" in s}),
                "sources": sources,
            })

    if scenes.get("outro"):
        outro = scenes["outro"]
        add(outro.get("clip_id", "outro"), "outro", outro.get("title", "Summary & Recap"), outro)

    return clips


DEFAULT_TTS_RETRY_WAIT = 5.0
DEFAULT_TTS_WORKERS = 10


def _tts_cache_key(text: str, voice: str, rate: str, pitch: str) -> str:
    return sha256_bytes(json.dumps(
        {"text": text, "voice": voice, "rate": rate, "pitch": pitch, "v": 2}, sort_keys=True,
    ).encode())


def _get_cached_tts(cache_dir: Path, key: str) -> dict | None:
    mp3_path = cache_dir / f"{key}.mp3"
    meta_path = cache_dir / f"{key}.json"
    if not (mp3_path.exists() and meta_path.exists()):
        return None
    cached = load_json(meta_path)
    size = mp3_path.stat().st_size
    if size <= 0:
        return None
    if cached.get("size") == size and cached.get("duration"):
        return {**cached, "path": mp3_path}
    if cached.get("sha256") == sha256_bytes(mp3_path.read_bytes()):
        return {**cached, "size": size, "path": mp3_path}
    return None


def _analyze_mp3_duration(mp3_path: Path) -> float:
    samples = decode_mp3_mono_float(mp3_path)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak > 1e-4:
        active = np.where(np.abs(samples) > peak * 0.012)[0]
        if len(active):
            end_idx = min(len(samples), int(active[-1]) + int(0.09 * SAMPLE_RATE))
            return end_idx / SAMPLE_RATE
    return len(samples) / SAMPLE_RATE


async def synthesize_clip(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    cache_dir: Path,
    *,
    retry_wait: float = DEFAULT_TTS_RETRY_WAIT,
    connector: aiohttp.BaseConnector | None = None,
    cooldown_state: dict | None = None,
) -> dict:
    key = _tts_cache_key(text, voice, rate, pitch)
    cached = _get_cached_tts(cache_dir, key)
    if cached is not None:
        return cached

    cache_dir.mkdir(parents=True, exist_ok=True)
    mp3_path = cache_dir / f"{key}.mp3"
    meta_path = cache_dir / f"{key}.json"
    base_wait = max(1.0, float(retry_wait))
    last_err = None

    for attempt in range(10):
        if cooldown_state is not None:
            delay = cooldown_state.get("until", 0.0) - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)

        tmp_mp3 = cache_dir / f"{key}.{os.getpid()}.{attempt}.{random.randint(1000, 9999)}.tmp.mp3"
        try:
            comm = edge_tts.Communicate(
                text,
                voice,
                rate=rate,
                pitch=pitch,
                connector=connector,
                connect_timeout=15,
                receive_timeout=45,
                max_retries=1,
                retry_delay=base_wait,
            )
            await asyncio.wait_for(comm.save(str(tmp_mp3)), timeout=50.0)
            if not tmp_mp3.exists() or tmp_mp3.stat().st_size == 0:
                raise RuntimeError("Empty audio response from Edge TTS")
            tmp_mp3.replace(mp3_path)
            trim_dur = await asyncio.to_thread(_analyze_mp3_duration, mp3_path)
            raw_bytes = mp3_path.read_bytes()
            info = {
                "sha256": sha256_bytes(raw_bytes),
                "size": len(raw_bytes),
                "voice": voice,
                "rate": rate,
                "pitch": pitch,
                "duration": round(trim_dur, 3),
            }
            save_json(meta_path, info)
            print(f"    TTS OK ({trim_dur:.2f}s): {text[:52]}...", flush=True)
            return {**info, "path": mp3_path}
        except Exception as err:
            tmp_mp3.unlink(missing_ok=True)
            last_err = err
            wait_s = min(20.0, base_wait + 2.5 * attempt) + random.uniform(0.0, 0.75)
            if cooldown_state is not None:
                cooldown_state["until"] = max(cooldown_state.get("until", 0.0), time.monotonic() + min(wait_s, base_wait))
            print(f"    TTS retry {attempt+1} ({type(err).__name__}, wait {wait_s:.1f}s): {text[:42]}...", flush=True)
            await asyncio.sleep(wait_s)
    raise RuntimeError(f"Edge TTS failed after retries: {last_err}")


async def prewarm_tts_batch(
    pending_specs: list[tuple[dict, Path, str]],
    narration: dict,
    cache_dir: Path,
    tts_workers: int = DEFAULT_TTS_WORKERS,
    retry_wait: float = DEFAULT_TTS_RETRY_WAIT,
):
    """Deduplicate and concurrently pre-synthesize uncached TTS segments with a shared keep-alive connector."""
    unique_jobs: dict[str, dict] = {}
    cached_hits = 0
    for clip_spec, _, _ in pending_specs:
        for key, fallback in collect_clip_narration_keys(clip_spec):
            seg = resolve_narration_segment(narration, key, fallback)
            ckey = _tts_cache_key(seg["text"], seg["voice"], seg["rate"], seg["pitch"])
            if ckey in unique_jobs:
                continue
            if _get_cached_tts(cache_dir, ckey) is not None:
                cached_hits += 1
                continue
            unique_jobs[ckey] = seg

    if not unique_jobs:
        if cached_hits:
            print(f"[TTS] All {cached_hits} narration segments already cached.", flush=True)
        return

    concurrency = max(1, min(int(tts_workers), len(unique_jobs)))
    t0 = time.perf_counter()
    print(
        f"[TTS] Pre-synthesizing {len(unique_jobs)} uncached segment(s) "
        f"({cached_hits} cached) with {concurrency} concurrent worker(s), retry wait {retry_wait:.1f}s...",
        flush=True,
    )
    sem = asyncio.Semaphore(concurrency)
    cooldown_state = {"until": 0.0}
    connector = aiohttp.TCPConnector(limit=concurrency, ttl_dns_cache=300, enable_cleanup_closed=True)
    try:
        async def run_one(idx: int, seg: dict):
            async with sem:
                if idx < concurrency and idx > 0:
                    await asyncio.sleep(0.12 * idx)
                await synthesize_clip(
                    seg["text"], seg["voice"], seg["rate"], seg["pitch"], cache_dir,
                    retry_wait=retry_wait, connector=connector, cooldown_state=cooldown_state,
                )

        await asyncio.gather(*(run_one(i, seg) for i, seg in enumerate(unique_jobs.values())))
    finally:
        await connector.close()
    print(f"[TTS] Completed {len(unique_jobs)} segment(s) in {time.perf_counter() - t0:.1f}s.", flush=True)


def synth_tick(freq=920.0) -> np.ndarray:
    dur = 0.065
    t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False, dtype=np.float32)
    env = np.exp(-t * 68.0) * np.minimum(1.0, t / 0.002)
    sig = 0.7 * np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 2.02 * t)
    return (sig * env * 0.16).astype(np.float32)


def synth_chime() -> np.ndarray:
    dur = 0.72
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    notes = [(523.25, 0.00), (659.25, 0.055), (783.99, 0.11), (1046.50, 0.17)]
    for freq, start in notes:
        s0 = int(start * SAMPLE_RATE)
        m = n - s0
        t = np.linspace(0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        env = np.exp(-t * 5.2) * np.minimum(1.0, t / 0.006)
        tone = 0.75 * np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * freq * 2.0 * t)
        out[s0:] += tone * env * 0.075
    return out


def synth_whoosh() -> np.ndarray:
    dur = 0.28
    n = int(SAMPLE_RATE * dur)
    rng = np.random.default_rng(42)
    noise = rng.standard_normal(n).astype(np.float32)
    kernel = np.hanning(31).astype(np.float32)
    kernel /= kernel.sum()
    soft = np.convolve(noise, kernel, mode="same")
    t = np.linspace(0, 1, n, endpoint=False, dtype=np.float32)
    env = np.sin(np.pi * t) ** 1.6
    return (soft * env * 0.065).astype(np.float32)


def synth_ambient_pad(total_seconds: float, speech_mask: np.ndarray, base_db: float = -31.0) -> np.ndarray:
    n = int(math.ceil(total_seconds * SAMPLE_RATE))
    t = np.linspace(0, n / SAMPLE_RATE, n, endpoint=False, dtype=np.float32)
    lfo1 = 0.75 + 0.25 * np.sin(2 * np.pi * 0.08 * t)
    lfo2 = 0.75 + 0.25 * np.sin(2 * np.pi * 0.11 * t + 1.4)
    left = (
        0.42 * np.sin(2 * np.pi * 130.81 * t) * lfo1
        + 0.26 * np.sin(2 * np.pi * 196.00 * t) * lfo2
        + 0.16 * np.sin(2 * np.pi * 293.66 * t) * lfo1
        + 0.12 * np.sin(2 * np.pi * 329.63 * t) * lfo2
    )
    right = (
        0.42 * np.sin(2 * np.pi * 131.05 * t + 0.4) * lfo2
        + 0.26 * np.sin(2 * np.pi * 196.20 * t + 0.8) * lfo1
        + 0.16 * np.sin(2 * np.pi * 293.90 * t + 0.2) * lfo2
        + 0.12 * np.sin(2 * np.pi * 329.35 * t + 1.1) * lfo1
    )
    stereo = np.stack([left, right], axis=1).astype(np.float32)
    base_gain = 10.0 ** (base_db / 20.0)
    lift_gain = 10.0 ** ((base_db + 6.5) / 20.0)
    env = np.where(speech_mask[:n] > 0.5, base_gain, lift_gain).astype(np.float32)
    win = int(0.25 * SAMPLE_RATE)
    if win > 1:
        k = np.ones(win, dtype=np.float32) / win
        env = np.convolve(env, k, mode="same")
    fi = min(n, int(0.35 * SAMPLE_RATE))
    fo = min(n, int(0.40 * SAMPLE_RATE))
    env[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    env[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
    stereo *= env[:, None]
    return stereo


def mix_audio_master(total_duration: float, timeline_events: list, voice_profile: dict, work_dir: Path) -> tuple[Path, dict]:
    total_samples = int(math.ceil(total_duration * SAMPLE_RATE))
    speech_track = np.zeros(total_samples, dtype=np.float32)
    sfx_track = np.zeros(total_samples, dtype=np.float32)
    speech_mask = np.zeros(total_samples, dtype=np.float32)
    sfx_enabled = voice_profile.get("sfx_enabled", True)

    chime_wave = synth_chime()
    whoosh_wave = synth_whoosh()

    for t_sec, kind, payload in timeline_events:
        pos = max(0, int(round(t_sec * SAMPLE_RATE)))
        if kind == "speech":
            samples = decode_mp3_mono_float(payload["path"])
            keep = min(len(samples), int(round(payload["duration"] * SAMPLE_RATE)))
            samples = samples[:keep]
            fade = min(len(samples), int(0.015 * SAMPLE_RATE))
            if fade > 0:
                samples[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
            end = min(total_samples, pos + len(samples))
            speech_track[pos:end] += samples[:end - pos]
            speech_mask[pos:end] = 1.0
        elif sfx_enabled and kind == "tick":
            w = synth_tick(payload)
            end = min(total_samples, pos + len(w))
            sfx_track[pos:end] += w[:end - pos]
        elif sfx_enabled and kind == "chime":
            end = min(total_samples, pos + len(chime_wave))
            sfx_track[pos:end] += chime_wave[:end - pos]
        elif sfx_enabled and kind == "whoosh":
            end = min(total_samples, pos + len(whoosh_wave))
            sfx_track[pos:end] += whoosh_wave[:end - pos]

    sp_rms = float(np.sqrt(np.mean(speech_track[speech_mask > 0.5] ** 2))) if np.any(speech_mask > 0.5) else 0.1
    if sp_rms > 1e-5:
        speech_track *= (0.14 / sp_rms)

    ambient_db = voice_profile.get("ambient_db", -31.0)
    if ambient_db is not None and ambient_db > -60:
        stereo = synth_ambient_pad(total_duration, speech_mask, base_db=ambient_db)
    else:
        stereo = np.zeros((total_samples, 2), dtype=np.float32)

    stereo[:, 0] += speech_track + sfx_track
    stereo[:, 1] += speech_track + sfx_track
    peak = float(np.max(np.abs(stereo)))
    if peak > 0.92:
        stereo *= (0.92 / peak)

    raw_wav = work_dir / "_raw_mix.wav"
    master_wav = work_dir / "_master_audio.wav"
    pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm16.tobytes())

    target_lufs = voice_profile.get("target_lufs", -16.0)
    target_tp = voice_profile.get("true_peak_dbtp", -1.5)
    m = measure_loudness(raw_wav)
    run_ffmpeg(
        "-y", "-i", raw_wav,
        "-af", (
            f"highpass=f=60,lowpass=f=17000,"
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA=7:measured_I={m['input_i']}:"
            f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
            f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true"
        ),
        "-ar", SAMPLE_RATE, "-ac", 2, "-c:a", "pcm_s16le", master_wav,
    )
    final_loud = measure_loudness(master_wav)
    raw_wav.unlink(missing_ok=True)
    return master_wav, {
        "integrated_lufs": float(final_loud["input_i"]),
        "true_peak_dbtp": float(final_loud["input_tp"]),
        "sample_rate_hz": SAMPLE_RATE,
    }


async def build_single_clip_timeline(
    clip_spec: dict,
    scenes: dict,
    narration: dict,
    cache_dir: Path,
    work_dir: Path,
    width: int,
    height: int,
    fps: int,
    theme_preset: str | None = None,
) -> tuple[dict, Path]:
    kind = clip_spec["kind"]
    payload = clip_spec["payload"]
    cid = clip_spec["clip_id"]
    timeline_events = []
    cursor = 0.0

    async def tts(key: str, fallback: str | None = None):
        seg = resolve_narration_segment(narration, key, fallback)
        info = await synthesize_clip(seg["text"], seg["voice"], seg["rate"], seg["pitch"], cache_dir)
        return info, seg

    if kind == "intro":
        key = payload.get("narration_key", "intro")
        clip, seg = await tts(key, payload.get("narration"))
        timeline_events.append((0.30, "speech", clip))
        end = 0.30 + clip["duration"] + (seg["pause_after_s"] if seg["pause_after_s"] is not None else 0.45)
        scene_obj = {"kind": "intro", "start": 0.0, "end": round(end, 3), "data": payload}
        cursor = end

    elif kind == "section":
        key = payload.get("narration_key", f"{cid}.narration")
        clip, seg = await tts(key, payload.get("narration"))
        timeline_events.append((0.05, "whoosh", None))
        timeline_events.append((0.25, "speech", clip))
        end = 0.25 + clip["duration"] + (seg["pause_after_s"] if seg["pause_after_s"] is not None else 0.40)
        scene_obj = {"kind": "section", "start": 0.0, "end": round(end, 3), "data": payload}
        cursor = end

    elif kind == "mcq":
        timeline_events.append((0.02, "whoosh", None))
        # Prompt
        p_key = payload["prompt"].get("narration_key", f"{cid}.prompt")
        prompt_clip, p_seg = await tts(p_key, payload["prompt"].get("narration"))
        prompt_start = cursor
        timeline_events.append((cursor + 0.25, "speech", prompt_clip))
        prompt_end = cursor + 0.25 + prompt_clip["duration"] + (p_seg["pause_after_s"] if p_seg["pause_after_s"] is not None else 0.18)
        cursor = prompt_end

        # Think (exact 3.0s)
        think_start = cursor
        think_dur = float(payload.get("think_seconds", 3.0))
        for sec in range(int(think_dur)):
            timeline_events.append((think_start + sec + 0.02, "tick", 900.0 + sec * 90.0))
        think_end = think_start + think_dur
        cursor = think_end

        # Reveal
        r_key = payload["reveal"].get("narration_key", f"{cid}.reveal")
        reveal_clip, r_seg = await tts(r_key, payload["reveal"].get("narration"))
        reveal_start = cursor
        timeline_events.append((reveal_start, "chime", None))
        timeline_events.append((reveal_start + 0.18, "speech", reveal_clip))
        reveal_end = reveal_start + 0.18 + reveal_clip["duration"] + (r_seg["pause_after_s"] if r_seg["pause_after_s"] is not None else 0.28)
        cursor = reveal_end

        # Proof & Visual beats
        proof_start = cursor
        timeline_events.append((max(0.0, proof_start - 0.06), "whoosh", None))
        beats_resolved = []
        for b_idx, beat in enumerate(payload.get("solution_beats", [])):
            b_key = beat.get("narration_key", f"{cid}.beat.{b_idx}")
            b_clip, b_seg = await tts(b_key, beat.get("narration"))
            b_start = cursor
            lead = 0.26 if b_idx == 0 else 0.14
            timeline_events.append((b_start + lead, "speech", b_clip))
            default_tail = 0.45 if b_idx == len(payload["solution_beats"]) - 1 else 0.18
            tail = b_seg["pause_after_s"] if b_seg["pause_after_s"] is not None else default_tail
            b_end = b_start + lead + b_clip["duration"] + tail
            beats_resolved.append({**beat, "start": round(b_start, 3), "end": round(b_end, 3)})
            cursor = b_end

        scene_obj = {
            "kind": "mcq",
            "id": cid,
            "start": 0.0,
            "end": round(cursor, 3),
            "prompt_start": round(prompt_start, 3),
            "prompt_end": round(prompt_end, 3),
            "think_start": round(think_start, 3),
            "think_end": round(think_end, 3),
            "reveal_start": round(reveal_start, 3),
            "reveal_end": round(reveal_end, 3),
            "proof_start": round(proof_start, 3),
            "proof_end": round(cursor, 3),
            "data": payload,
            "beats": beats_resolved,
        }

    elif kind in ("subjective", "concept"):
        timeline_events.append((0.02, "whoosh", None))
        prompt_obj = payload.get("prompt") or {}
        has_prompt_narr = bool(prompt_obj.get("narration_key") or prompt_obj.get("narration"))
        auto_skip = bool(payload.get("skip_prompt_card")) or payload.get("layout") in ("single_page_exercise", "cinematic")
        skip_prompt = (kind == "concept" and auto_skip and not has_prompt_narr)
        if skip_prompt:
            prompt_start = 0.0
            prompt_end = 0.0
            proof_start = 0.0
        else:
            p_key = prompt_obj.get("narration_key", f"{cid}.prompt")
            prompt_clip, p_seg = await tts(p_key, prompt_obj.get("narration"))
            prompt_start = cursor
            timeline_events.append((cursor + 0.25, "speech", prompt_clip))
            prompt_end = cursor + 0.25 + prompt_clip["duration"] + (p_seg["pause_after_s"] if p_seg["pause_after_s"] is not None else 0.35)
            cursor = prompt_end
            proof_start = cursor
            timeline_events.append((max(0.0, proof_start - 0.06), "whoosh", None))

        beats_resolved = []
        beat_list = payload.get("solution_beats") or payload.get("explanation_beats", [])
        for b_idx, beat in enumerate(beat_list):
            b_key = beat.get("narration_key", f"{cid}.beat.{b_idx}")
            b_clip, b_seg = await tts(b_key, beat.get("narration"))
            b_start = cursor
            lead = 0.20 if (skip_prompt and b_idx == 0) else (0.26 if b_idx == 0 else 0.14)
            if beat.get("sfx") == "chime" or (kind == "concept" and beat.get("is_trick")):
                timeline_events.append((b_start + 0.04, "chime", None))
            timeline_events.append((b_start + lead, "speech", b_clip))
            default_tail = 0.50 if b_idx == len(beat_list) - 1 else 0.18
            tail = b_seg["pause_after_s"] if b_seg["pause_after_s"] is not None else default_tail
            b_end = b_start + lead + b_clip["duration"] + tail
            beats_resolved.append({**beat, "start": round(b_start, 3), "end": round(b_end, 3)})
            cursor = b_end

        scene_obj = {
            "kind": kind,
            "id": cid,
            "start": 0.0,
            "end": round(cursor, 3),
            "skip_prompt_card": skip_prompt or auto_skip,
            "prompt_start": round(prompt_start, 3),
            "prompt_end": round(prompt_end, 3),
            "proof_start": round(proof_start, 3),
            "proof_end": round(cursor, 3),
            "data": payload,
            "beats": beats_resolved,
        }

    elif kind == "outro":
        timeline_events.append((0.02, "whoosh", None))
        key = payload.get("narration_key", "outro")
        clip, seg = await tts(key, payload.get("narration"))
        timeline_events.append((0.25, "speech", clip))
        end = 0.25 + clip["duration"] + (seg["pause_after_s"] if seg["pause_after_s"] is not None else 0.85)
        scene_obj = {"kind": "outro", "start": 0.0, "end": round(end, 3), "data": payload}
        cursor = end

    else:
        raise ValueError(f"Unsupported clip kind: {kind}")

    total_duration = round(cursor, 3)
    master_wav, audio_info = await asyncio.to_thread(
        mix_audio_master, total_duration, timeline_events, narration["voice_profile"], work_dir,
    )
    subject = scenes.get("subject", "Mathematics")
    theme = resolve_project_theme(subject, scenes, theme_preset)

    resolved = {
        "fps": fps,
        "width": width,
        "height": height,
        "logical_width": 1920,
        "logical_height": 1080,
        "subject": subject,
        "mode": scenes.get("mode", "pyq"),
        "theme": theme,
        "total_duration": total_duration,
        "total_frames": int(math.ceil(total_duration * fps)),
        "audio_master": audio_info,
        "scenes": [scene_obj],
    }
    return resolved, master_wav


RENDERER_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>CBSE Track A Reusable Video Engine</title>
<style>
  html, body { margin: 0; padding: 0; background: #050812; overflow: hidden; }
  canvas { display: block; }
</style>
</head>
<body>
<canvas id="stage"></canvas>
<script>
const TIMELINE = __TIMELINE_JSON__;
const W = TIMELINE.logical_width || 1920, H = TIMELINE.logical_height || 1080;
const OUT_W = TIMELINE.width, OUT_H = TIMELINE.height, FPS = TIMELINE.fps;
const canvas = document.getElementById("stage");
canvas.width = OUT_W; canvas.height = OUT_H;
canvas.style.width = OUT_W + "px"; canvas.style.height = OUT_H + "px";
const ctx = canvas.getContext("2d", { alpha: false });
const THEME = TIMELINE.theme || {};
const IS_BLACKBOARD = THEME.preset === "blackboard";

const C = {
  bg0: THEME.bg0 || (IS_BLACKBOARD ? "#000000" : "#0B1328"),
  bg1: THEME.bg1 || (IS_BLACKBOARD ? "#000000" : "#050914"),
  panel: THEME.panel || (IS_BLACKBOARD ? "rgba(6, 6, 9, 0.94)" : "rgba(17, 27, 50, 0.84)"),
  panelSoft: THEME.panelSoft || (IS_BLACKBOARD ? "rgba(12, 12, 16, 0.90)" : "rgba(15, 23, 42, 0.70)"),
  panelActive: THEME.panelActive || (IS_BLACKBOARD ? "rgba(14, 14, 20, 0.97)" : "rgba(23, 37, 68, 0.94)"),
  panelMuted: THEME.panelMuted || (IS_BLACKBOARD ? "rgba(6, 6, 9, 0.88)" : "rgba(15, 24, 46, 0.68)"),
  panelDeep: THEME.panelDeep || (IS_BLACKBOARD ? "rgba(8, 8, 12, 0.96)" : "rgba(15, 25, 48, 0.90)"),
  panelInline: THEME.panelInline || (IS_BLACKBOARD ? "rgba(5, 5, 8, 0.94)" : "rgba(11, 19, 40, 0.88)"),
  panelSolid: THEME.panelSolid || (IS_BLACKBOARD ? "#060609" : "#0F1D3A"),
  rowEven: IS_BLACKBOARD ? "rgba(10, 10, 14, 0.88)" : "rgba(15, 23, 42, 0.72)",
  rowOdd: IS_BLACKBOARD ? "rgba(5, 5, 8, 0.74)" : "rgba(15, 23, 42, 0.44)",
  border: THEME.border || (IS_BLACKBOARD ? "rgba(255, 255, 255, 0.22)" : "rgba(148, 163, 184, 0.22)"),
  white: THEME.white || (IS_BLACKBOARD ? "#FFFFFF" : "#F8FAFC"),
  muted: THEME.muted || (IS_BLACKBOARD ? "#D4D4D8" : "#94A3B8"),
  dim: THEME.dim || (IS_BLACKBOARD ? "#A1A1AA" : "#64748B"),
  textSecondary: THEME.textSecondary || (IS_BLACKBOARD ? "#67E8F9" : "#CBD5E1"),
  textWarm: THEME.textWarm || (IS_BLACKBOARD ? "#FFE44D" : "#FDE68A"),
  teal: THEME.primary || (IS_BLACKBOARD ? "#22F3FF" : "#2DD4BF"),
  tealGlow: THEME.primaryGlow || (IS_BLACKBOARD ? "rgba(34, 243, 255, 0.16)" : "rgba(45, 212, 191, 0.22)"),
  emerald: THEME.emerald || (IS_BLACKBOARD ? "#39FF88" : "#34D399"),
  emeraldBg: THEME.emeraldBg || (IS_BLACKBOARD ? "rgba(57, 255, 136, 0.14)" : "rgba(16, 185, 129, 0.16)"),
  gold: THEME.secondary || (IS_BLACKBOARD ? "#FFE44D" : "#FBBF24"),
  goldBg: THEME.secondaryBg || (IS_BLACKBOARD ? "rgba(255, 228, 77, 0.12)" : "rgba(251, 191, 36, 0.13)"),
  coral: THEME.coral || (IS_BLACKBOARD ? "#FF5E8E" : "#FB7185"),
  coralBg: THEME.coralBg || (IS_BLACKBOARD ? "rgba(255, 94, 142, 0.15)" : "rgba(251, 113, 133, 0.15)"),
  indigo: THEME.accent2 || (IS_BLACKBOARD ? "#C084FC" : "#818CF8"),
  neonPalette: IS_BLACKBOARD ? ["#22F3FF", "#FFE44D", "#39FF88", "#F0ABFC", "#FF85B3", "#7DD3FC"] : null,
};
document.documentElement.style.background = C.bg1;
document.body.style.background = C.bg1;

const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const prog = (t, t0, dur) => clamp((t - t0) / Math.max(0.001, dur));
const easeOutCubic = x => 1 - Math.pow(1 - clamp(x), 3);
const easeOutExpo = x => (x >= 1 ? 1 : 1 - Math.pow(2, -10 * clamp(x)));
const easeOutBack = x => {
  const c1 = 1.70158, c3 = c1 + 1, u = clamp(x);
  return 1 + c3 * Math.pow(u - 1, 3) + c1 * Math.pow(u - 1, 2);
};
const easeInOutQuart = x => {
  const u = clamp(x);
  return u < 0.5 ? 8 * u * u * u * u : 1 - Math.pow(-2 * u + 2, 4) / 2;
};

function roundRectPath(x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

function drawCard(x, y, w, h, r, fill, stroke, lineWidth = 1.5, shadow = true) {
  ctx.save();
  if (shadow) {
    ctx.shadowColor = "rgba(0, 0, 0, 0.42)";
    ctx.shadowBlur = 28;
    ctx.shadowOffsetY = 10;
  }
  roundRectPath(x, y, w, h, r);
  ctx.fillStyle = fill;
  ctx.fill();
  ctx.restore();
  if (stroke) {
    roundRectPath(x, y, w, h, r);
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
  }
}

function drawPill(x, y, text, color, bg, font = '600 18px Consolas, monospace', padX = 18, h = 38) {
  ctx.save();
  ctx.font = font;
  const tw = ctx.measureText(text).width;
  const w = tw + padX * 2;
  roundRectPath(x, y, w, h, h / 2);
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.fillStyle = color;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText(text, x + padX, y + h / 2 + 1);
  ctx.restore();
  return w;
}

function drawBackground(t) {
  if (IS_BLACKBOARD) {
    ctx.fillStyle = C.bg1;
    ctx.fillRect(0, 0, W, H);
  } else {
    const g = ctx.createRadialGradient(W * 0.45, H * 0.35, 80, W * 0.5, H * 0.5, W * 0.78);
    g.addColorStop(0, C.bg0);
    g.addColorStop(1, C.bg1);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);

    const gx1 = W * (0.18 + 0.04 * Math.sin(t * 0.25));
    const gy1 = H * (0.20 + 0.05 * Math.cos(t * 0.20));
    const b1 = ctx.createRadialGradient(gx1, gy1, 10, gx1, gy1, 520);
    b1.addColorStop(0, "rgba(45, 212, 191, 0.10)");
    b1.addColorStop(1, "rgba(45, 212, 191, 0)");
    ctx.fillStyle = b1;
    ctx.fillRect(0, 0, W, H);

    const gx2 = W * (0.84 + 0.04 * Math.cos(t * 0.22));
    const gy2 = H * (0.78 + 0.05 * Math.sin(t * 0.18));
    const b2 = ctx.createRadialGradient(gx2, gy2, 10, gx2, gy2, 560);
    b2.addColorStop(0, "rgba(99, 102, 241, 0.11)");
    b2.addColorStop(1, "rgba(99, 102, 241, 0)");
    ctx.fillStyle = b2;
    ctx.fillRect(0, 0, W, H);

    const step = 48;
    const ox = (t * 8) % step, oy = (t * 5) % step;
    ctx.fillStyle = "rgba(148, 163, 184, 0.09)";
    for (let x = -step + ox; x < W + step; x += step) {
      for (let y = -step + oy; y < H + step; y += step) {
        ctx.fillRect(x, y, 2, 2);
      }
    }
  }

  const frac = clamp(t / TIMELINE.total_duration);
  ctx.fillStyle = IS_BLACKBOARD ? "rgba(255,255,255,0.10)" : "rgba(255,255,255,0.06)";
  ctx.fillRect(0, 0, W, 5);
  const pg = ctx.createLinearGradient(0, 0, W * frac, 0);
  pg.addColorStop(0, C.teal);
  pg.addColorStop(1, C.gold);
  ctx.fillStyle = pg;
  ctx.fillRect(0, 0, W * frac, 5);
}

function fitFontSize(text, maxWidth, weight, maxSize, minSize, family) {
  let sz = maxSize;
  while (sz > minSize) {
    ctx.font = `${weight} ${sz}px ${family}`;
    if (ctx.measureText(text).width <= maxWidth) return sz;
    sz -= 2;
  }
  return minSize;
}

function wrapLines(text, maxWidth, font) {
  ctx.save();
  ctx.font = font;
  const paragraphs = String(text || "").split(/\r?\n/);
  const lines = [];
  for (const para of paragraphs) {
    const words = para.split(/\s+/).filter(Boolean);
    if (!words.length) {
      if (paragraphs.length > 1) lines.push("");
      continue;
    }
    let cur = "";
    for (const w of words) {
      const test = cur ? cur + " " + w : w;
      if (ctx.measureText(test).width <= maxWidth || !cur) {
        cur = test;
      } else {
        lines.push(cur);
        cur = w;
      }
    }
    if (cur) lines.push(cur);
  }
  ctx.restore();
  return lines.length ? lines : [""];
}

function drawWrappedText(text, x, cy, maxWidth, lineHeight, font, color, align = "left") {
  const lines = wrapLines(text, maxWidth, font);
  ctx.save();
  ctx.font = font;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.textBaseline = "middle";
  const startY = cy - ((lines.length - 1) * lineHeight) / 2;
  lines.forEach((line, idx) => ctx.fillText(line, x, startY + idx * lineHeight));
  ctx.restore();
  return lines.length;
}

function parseMatrixRow(rowStr) {
  const s = String(rowStr || "").trim();
  if (!s) return null;
  if (s.includes(",")) {
    const parts = s.split(",").map(p => p.trim()).filter(Boolean);
    return parts.length ? parts : null;
  }
  if (/\s{2,}/.test(s)) {
    const parts = s.split(/\s{2,}/).map(p => p.trim()).filter(Boolean);
    return parts.length ? parts : null;
  }
  const raw = s.split(/\s+/).filter(Boolean);
  if (!raw.length) return null;
  const fnSet = new Set(["sin", "cos", "tan", "cot", "sec", "csc", "cosec", "log", "ln", "-sin", "-cos", "-tan", "-cot", "-sec", "-csc", "-cosec", "-log", "-ln"]);
  const merged = [];
  for (let i = 0; i < raw.length; i++) {
    const tok = raw[i];
    if ((tok === "+" || tok === "-") && merged.length > 0 && i + 1 < raw.length) {
      merged[merged.length - 1] = merged[merged.length - 1] + " " + tok + " " + raw[i + 1];
      i++;
    } else if (fnSet.has(tok) && i + 1 < raw.length) {
      merged.push(tok + " " + raw[i + 1]);
      i++;
    } else {
      merged.push(tok);
    }
  }
  return merged.length ? merged : null;
}

function tryParseMatrixInner(inner) {
  if (!inner || !inner.includes(";")) return null;
  if (/[=⇒⇔≠≤≥•:]/.test(inner)) return null;
  if (/\b(since|where|then|and|or|for|if|is|are|the)\b/i.test(inner)) return null;
  const rowStrs = inner.split(";").map(r => r.trim()).filter(Boolean);
  if (rowStrs.length < 2 || rowStrs.length > 6) return null;
  const rows = [];
  for (const rs of rowStrs) {
    const cells = parseMatrixRow(rs);
    if (!cells || cells.length < 1 || cells.length > 6) return null;
    rows.push(cells);
  }
  const cols = rows[0].length;
  if (!rows.every(r => r.length === cols)) return null;
  return rows;
}

function parseRichMathSegments(text) {
  const s = String(text || "");
  const out = [];
  let buf = "";
  const flush = () => { if (buf) { out.push({ kind: "text", text: buf }); buf = ""; } };
  const supRe = /^(?:⁻¹|⁻²|²|³|ᵀ|'|ⁿ|ᵏ)/;
  let i = 0;
  while (i < s.length) {
    const ch = s[i];
    if (ch === "[" || ch === "|") {
      const closeCh = ch === "[" ? "]" : "|";
      const end = s.indexOf(closeCh, i + 1);
      if (end > i + 1) {
        const inner = s.slice(i + 1, end);
        const rows = (ch === "[" && inner.includes("[")) ? null : tryParseMatrixInner(inner);
        if (rows) {
          flush();
          let sup = "";
          let nextIdx = end + 1;
          const rest = s.slice(nextIdx);
          const sm = rest.match(supRe);
          if (sm) { sup = sm[0]; nextIdx += sup.length; }
          out.push({ kind: "matrix", delim: ch, rows, sup, raw: s.slice(i, nextIdx), start: i, end: nextIdx, innerStart: i + 1, innerEnd: end });
          i = nextIdx;
          continue;
        }
      }
    }
    buf += ch;
    i++;
  }
  flush();
  return out;
}

function hasInlineMatrix(text) {
  return parseRichMathSegments(text).some(seg => seg.kind === "matrix");
}

function measureMatrixBox(mat, baseSize, maxHeight) {
  const nRows = mat.rows.length;
  const nCols = mat.rows[0].length;
  const maxCellByH = Math.floor((maxHeight - 14) / (nRows * 1.24));
  const cellSz = Math.max(13, Math.min(Math.round(baseSize * 0.86), maxCellByH));
  ctx.font = `600 ${cellSz}px "Cambria Math", Cambria, Georgia, serif`;
  const colWidths = Array(nCols).fill(0);
  for (let r = 0; r < nRows; r++) {
    for (let c = 0; c < nCols; c++) {
      const w = ctx.measureText(String(mat.rows[r][c])).width;
      if (w > colWidths[c]) colWidths[c] = w;
    }
  }
  const colGap = Math.max(14, Math.round(cellSz * 0.72));
  const padX = Math.max(10, Math.round(cellSz * 0.42));
  const hook = mat.delim === "[" ? Math.max(7, Math.round(cellSz * 0.34)) : 0;
  const rowH = Math.round(cellSz * 1.22);
  const padY = Math.max(5, Math.round(cellSz * 0.22));
  const matH = nRows * rowH + padY * 2;
  const innerW = colWidths.reduce((a, b) => a + b, 0) + colGap * Math.max(0, nCols - 1);
  const matW = innerW + padX * 2 + (mat.delim === "[" ? 8 : 6);
  let supW = 0;
  const supSz = Math.max(12, Math.round(cellSz * 0.78));
  if (mat.sup) {
    ctx.font = `700 ${supSz}px "Cambria Math", Cambria, Georgia, serif`;
    supW = ctx.measureText(mat.sup).width + 6;
  }
  return { cellSz, colWidths, colGap, padX, hook, rowH, padY, matH, matW, supSz, supW, totalW: matW + supW };
}

function drawMatrixBox(mat, x, cy, baseSize, maxHeight, color = C.white) {
  const m = measureMatrixBox(mat, baseSize, maxHeight);
  const top = cy - m.matH / 2;
  const bot = cy + m.matH / 2;
  const lx = x + 3;
  const rx = x + m.matW - 3;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = Math.max(2.0, m.cellSz * 0.082);
  ctx.lineCap = "square";
  ctx.lineJoin = "miter";
  if (mat.delim === "[") {
    ctx.beginPath();
    ctx.moveTo(lx + m.hook, top); ctx.lineTo(lx, top); ctx.lineTo(lx, bot); ctx.lineTo(lx + m.hook, bot);
    ctx.moveTo(rx - m.hook, top); ctx.lineTo(rx, top); ctx.lineTo(rx, bot); ctx.lineTo(rx - m.hook, bot);
    ctx.stroke();
  } else {
    ctx.beginPath();
    ctx.moveTo(lx, top); ctx.lineTo(lx, bot);
    ctx.moveTo(rx, top); ctx.lineTo(rx, bot);
    ctx.stroke();
  }
  ctx.font = `600 ${m.cellSz}px "Cambria Math", Cambria, Georgia, serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const baseColX = x + m.padX + (mat.delim === "[" ? 4 : 3);
  if (mat._highlight && mat._highlight.alpha > 0) {
    const hl = mat._highlight;
    const c0 = Math.max(0, Math.min(m.colWidths.length - 1, hl.c0));
    const c1 = Math.max(c0, Math.min(m.colWidths.length - 1, hl.c1));
    const r0 = Math.max(0, Math.min(mat.rows.length - 1, hl.r0));
    const r1 = Math.max(r0, Math.min(mat.rows.length - 1, hl.r1));
    let leftX = baseColX;
    for (let k = 0; k < c0; k++) leftX += m.colWidths[k] + m.colGap;
    let rightX = leftX;
    for (let k = c0; k <= c1; k++) {
      rightX += m.colWidths[k];
      if (k < c1) rightX += m.colGap;
    }
    const xPad = Math.max(6, Math.round(m.cellSz * 0.24));
    const bx = leftX - xPad;
    const bw = (rightX - leftX) + xPad * 2;
    const by = top + m.padY + r0 * m.rowH - 1;
    const bh = (r1 - r0 + 1) * m.rowH + 2;
    ctx.save();
    ctx.globalAlpha *= hl.alpha;
    roundRectPath(bx, by, bw, bh, Math.min(12, Math.round(m.cellSz * 0.34)));
    ctx.fillStyle = "rgba(45, 212, 191, 0.20)";
    ctx.fill();
    ctx.strokeStyle = "rgba(45, 212, 191, 0.72)";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.restore();
  }
  let colX = baseColX;
  for (let c = 0; c < m.colWidths.length; c++) {
    const cw = m.colWidths[c];
    for (let r = 0; r < mat.rows.length; r++) {
      const ry = top + m.padY + (r + 0.5) * m.rowH;
      ctx.fillText(String(mat.rows[r][c]), colX + cw / 2, ry);
    }
    colX += cw + m.colGap;
  }
  if (mat.sup) {
    ctx.font = `700 ${m.supSz}px "Cambria Math", Cambria, Georgia, serif`;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(mat.sup, x + m.matW + 2, top + m.supSz * 0.42);
  }
  ctx.restore();
  return m.totalW;
}

function measureRichSegments(segs, sz, maxHeight, weight, family) {
  let w = 0;
  for (const seg of segs) {
    if (seg.kind === "matrix") {
      w += measureMatrixBox(seg, sz, maxHeight).totalW + 8;
    } else {
      ctx.font = `${weight} ${sz}px ${family}`;
      w += ctx.measureText(seg.text).width;
    }
  }
  return w;
}

const MATH_SUP_MAP = {
  "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
  "⁺": "+", "⁻": "−", "⁼": "=", "⁽": "(", "⁾": ")",
  "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d", "ᵉ": "e", "ᶠ": "f", "ᵍ": "g", "ʰ": "h", "ⁱ": "i", "ʲ": "j",
  "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ⁿ": "n", "ᵒ": "o", "ᵖ": "p", "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u",
  "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z", "ᵀ": "T",
};
const MATH_SUB_MAP = {
  "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
  "₊": "+", "₋": "−", "₌": "=", "₍": "(", "₎": ")",
  "ₐ": "a", "ₑ": "e", "ᵢ": "i", "ⱼ": "j", "ₒ": "o", "ᵣ": "r", "ₜ": "t", "ᵤ": "u", "ᵥ": "v", "ₓ": "x",
};

const MATH_FUNC_NAMES = new Set([
  "sin", "cos", "tan", "cot", "sec", "csc", "cosec", "arcsin", "arccos", "arctan",
  "log", "ln", "exp", "lim", "max", "min", "maximum", "minimum", "diag", "adj", "det",
]);

const PROSE_WORDS = new Set([
  "if", "then", "else", "is", "are", "was", "were", "be", "equal", "equals", "to", "of", "the",
  "an", "and", "or", "for", "in", "on", "by", "with", "respect", "from", "let", "where", "when",
  "which", "what", "find", "value", "values", "integral", "primitive", "derivative", "differential",
  "anti-derivative", "antiderivative", "function", "functions", "continuous", "discontinuous",
  "differentiable", "increasing", "decreasing", "interval", "constant", "matrix", "matrices",
  "determinant", "order", "satisfies", "satisfying", "holds", "true", "false", "odd", "even",
  "given", "that", "this", "following", "correct", "incorrect", "not", "only", "all", "real",
  "numbers", "everywhere", "point", "points", "above", "below", "shown", "depicts", "illustrates",
  "represents", "principal", "branch", "domain", "range", "rate", "change", "such", "defined",
  "denotes", "greatest", "integer", "must", "always", "never", "cannot", "can", "have", "has",
  "how", "many", "possible", "total", "number", "each", "entry", "area", "volume", "surface",
  "perimeter", "radius", "diameter", "height", "side", "sides", "edge", "curve", "slope", "time",
  "taken", "particle", "rest", "distance", "travelled", "variable", "strictly", "square",
  "diagonal", "scalar", "symmetric", "skew-symmetric", "invertible", "null", "identity",
  "product", "sum", "difference", "option", "between", "sets", "venn", "diagram", "statement",
  "statements", "line", "lines",
]);

function normalizeMathCompare(s) {
  let out = "";
  for (const ch of String(s || "").toLowerCase()) {
    if (MATH_SUP_MAP[ch] !== undefined) out += MATH_SUP_MAP[ch];
    else if (MATH_SUB_MAP[ch] !== undefined) out += MATH_SUB_MAP[ch];
    else out += ch;
  }
  return out
    .replace(/[−–—]/g, "-")
    .replace(/[·*]/g, "")
    .replace(/[\[\{]/g, "(")
    .replace(/[\]\}]/g, ")")
    .replace(/[,.\?:;\'"‘’“”]/g, "")
    .replace(/\s+/g, "");
}

function isRedundantPromptPair(mathLine, qLine) {
  const m = String(mathLine || "").trim();
  const q = String(qLine || "").trim();
  if (!m || !q) return false;
  const mClean = m.replace(/(?:=|\bis\b)\s*\?/gi, "");
  const clauses = mClean.split(/[,;\u21d2\u2192]+|\s{2,}/).map(s => s.trim()).filter(Boolean);
  const qn = normalizeMathCompare(q);
  const qnNop = qn.replace(/[()]/g, "");
  let matched = 0;
  let total = 0;
  for (const rawClause of clauses) {
    let clause = rawClause;
    // Handle shorthand like "f(x) odd" vs "If f(x) is an odd function"
    const oddMatch = clause.match(/^(.*?)\s+(odd|even|continuous|differentiable|increasing|decreasing)$/i);
    if (oddMatch) {
      const lhsN = normalizeMathCompare(oddMatch[1]);
      const kw = oddMatch[2].toLowerCase();
      if (lhsN) {
        total += lhsN.length + kw.length;
        if (qn.includes(lhsN) && qn.includes(kw)) matched += lhsN.length + kw.length;
      }
      continue;
    }
    const cn = normalizeMathCompare(clause);
    if (!cn) continue;
    total += cn.length;
    if (qn.includes(cn)) {
      matched += cn.length;
    } else {
      const cnNop = cn.replace(/[()]/g, "");
      if (cnNop && qnNop.includes(cnNop)) matched += cn.length;
    }
  }
  return total > 0 && (matched / total) >= 0.85;
}

function resolvePromptDisplay(prompt) {
  const p = prompt || {};
  const m = String(p.math_line || "").trim();
  const q = String(p.question_line || "").trim();
  if (!m && !q) return { single: true, primary: "", secondary: "" };
  if (!m) return { single: true, primary: q, secondary: "" };
  if (!q) return { single: true, primary: m, secondary: "" };
  if (isRedundantPromptPair(m, q)) return { single: true, primary: q, secondary: "" };
  return { single: false, primary: m, secondary: q };
}

function decodeSupRunString(raw) {
  let out = "";
  for (const ch of raw) out += (MATH_SUP_MAP[ch] !== undefined ? MATH_SUP_MAP[ch] : ch);
  // Insert space between leading digits and function names (e.g. 9log -> 9 log)
  out = out.replace(/(\d)(?=(?:log|ln|sin|cos|tan|cot|sec|csc|cosec)\b)/g, "$1 ");
  // Convert variable+digit shorthand inside Unicode superscripts like x3 -> x^3, x-3 -> x^-3 after ( or /
  out = out.replace(/(?<![A-Za-z])([a-zA-Z])(\d+)/g, "$1^$2");
  return out;
}

function decodeSubRunString(raw) {
  let out = "";
  for (const ch of raw) out += (MATH_SUB_MAP[ch] !== undefined ? MATH_SUB_MAP[ch] : ch);
  return out;
}

function isDifferentialWord(w) {
  return /^d(?:[xytuvzw]|θ|φ|u)$/i.test(w);
}

function isProseToken(node, prevNode, nextNode) {
  if (!node || node.kind !== "word") return false;
  const low = node.text.toLowerCase();
  if (PROSE_WORDS.has(low)) {
    // "at" in "x = at" is algebraic unless followed by space + math/prose
    if (low === "at" && prevNode && (prevNode.kind === "op" && prevNode.text === "=")) return false;
    return true;
  }
  if (low === "a") {
    if (prevNode && prevNode.kind === "word" && PROSE_WORDS.has(prevNode.text.toLowerCase())) return true;
    if (nextNode && nextNode.kind === "word" && PROSE_WORDS.has(nextNode.text.toLowerCase())) return true;
  }
  return false;
}

function hasRichMathFeatures(text) {
  const s = String(text || "");
  if (/[∫√\^_]/.test(s)) return true;
  for (const ch of s) {
    if (MATH_SUP_MAP[ch] !== undefined || MATH_SUB_MAP[ch] !== undefined) return true;
  }
  if (s.includes("/")) {
    const segs = parseRichMathSegments(s);
    for (const seg of segs) {
      if (seg.kind === "text") {
        const toks = tokenizeMathText(seg.text);
        if (toks.some(t => t.kind === "slash")) return true;
      }
    }
  }
  return false;
}

function hasTallMath(text) {
  const s = String(text || "");
  if (/[∫√]/.test(s)) return true;
  if (s.includes("/")) {
    const segs = parseRichMathSegments(s);
    for (const seg of segs) {
      if (seg.kind === "text" && tokenizeMathText(seg.text).some(t => t.kind === "slash")) return true;
    }
  }
  return false;
}

function tokenizeMathText(str) {
  const s = String(str || "");
  const toks = [];
  const unitRe = /^(?:cm|mm|km|m|kg|mg|g|J|N|V|W|C|mol|rad|units?)[²³⁰¹⁴⁵⁶⁷⁸⁹]?\/(?:s|sec|h|hr|hrs|min|K|L|m|m²|m³|cm²|s²)(?![A-Za-z0-9])/i;
  const proseSlashRe = /^(?:a\/an|is\/are|was\/were|and\/or|true\/false|yes\/no|he\/she)(?![A-Za-z0-9])/i;
  const multiSlashRe = /^\d+(?:\/\d+){2,}(?![A-Za-z0-9])/;
  const opChars = new Set(["+", "-", "−", "=", "≠", "<", ">", "≤", "≥", "⇒", "→", "⇔", "·", "×", "∈", "∉", "⊂", "⊆", "∪", "∩", "∀", "∃", "±", "∞", ",", ";", ":", "?", ".", "!"]);

  let i = 0;
  while (i < s.length) {
    const rest = s.slice(i);
    if (/\s/.test(s[i])) {
      while (i < s.length && /\s/.test(s[i])) i++;
      toks.push({ kind: "space", text: " " });
      continue;
    }
    const um = rest.match(unitRe) || rest.match(proseSlashRe) || rest.match(multiSlashRe);
    if (um) {
      toks.push({ kind: "word", text: um[0] });
      i += um[0].length;
      continue;
    }
    const ch = s[i];
    if (ch === "∫") { toks.push({ kind: "int", text: ch }); i++; continue; }
    if (ch === "√") { toks.push({ kind: "sqrt", text: ch }); i++; continue; }
    if (ch === "^") { toks.push({ kind: "caret" }); i++; continue; }
    if (ch === "_") { toks.push({ kind: "under" }); i++; continue; }
    if (ch === "(" || ch === "[") { toks.push({ kind: "lparen", delim: ch }); i++; continue; }
    if (ch === ")" || ch === "]") { toks.push({ kind: "rparen", delim: ch }); i++; continue; }
    if (ch === "|") { toks.push({ kind: "pipe", text: ch }); i++; continue; }
    if (ch === "/") { toks.push({ kind: "slash", text: ch }); i++; continue; }

    if (MATH_SUP_MAP[ch] !== undefined) {
      let j = i;
      let raw = "";
      while (j < s.length) {
        const c = s[j];
        if (MATH_SUP_MAP[c] !== undefined) { raw += c; j++; }
        else if ((c === " " || c === "/") && j + 1 < s.length && MATH_SUP_MAP[s[j + 1]] !== undefined) {
          raw += c; j++;
        } else break;
      }
      toks.push({ kind: "sup_run", text: decodeSupRunString(raw) });
      i = j;
      continue;
    }
    if (MATH_SUB_MAP[ch] !== undefined) {
      let j = i;
      let raw = "";
      while (j < s.length && MATH_SUB_MAP[s[j]] !== undefined) { raw += s[j]; j++; }
      toks.push({ kind: "sub_run", text: decodeSubRunString(raw) });
      i = j;
      continue;
    }
    if (opChars.has(ch)) {
      toks.push({ kind: "op", text: ch });
      i++;
      continue;
    }
    // Identifier, number (with optional decimal), prime, or word (including hyphenated prose like anti-derivative)
    let j = i;
    while (j < s.length) {
      const c = s[j];
      if (/\s/.test(c) || c === "∫" || c === "√" || c === "^" || c === "_" || c === "(" || c === ")" || c === "[" || c === "]" || c === "|" || c === "/") break;
      if (MATH_SUP_MAP[c] !== undefined || MATH_SUB_MAP[c] !== undefined) break;
      if (c === "." && j + 1 < s.length && /\d/.test(s[j + 1]) && j > i && /\d/.test(s[j - 1])) { j++; continue; }
      if (c === "-" && j > i && /[A-Za-z]/.test(s[j - 1]) && j + 1 < s.length && /[A-Za-z]/.test(s[j + 1])) { j++; continue; }
      if (opChars.has(c)) break;
      j++;
    }
    if (j === i) { toks.push({ kind: "word", text: s[i] }); i++; }
    else { toks.push({ kind: "word", text: s.slice(i, j) }); i = j; }
  }
  return toks;
}

function groupDelims(toks) {
  let idx = 0;
  function parseSeq(expectedClose) {
    const out = [];
    while (idx < toks.length) {
      const t = toks[idx];
      if (t.kind === "rparen") {
        if (expectedClose && t.delim === expectedClose) { idx++; return { closed: true, items: out }; }
        out.push({ kind: "word", text: t.delim }); idx++; continue;
      }
      if (t.kind === "lparen") {
        const closeD = t.delim === "(" ? ")" : "]";
        const saved = idx;
        idx++;
        const inner = parseSeq(closeD);
        if (inner.closed) {
          out.push({ kind: "group", delim: t.delim, children: inner.items });
        } else {
          // Unmatched paren fallback
          idx = saved + 1;
          out.push({ kind: "word", text: t.delim });
        }
        continue;
      }
      out.push(t);
      idx++;
    }
    return { closed: false, items: out };
  }
  return parseSeq(null).items;
}

function pairAbsBars(nodes) {
  const pipeIdxs = [];
  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].kind === "pipe") pipeIdxs.push(i);
  }
  const recursivelyGrouped = nodes.map(n => n.kind === "group" ? { ...n, children: pairAbsBars(n.children) } : n);
  if (pipeIdxs.length < 2 || pipeIdxs.length % 2 !== 0) return recursivelyGrouped;
  // Pair matching pipes using stack when balanced (handles |1 - x + |x||)
  const out = [];
  const stack = [];
  for (let i = 0; i < recursivelyGrouped.length; i++) {
    const n = recursivelyGrouped[i];
    if (n.kind === "pipe") {
      // Decide open vs close: if stack empty or prev is op/space/lparen/int/slash -> open; if stack non-empty and prev is atom -> close
      const prev = out.length ? out[out.length - 1] : null;
      const canClose = stack.length > 0 && prev && prev.kind !== "op" && prev.kind !== "space" && prev.kind !== "slash" && prev.kind !== "int";
      if (canClose) {
        const frame = stack.pop();
        const absNode = { kind: "abs", children: out.splice(frame.startIdx) };
        out.push(absNode);
      } else {
        stack.push({ startIdx: out.length });
      }
    } else {
      out.push(n);
    }
  }
  if (stack.length > 0) return recursivelyGrouped;
  return out;
}

function attachScriptsAndRoots(nodes, allowFrac = true) {
  // First recursively process group/abs children
  const pre = nodes.map(n => {
    if (n.kind === "group") return { ...n, children: attachScriptsAndRoots(n.children, allowFrac) };
    if (n.kind === "abs") return { ...n, children: attachScriptsAndRoots(n.children, allowFrac) };
    return n;
  });

  function readScriptOperand(arr, pos) {
    if (pos >= arr.length) return null;
    const t = arr[pos];
    if (t.kind === "sup_run" || t.kind === "sub_run") {
      return { nodes: parseMathAST(t.text, false), nextPos: pos + 1 };
    }
    if (t.kind === "group" && t.delim === "(") {
      return { nodes: buildFractions(t.children, false), nextPos: pos + 1 };
    }
    if (t.kind === "word" || t.kind === "abs") {
      return { nodes: [t], nextPos: pos + 1 };
    }
    if (t.kind === "op" && (t.text === "-" || t.text === "−" || t.text === "+") && pos + 1 < arr.length) {
      const nxt = arr[pos + 1];
      if (nxt.kind === "word" || nxt.kind === "group") {
        return { nodes: [t, nxt], nextPos: pos + 2 };
      }
    }
    return null;
  }

  function consumeAtom(arr, pos) {
    if (pos >= arr.length) return null;
    let node = arr[pos];
    let p = pos + 1;

    if (node.kind === "int") {
      let lower = null;
      let upper = null;
      for (let k = 0; k < 2 && p < arr.length; k++) {
        const nx = arr[p];
        if (nx.kind === "sub_run" && !lower) {
          lower = parseMathAST(nx.text, false); p++;
        } else if (nx.kind === "sup_run" && !upper) {
          upper = parseMathAST(nx.text, false); p++;
        } else if (nx.kind === "under" && !lower) {
          const op = readScriptOperand(arr, p + 1);
          if (op) { lower = op.nodes; p = op.nextPos; } else break;
        } else if (nx.kind === "caret" && !upper) {
          const op = readScriptOperand(arr, p + 1);
          if (op) { upper = op.nodes; p = op.nextPos; } else break;
        } else break;
      }
      return { node: { kind: "int", lower, upper }, nextPos: p };
    }

    if (node.kind === "sqrt") {
      let q = p;
      if (q < arr.length && arr[q].kind === "space") q++;
      const inner = consumeAtom(arr, q);
      if (!inner) return { node: { kind: "word", text: "√" }, nextPos: p };
      let radNodes;
      if (inner.node.kind === "group") radNodes = inner.node.children;
      else radNodes = [inner.node];
      return { node: { kind: "sqrt", children: radNodes }, nextPos: inner.nextPos };
    }

    // Regular atom: check attached ^ / _ / sup_run / sub_run
    let sup = null;
    let sub = null;
    while (p < arr.length) {
      const nx = arr[p];
      if (nx.kind === "sup_run" && !sup) {
        sup = parseMathAST(nx.text, false); p++;
      } else if (nx.kind === "sub_run" && !sub) {
        sub = parseMathAST(nx.text, false); p++;
      } else if (nx.kind === "caret" && !sup) {
        const op = readScriptOperand(arr, p + 1);
        if (op) { sup = op.nodes; p = op.nextPos; } else break;
      } else if (nx.kind === "under" && !sub) {
        const op = readScriptOperand(arr, p + 1);
        if (op) { sub = op.nodes; p = op.nextPos; } else break;
      } else break;
    }
    if (sup || sub) {
      return { node: { kind: "script", base: node, sup, sub }, nextPos: p };
    }
    return { node, nextPos: p };
  }

  const out = [];
  let i = 0;
  while (i < pre.length) {
    const res = consumeAtom(pre, i);
    out.push(res.node);
    i = res.nextPos;
  }
  return out;
}

function isMathFuncNode(node) {
  if (!node) return false;
  if (node.kind === "word") return MATH_FUNC_NAMES.has(node.text.toLowerCase());
  if (node.kind === "script" && node.base && node.base.kind === "word") {
    return MATH_FUNC_NAMES.has(node.base.text.toLowerCase());
  }
  return false;
}

function isDiffNode(node) {
  if (!node) return false;
  if (node.kind === "word") return isDifferentialWord(node.text);
  if (node.kind === "script" && node.base && node.base.kind === "word") return isDifferentialWord(node.base.text);
  return false;
}

function buildFractions(nodes, allowFrac = true) {
  let arr = nodes.map(n => {
    if (n.kind === "group") return { ...n, children: buildFractions(n.children, allowFrac) };
    if (n.kind === "abs") return { ...n, children: buildFractions(n.children, allowFrac) };
    if (n.kind === "sqrt") return { ...n, children: buildFractions(n.children, allowFrac) };
    if (n.kind === "script") {
      return {
        ...n,
        base: n.base ? buildFractions([n.base], allowFrac)[0] : n.base,
        sup: n.sup ? buildFractions(n.sup, false) : n.sup,
        sub: n.sub ? buildFractions(n.sub, false) : n.sub,
      };
    }
    if (n.kind === "int") {
      return {
        ...n,
        lower: n.lower ? buildFractions(n.lower, false) : n.lower,
        upper: n.upper ? buildFractions(n.upper, false) : n.upper,
      };
    }
    if (n.kind === "frac") {
      return {
        ...n,
        num: buildFractions(n.num, allowFrac),
        den: buildFractions(n.den, allowFrac),
      };
    }
    return n;
  });
  if (!allowFrac) {
    return arr.map(n => (n.kind === "slash" ? { kind: "op", text: "/" } : n));
  }

  let safety = 0;
  while (safety++ < 64) {
    const idx = arr.findIndex(n => n.kind === "slash");
    if (idx === -1) break;

    const spacedLeft = idx > 0 && arr[idx - 1].kind === "space";
    let leftEnd = idx - 1;
    while (leftEnd >= 0 && arr[leftEnd].kind === "space") leftEnd--;
    if (leftEnd < 0) { arr[idx] = { kind: "op", text: "/" }; continue; }

    let leftStart = leftEnd;
    if (!spacedLeft) {
      // Tight slash on left (e.g. dy/dx, d²y/dx², ax²/2, |x|/x, (x+1)/x², d(x²)/d(x³))
      while (leftStart > 0) {
        const prev = arr[leftStart - 1];
        if (prev.kind === "space" || prev.kind === "op" || prev.kind === "int" || prev.kind === "slash" || prev.kind === "frac") break;
        const pp = leftStart - 2 >= 0 ? arr[leftStart - 2] : null;
        if (isProseToken(prev, pp, arr[leftStart])) break;
        leftStart--;
      }
    } else {
      // Spaced slash on left: collect multiplicative math term, stopping at barriers (+, -, =, ∫, prose)
      while (leftStart > 0) {
        const prev = arr[leftStart - 1];
        if (prev.kind === "op" || prev.kind === "int" || prev.kind === "slash" || prev.kind === "frac") break;
        if (prev.kind === "space") {
          const b = leftStart - 2 >= 0 ? arr[leftStart - 2] : null;
          if (!b || b.kind === "op" || b.kind === "int" || b.kind === "slash" || b.kind === "frac") break;
          const bb = leftStart - 3 >= 0 ? arr[leftStart - 3] : null;
          if (isProseToken(b, bb, prev)) break;
          leftStart--;
          continue;
        }
        const pp = leftStart - 2 >= 0 ? arr[leftStart - 2] : null;
        if (isProseToken(prev, pp, arr[leftStart])) break;
        leftStart--;
      }
      while (leftStart <= leftEnd && arr[leftStart].kind === "space") leftStart++;
    }
    if (leftStart > leftEnd) { arr[idx] = { kind: "op", text: "/" }; continue; }

    let rightStart = idx + 1;
    while (rightStart < arr.length && arr[rightStart].kind === "space") rightStart++;
    if (rightStart >= arr.length) { arr[idx] = { kind: "op", text: "/" }; continue; }

    let rightEnd = rightStart;
    const r0 = arr[rightStart];
    if (isDiffNode(r0)) {
      rightEnd = rightStart;
    } else if (
      r0.kind === "group" || r0.kind === "sqrt" || r0.kind === "abs" ||
      (r0.kind === "script" && (r0.base.kind === "group" || r0.base.kind === "sqrt" || r0.base.kind === "abs"))
    ) {
      rightEnd = rightStart;
    } else if (isMathFuncNode(r0)) {
      rightEnd = rightStart;
      let p = rightStart + 1;
      if (p < arr.length && arr[p].kind === "space") p++;
      if (p < arr.length && !isDiffNode(arr[p]) && arr[p].kind !== "op" && arr[p].kind !== "int" && arr[p].kind !== "slash") {
        const pp = p - 1 >= 0 ? arr[p - 1] : null;
        const np = p + 1 < arr.length ? arr[p + 1] : null;
        if (!isProseToken(arr[p], pp, np)) {
          rightEnd = p;
          while (rightEnd + 1 < arr.length) {
            const nxt = arr[rightEnd + 1];
            if (nxt.kind === "space" || nxt.kind === "op" || nxt.kind === "int" || nxt.kind === "slash") break;
            rightEnd++;
          }
        }
      }
    } else {
      while (rightEnd + 1 < arr.length) {
        const nxt = arr[rightEnd + 1];
        if (nxt.kind === "space" || nxt.kind === "op" || nxt.kind === "int" || nxt.kind === "slash") break;
        const np = rightEnd + 2 < arr.length ? arr[rightEnd + 2] : null;
        if (isProseToken(nxt, arr[rightEnd], np)) break;
        rightEnd++;
      }
    }

    let num = arr.slice(leftStart, leftEnd + 1);
    let den = arr.slice(rightStart, rightEnd + 1);
    if (num.length === 1 && num[0].kind === "group") num = num[0].children;
    if (den.length === 1 && den[0].kind === "group") den = den[0].children;

    const fracNode = { kind: "frac", num, den };
    arr = [...arr.slice(0, leftStart), fracNode, ...arr.slice(rightEnd + 1)];
  }
  return arr;
}

function parseMathAST(str, allowFrac = true) {
  const toks = tokenizeMathText(str);
  const grouped = groupDelims(toks);
  const withAbs = pairAbsBars(grouped);
  const withScripts = attachScriptsAndRoots(withAbs, allowFrac);
  const withFracs = buildFractions(withScripts, allowFrac);
  // Tag prose words cleanly
  return withFracs.map((n, idx, all) => {
    if (n.kind === "word" && isProseToken(n, idx > 0 ? all[idx - 1] : null, idx + 1 < all.length ? all[idx + 1] : null)) {
      return { ...n, prose: true };
    }
    return n;
  });
}

function parseRichAST(text) {
  const segs = parseRichMathSegments(text);
  const nodes = [];
  for (const seg of segs) {
    if (seg.kind === "matrix") nodes.push(seg);
    else nodes.push(...parseMathAST(seg.text, true));
  }
  return nodes;
}

function measureMathNode(node, sz, maxHeight, weight, family, contextStats = null) {
  if (node.kind === "space") {
    ctx.font = `${weight} ${sz}px ${family}`;
    return { w: ctx.measureText(" ").width, ascent: sz * 0.72, descent: sz * 0.22 };
  }
  if (node.kind === "matrix") {
    const m = measureMatrixBox(node, sz, maxHeight);
    const half = m.matH / 2;
    const axis = sz * 0.30;
    return { w: m.totalW + 8, ascent: half + axis, descent: Math.max(sz * 0.24, half - axis), matMetrics: m };
  }
  if (node.kind === "word" || node.kind === "op" || node.kind === "slash") {
    if (node.prose) {
      const psz = Math.round(sz * 0.92);
      ctx.font = `${weight} ${psz}px "Segoe UI", sans-serif`;
    } else {
      ctx.font = `${weight} ${sz}px ${family}`;
    }
    const w = ctx.measureText(node.text).width;
    return { w, ascent: sz * 0.76, descent: sz * 0.24 };
  }
  if (node.kind === "frac") {
    const fSz = Math.max(12, Math.round(sz * 0.78));
    const nm = measureMathFlow(node.num, fSz, maxHeight * 0.48, weight, family);
    const dm = measureMathFlow(node.den, fSz, maxHeight * 0.48, weight, family);
    const axis = sz * 0.30;
    const gap = Math.max(4, Math.round(sz * 0.13));
    const padX = Math.max(6, Math.round(sz * 0.18));
    const w = Math.max(nm.w, dm.w) + padX * 2;
    const ascent = axis + gap + nm.ascent + nm.descent;
    const descent = Math.max(sz * 0.24, gap + dm.ascent + dm.descent - axis);
    return { w, ascent, descent, nm, dm, fSz, axis, gap, padX };
  }
  if (node.kind === "sqrt") {
    const im = measureMathFlow(node.children, sz, maxHeight, weight, family);
    const topPad = Math.max(5, Math.round(sz * 0.14));
    const botPad = Math.max(2, Math.round(sz * 0.05));
    const hookW = Math.max(15, Math.round(sz * 0.44));
    const rightPad = Math.max(6, Math.round(sz * 0.14));
    return { w: hookW + im.w + rightPad, ascent: im.ascent + topPad + 3, descent: im.descent + botPad, im, topPad, botPad, hookW, rightPad };
  }
  if (node.kind === "group" || node.kind === "abs") {
    const im = measureMathFlow(node.children, sz, maxHeight, weight, family);
    const tall = (im.ascent + im.descent) > sz * 1.38;
    if (!tall) {
      const openD = node.kind === "abs" ? "|" : node.delim;
      const closeD = node.kind === "abs" ? "|" : (node.delim === "(" ? ")" : "]");
      ctx.font = `${weight} ${sz}px ${family}`;
      const dw = ctx.measureText(openD).width + ctx.measureText(closeD).width;
      return { w: dw + im.w, ascent: Math.max(sz * 0.76, im.ascent), descent: Math.max(sz * 0.24, im.descent), im, tall: false, openD, closeD };
    }
    const delimW = node.kind === "abs" ? Math.max(9, Math.round(sz * 0.24)) : Math.max(13, Math.round(Math.min(24, (im.ascent + im.descent) * 0.16)));
    return { w: delimW * 2 + im.w + 4, ascent: im.ascent + 4, descent: im.descent + 4, im, tall: true, delimW };
  }
  if (node.kind === "script") {
    const bm = measureMathNode(node.base, sz, maxHeight, weight, family);
    const sSz = Math.max(12, Math.round(sz * 0.62));
    const sm = node.sup ? measureMathFlow(node.sup, sSz, maxHeight * 0.5, weight, family) : null;
    const sbm = node.sub ? measureMathFlow(node.sub, sSz, maxHeight * 0.5, weight, family) : null;
    const isTallBase = bm.ascent > sz * 0.95;
    const supLift = isTallBase ? (bm.ascent - (sm ? sm.ascent * 0.45 : 0)) : Math.max(sz * 0.42, bm.ascent * 0.55);
    const subDrop = isTallBase ? (bm.descent * 0.75) : Math.max(sz * 0.22, bm.descent * 0.65);
    const ascent = Math.max(bm.ascent, sm ? supLift + sm.ascent : 0);
    const descent = Math.max(bm.descent, sbm ? subDrop + sbm.descent : 0);
    const scriptW = Math.max(sm ? sm.w : 0, sbm ? sbm.w : 0);
    return { w: bm.w + scriptW + 2, ascent, descent, bm, sm, sbm, sSz, supLift, subDrop };
  }
  if (node.kind === "int") {
    const bodyAsc = contextStats ? contextStats.maxAsc : sz * 1.05;
    const bodyDesc = contextStats ? contextStats.maxDesc : sz * 0.45;
    const intAsc = Math.max(sz * 1.02, bodyAsc + sz * 0.12);
    const intDesc = Math.max(sz * 0.44, bodyDesc + sz * 0.08);
    const intW = Math.max(16, Math.round((intAsc + intDesc) * 0.30));
    const limSz = Math.max(11, Math.round(sz * 0.52));
    const lm = node.lower ? measureMathFlow(node.lower, limSz, maxHeight * 0.35, weight, family) : null;
    const um = node.upper ? measureMathFlow(node.upper, limSz, maxHeight * 0.35, weight, family) : null;
    const limGap = Math.max(3, Math.round(sz * 0.08));
    const colW = Math.max(intW, lm ? lm.w : 0, um ? um.w : 0);
    const ascent = intAsc + (um ? limGap + um.ascent + um.descent : 0);
    const descent = intDesc + (lm ? limGap + lm.ascent + lm.descent : 0);
    return { w: colW + Math.round(sz * 0.18), ascent, descent, intAsc, intDesc, intW, colW, limSz, lm, um, limGap };
  }
  return { w: 0, ascent: sz * 0.76, descent: sz * 0.24 };
}

function measureMathFlow(nodes, sz, maxHeight, weight, family) {
  // Pass 1: find integrand ascent/descent for integral height scaling
  let maxAsc = sz * 0.85, maxDesc = sz * 0.30;
  for (const n of nodes) {
    if (n.kind !== "int" && n.kind !== "space") {
      const m = measureMathNode(n, sz, maxHeight, weight, family, null);
      if (m.ascent > maxAsc) maxAsc = m.ascent;
      if (m.descent > maxDesc) maxDesc = m.descent;
    }
  }
  const ctxStats = { maxAsc: Math.min(maxAsc, maxHeight * 0.48), maxDesc: Math.min(maxDesc, maxHeight * 0.42) };
  let w = 0, ascent = sz * 0.76, descent = sz * 0.24;
  for (const n of nodes) {
    const m = measureMathNode(n, sz, maxHeight, weight, family, ctxStats);
    w += m.w;
    if (m.ascent > ascent) ascent = m.ascent;
    if (m.descent > descent) descent = m.descent;
  }
  return { w, ascent, descent, ctxStats };
}

function drawIntegralGlyph(cx, topY, botY, color, lw) {
  const h = botY - topY;
  const r = Math.max(4.0, Math.min(8.5, h * 0.075));
  const dx = r * 1.32;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = lw;
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.moveTo(cx + dx, topY + r * 0.85);
  ctx.bezierCurveTo(cx + dx * 0.25, topY - r * 0.1, cx + dx * 0.1, topY + h * 0.28, cx, topY + h * 0.5);
  ctx.bezierCurveTo(cx - dx * 0.1, botY - h * 0.28, cx - dx * 0.25, botY + r * 0.1, cx - dx, botY - r * 0.85);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(cx + dx, topY + r * 0.85, Math.max(1.8, lw * 0.70), 0, Math.PI * 2);
  ctx.arc(cx - dx, botY - r * 0.85, Math.max(1.8, lw * 0.70), 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

function drawTallDelim(delim, x, topY, botY, delimW, color, lw) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = lw;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  const midY = (topY + botY) / 2;
  if (delim === "(") {
    const rx = x + delimW - 2;
    const lx = x + 3;
    ctx.beginPath();
    ctx.moveTo(rx, topY);
    ctx.bezierCurveTo(lx, topY + (botY - topY) * 0.22, lx, botY - (botY - topY) * 0.22, rx, botY);
    ctx.stroke();
  } else if (delim === ")") {
    const lx = x + 2;
    const rx = x + delimW - 3;
    ctx.beginPath();
    ctx.moveTo(lx, topY);
    ctx.bezierCurveTo(rx, topY + (botY - topY) * 0.22, rx, botY - (botY - topY) * 0.22, lx, botY);
    ctx.stroke();
  } else if (delim === "[") {
    const hook = Math.max(6, delimW * 0.48);
    const lx = x + 3;
    ctx.beginPath();
    ctx.moveTo(lx + hook, topY); ctx.lineTo(lx, topY); ctx.lineTo(lx, botY); ctx.lineTo(lx + hook, botY);
    ctx.stroke();
  } else if (delim === "]") {
    const hook = Math.max(6, delimW * 0.48);
    const rx = x + delimW - 3;
    ctx.beginPath();
    ctx.moveTo(rx - hook, topY); ctx.lineTo(rx, topY); ctx.lineTo(rx, botY); ctx.lineTo(rx - hook, botY);
    ctx.stroke();
  } else if (delim === "|") {
    const mx = x + delimW / 2;
    ctx.beginPath();
    ctx.moveTo(mx, topY); ctx.lineTo(mx, botY);
    ctx.stroke();
  }
  ctx.restore();
}

function drawMathNode(node, x, baselineY, sz, maxHeight, color, weight, family, contextStats = null) {
  const m = measureMathNode(node, sz, maxHeight, weight, family, contextStats);
  if (node.kind === "space") return m.w;
  if (node.kind === "matrix") {
    const matCy = baselineY - sz * 0.30;
    drawMatrixBox(node, x + 4, matCy, sz, maxHeight, color);
    return m.w;
  }
  if (node.kind === "word" || node.kind === "op" || node.kind === "slash") {
    ctx.save();
    if (node.prose) {
      const psz = Math.round(sz * 0.92);
      ctx.font = `${weight} ${psz}px "Segoe UI", sans-serif`;
    } else {
      ctx.font = `${weight} ${sz}px ${family}`;
    }
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(node.text, x, baselineY);
    ctx.restore();
    return m.w;
  }
  if (node.kind === "frac") {
    const barY = baselineY - m.axis;
    const numBase = barY - m.gap - m.nm.descent;
    const denBase = barY + m.gap + m.dm.ascent;
    const numX = x + (m.w - m.nm.w) / 2;
    const denX = x + (m.w - m.dm.w) / 2;
    drawMathFlow(node.num, numX, numBase, m.fSz, maxHeight * 0.48, color, weight, family);
    drawMathFlow(node.den, denX, denBase, m.fSz, maxHeight * 0.48, color, weight, family);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = Math.max(1.8, sz * 0.055);
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(x + 3, barY);
    ctx.lineTo(x + m.w - 3, barY);
    ctx.stroke();
    ctx.restore();
    return m.w;
  }
  if (node.kind === "sqrt") {
    const topY = baselineY - m.im.ascent - m.topPad;
    const botY = baselineY + m.im.descent + m.botPad;
    const midY = baselineY - sz * 0.18;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = Math.max(1.9, sz * 0.055);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(x + m.hookW * 0.08, midY + sz * 0.07);
    ctx.lineTo(x + m.hookW * 0.28, midY);
    ctx.lineTo(x + m.hookW * 0.56, botY);
    ctx.lineTo(x + m.hookW, topY);
    ctx.lineTo(x + m.hookW + m.im.w + m.rightPad * 0.65, topY);
    ctx.stroke();
    ctx.restore();
    drawMathFlow(node.children, x + m.hookW + 2, baselineY, sz, maxHeight, color, weight, family);
    return m.w;
  }
  if (node.kind === "group" || node.kind === "abs") {
    if (!m.tall) {
      ctx.save();
      ctx.font = `${weight} ${sz}px ${family}`;
      ctx.fillStyle = color;
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      ctx.fillText(m.openD, x, baselineY);
      const ow = ctx.measureText(m.openD).width;
      ctx.restore();
      drawMathFlow(node.children, x + ow, baselineY, sz, maxHeight, color, weight, family);
      ctx.save();
      ctx.font = `${weight} ${sz}px ${family}`;
      ctx.fillStyle = color;
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      ctx.fillText(m.closeD, x + ow + m.im.w, baselineY);
      ctx.restore();
      return m.w;
    }
    const topY = baselineY - m.im.ascent - 2;
    const botY = baselineY + m.im.descent + 2;
    const lw = Math.max(2.0, sz * 0.055);
    const openD = node.kind === "abs" ? "|" : node.delim;
    const closeD = node.kind === "abs" ? "|" : (node.delim === "(" ? ")" : "]");
    drawTallDelim(openD, x, topY, botY, m.delimW, color, lw);
    drawMathFlow(node.children, x + m.delimW + 2, baselineY, sz, maxHeight, color, weight, family);
    drawTallDelim(closeD, x + m.delimW + m.im.w + 4, topY, botY, m.delimW, color, lw);
    return m.w;
  }
  if (node.kind === "script") {
    drawMathNode(node.base, x, baselineY, sz, maxHeight, color, weight, family);
    if (node.sup) {
      drawMathFlow(node.sup, x + m.bm.w + 1, baselineY - m.supLift, m.sSz, maxHeight * 0.5, color, weight, family);
    }
    if (node.sub) {
      drawMathFlow(node.sub, x + m.bm.w + 1, baselineY + m.subDrop, m.sSz, maxHeight * 0.5, color, weight, family);
    }
    return m.w;
  }
  if (node.kind === "int") {
    const cx = x + m.colW / 2 + 2;
    const intTop = baselineY - m.intAsc;
    const intBot = baselineY + m.intDesc;
    drawIntegralGlyph(cx, intTop, intBot, color, Math.max(2.2, sz * 0.065));
    if (node.upper && m.um) {
      const uBase = intTop - m.limGap - m.um.descent;
      drawMathFlow(node.upper, cx - m.um.w / 2 + m.intW * 0.18, uBase, m.limSz, maxHeight * 0.35, color, weight, family);
    }
    if (node.lower && m.lm) {
      const lBase = intBot + m.limGap + m.lm.ascent;
      drawMathFlow(node.lower, cx - m.lm.w / 2 - m.intW * 0.12, lBase, m.limSz, maxHeight * 0.35, color, weight, family);
    }
    return m.w;
  }
  return 0;
}

function drawMathFlow(nodes, x, baselineY, sz, maxHeight, color, weight, family) {
  const fm = measureMathFlow(nodes, sz, maxHeight, weight, family);
  let cx = x;
  for (const n of nodes) {
    cx += drawMathNode(n, cx, baselineY, sz, maxHeight, color, weight, family, fm.ctxStats);
  }
  return fm;
}

function wrapMathASTLines(nodes, sz, maxWidth, maxHeight, weight, family) {
  const lines = [];
  let cur = [];
  let curW = 0;
  // Split at space nodes (outside nested groups/fracs/sqrts)
  let i = 0;
  while (i < nodes.length) {
    // Collect a chunk up to next space
    const chunk = [];
    while (i < nodes.length && nodes[i].kind !== "space") {
      chunk.push(nodes[i]);
      i++;
    }
    const chunkW = measureMathFlow(chunk, sz, maxHeight, weight, family).w;
    const spW = cur.length > 0 ? measureMathNode({ kind: "space" }, sz, maxHeight, weight, family).w : 0;
    if (cur.length > 0 && curW + spW + chunkW > maxWidth) {
      lines.push(cur);
      cur = [...chunk];
      curW = chunkW;
    } else {
      if (cur.length > 0) {
        cur.push({ kind: "space", text: " " });
        curW += spW;
      }
      cur.push(...chunk);
      curW += chunkW;
    }
    while (i < nodes.length && nodes[i].kind === "space") i++;
  }
  if (cur.length) lines.push(cur);
  return lines.length ? lines : [[]];
}

function resolveMatrixHighlight(str, highlightToken, ast, highlightAlpha) {
  if (!highlightToken || highlightAlpha <= 0) return false;
  const matchStart = str.indexOf(highlightToken);
  if (matchStart < 0) return false;
  const matchEnd = matchStart + highlightToken.length;
  for (const node of ast) {
    if (node.kind !== "matrix" || typeof node.innerStart !== "number") continue;
    if (matchStart < node.innerStart || matchEnd > node.innerEnd) continue;
    const inner = str.slice(node.innerStart, node.innerEnd);
    const rawParts = inner.split(";");
    const rowSpans = [];
    let curPos = node.innerStart;
    for (const part of rawParts) {
      const trimmed = part.trim();
      if (trimmed) {
        const leadWs = part.indexOf(trimmed);
        rowSpans.push({ start: curPos + leadWs, end: curPos + leadWs + trimmed.length, text: trimmed });
      }
      curPos += part.length + 1;
    }
    if (rowSpans.length !== node.rows.length) continue;
    let r0 = Infinity, r1 = -1, c0 = Infinity, c1 = -1;
    for (let r = 0; r < rowSpans.length; r++) {
      const rs = rowSpans[r];
      if (rs.end <= matchStart || rs.start >= matchEnd) continue;
      r0 = Math.min(r0, r);
      r1 = Math.max(r1, r);
      let scan = 0;
      for (let c = 0; c < node.rows[r].length; c++) {
        const cellStr = String(node.rows[r][c]);
        let idx = rs.text.indexOf(cellStr, scan);
        let cStart, cEnd;
        if (idx >= 0) {
          cStart = rs.start + idx;
          cEnd = cStart + cellStr.length;
          scan = idx + cellStr.length;
        } else {
          while (scan < rs.text.length && rs.text[scan] === " ") scan++;
          const compactLen = cellStr.replace(/\s+/g, "").length;
          cStart = rs.start + scan;
          cEnd = cStart + compactLen;
          scan += compactLen;
        }
        if (cEnd > matchStart && cStart < matchEnd) {
          c0 = Math.min(c0, c);
          c1 = Math.max(c1, c);
        }
      }
    }
    if (r1 >= r0 && c1 >= c0) {
      node._highlight = { r0, r1, c0, c1, alpha: highlightAlpha };
      return true;
    }
  }
  return false;
}

function layoutRichMathBlock(text, maxWidth, maxSize, minSize, maxHeight, weight = "700", family = '"Cambria Math", Cambria, Georgia, serif') {
  const str = String(text || "");
  if (!str) return { mode: "empty", height: 0, width: 0, fontSize: maxSize };
  const segs = parseRichMathSegments(str);
  const hasMat = segs.some(s => s.kind === "matrix");
  const hasRich = hasMat || hasRichMathFeatures(str);
  const hasNewline = /\r?\n/.test(str);
  const wrapFloor = Math.max(minSize, Math.min(34, Math.round(maxSize * 0.68)));

  if (!hasRich) {
    ctx.save();
    let sz = fitFontSize(str, maxWidth, weight, maxSize, wrapFloor, family);
    ctx.font = `${weight} ${sz}px ${family}`;
    if (!hasNewline && ctx.measureText(str).width <= maxWidth && sz <= maxHeight) {
      const w = ctx.measureText(str).width;
      ctx.restore();
      return { mode: "plain_single", str, sz, lineH: Math.round(sz * 1.25), height: sz, width: w };
    }
    sz = maxSize;
    let lineH = Math.round(sz * 1.28);
    let lines = wrapLines(str, maxWidth, `${weight} ${sz}px ${family}`);
    while (sz > minSize) {
      ctx.font = `${weight} ${sz}px ${family}`;
      const maxLw = Math.max(...lines.map(ln => ctx.measureText(ln).width));
      if (lines.length * lineH <= maxHeight && maxLw <= maxWidth) break;
      sz -= 2;
      lineH = Math.round(sz * 1.28);
      lines = wrapLines(str, maxWidth, `${weight} ${sz}px ${family}`);
    }
    ctx.font = `${weight} ${sz}px ${family}`;
    const maxLw = Math.max(...lines.map(ln => ctx.measureText(ln).width));
    ctx.restore();
    return {
      mode: "plain_multi",
      lines,
      sz,
      lineH,
      height: Math.max(sz, lines.length * lineH),
      width: maxLw,
    };
  }

  const paraStrs = hasNewline ? str.split(/\r?\n/) : [str];
  const paraAsts = paraStrs.map(p => parseRichAST(p));
  const fullAst = hasNewline ? paraAsts.flat() : paraAsts[0];
  let sz = maxSize;
  const buildWrapped = (sVal) => {
    const out = [];
    for (const ast of paraAsts) {
      const wLines = wrapMathASTLines(ast, sVal, maxWidth, maxHeight, weight, family);
      out.push(...wLines);
    }
    return out;
  };

  let lines = paraAsts;
  let lms = lines.map(ln => measureMathFlow(ln, sz, maxHeight, weight, family));
  let lineGap = Math.round(sz * 0.35);
  let totalH = lms.reduce((a, b) => a + b.ascent + b.descent, 0) + Math.max(0, lines.length - 1) * lineGap;
  let maxLw = Math.max(0, ...lms.map(m => m.w));

  while (sz > wrapFloor && (maxLw > maxWidth || totalH > maxHeight)) {
    sz -= 2;
    lms = lines.map(ln => measureMathFlow(ln, sz, maxHeight, weight, family));
    lineGap = Math.round(sz * 0.35);
    totalH = lms.reduce((a, b) => a + b.ascent + b.descent, 0) + Math.max(0, lines.length - 1) * lineGap;
    maxLw = Math.max(0, ...lms.map(m => m.w));
  }

  if (maxLw > maxWidth) {
    lines = buildWrapped(sz);
    lms = lines.map(ln => measureMathFlow(ln, sz, maxHeight, weight, family));
    lineGap = Math.round(sz * 0.35);
    totalH = lms.reduce((a, b) => a + b.ascent + b.descent, 0) + Math.max(0, lines.length - 1) * lineGap;
    maxLw = Math.max(0, ...lms.map(m => m.w));
    while (sz > minSize && (maxLw > maxWidth || totalH > maxHeight)) {
      sz -= 2;
      lines = buildWrapped(sz);
      lms = lines.map(ln => measureMathFlow(ln, sz, maxHeight, weight, family));
      lineGap = Math.round(sz * 0.35);
      totalH = lms.reduce((a, b) => a + b.ascent + b.descent, 0) + Math.max(0, lines.length - 1) * lineGap;
      maxLw = Math.max(0, ...lms.map(m => m.w));
    }
  } else {
    while (sz > minSize && totalH > maxHeight) {
      sz -= 2;
      lms = lines.map(ln => measureMathFlow(ln, sz, maxHeight, weight, family));
      lineGap = Math.round(sz * 0.35);
      totalH = lms.reduce((a, b) => a + b.ascent + b.descent, 0) + Math.max(0, lines.length - 1) * lineGap;
    }
  }

  return {
    mode: "rich",
    str,
    fullAst,
    lines,
    lineMetrics: lms,
    sz,
    lineGap,
    height: totalH,
    width: maxLw,
  };
}

function measureRichMathBlock(text, maxWidth, maxSize, minSize, maxHeight, weight = "700", family = '"Cambria Math", Cambria, Georgia, serif') {
  const lay = layoutRichMathBlock(text, maxWidth, maxSize, minSize, maxHeight, weight, family);
  return { height: lay.height, width: lay.width, fontSize: lay.sz || maxSize };
}

function drawRichMathLine(text, x, cy, maxWidth, maxSize, minSize, maxHeight, color = C.white, weight = "700", family = '"Cambria Math", Cambria, Georgia, serif', highlightToken = null, highlightAlpha = 0) {
  const lay = layoutRichMathBlock(text, maxWidth, maxSize, minSize, maxHeight, weight, family);
  if (lay.mode === "empty") return { height: 0, width: 0 };

  if (lay.mode === "plain_single") {
    ctx.save();
    ctx.font = `${weight} ${lay.sz}px ${family}`;
    if (highlightToken && lay.str.includes(highlightToken) && highlightAlpha > 0) {
      const idx = lay.str.indexOf(highlightToken);
      const beforeW = ctx.measureText(lay.str.slice(0, idx)).width;
      const tokW = ctx.measureText(highlightToken).width;
      ctx.save();
      ctx.globalAlpha *= highlightAlpha;
      const boxH = Math.round(lay.sz * 1.32);
      roundRectPath(x + beforeW - 10, cy - boxH / 2 - 2, tokW + 20, boxH, 14);
      ctx.fillStyle = "rgba(45, 212, 191, 0.18)"; ctx.fill();
      ctx.strokeStyle = "rgba(45, 212, 191, 0.65)"; ctx.lineWidth = 2; ctx.stroke();
      ctx.restore();
    }
    ctx.fillStyle = color; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(lay.str, x, cy);
    ctx.restore();
    return { height: lay.height, width: lay.width };
  }

  if (lay.mode === "plain_multi") {
    ctx.save();
    ctx.font = `${weight} ${lay.sz}px ${family}`;
    ctx.fillStyle = color; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    const startY = cy - ((lay.lines.length - 1) * lay.lineH) / 2;
    lay.lines.forEach((ln, idx) => ctx.fillText(ln, x, startY + idx * lay.lineH));
    ctx.restore();
    return { height: lay.height, width: lay.width };
  }

  const { str, lines, lineMetrics, sz, lineGap, height: totalH } = lay;
  const matchedInMatrix = resolveMatrixHighlight(str, highlightToken, lay.fullAst, highlightAlpha);
  let curTop = cy - totalH / 2;

  if (!matchedInMatrix && highlightToken && str.includes(highlightToken) && highlightAlpha > 0 && lines.length === 1) {
    // Soft highlight pill aligned to the line's baseline
    const preIdx = str.indexOf(highlightToken);
    const beforeW = preIdx > 0 ? measureMathFlow(parseRichAST(str.slice(0, preIdx)), sz, maxHeight, weight, family).w : 0;
    const tokM = measureMathFlow(parseRichAST(highlightToken), sz, maxHeight, weight, family);
    if (tokM.w > 0 && beforeW + tokM.w <= lineMetrics[0].w + 16) {
      const lineBaseY = curTop + lineMetrics[0].ascent;
      const boxTop = lineBaseY - tokM.ascent - 6;
      const boxH = Math.max(Math.round(sz * 1.28), Math.round(tokM.ascent + tokM.descent + 12));
      ctx.save();
      ctx.globalAlpha *= highlightAlpha;
      roundRectPath(x + beforeW - 10, boxTop, tokM.w + 20, boxH, 14);
      ctx.fillStyle = "rgba(45, 212, 191, 0.16)"; ctx.fill();
      ctx.strokeStyle = "rgba(45, 212, 191, 0.65)"; ctx.lineWidth = 2; ctx.stroke();
      ctx.restore();
    }
  }

  ctx.save();
  for (let li = 0; li < lines.length; li++) {
    const lm = lineMetrics[li];
    const baselineY = curTop + lm.ascent;
    drawMathFlow(lines[li], x, baselineY, sz, maxHeight, color, weight, family);
    curTop += lm.ascent + lm.descent + lineGap;
  }
  ctx.restore();
  return { height: totalH, width: lay.width };
}

function expandMathTokens(tokens) {
  const expanded = [];
  for (const tok of (tokens || [])) {
    if (tok.kind === "matrix") {
      expanded.push(tok);
    } else if (tok.kind === "math" && hasInlineMatrix(tok.text)) {
      for (const seg of parseRichMathSegments(tok.text)) {
        if (seg.kind === "matrix") expanded.push(seg);
        else expanded.push({ kind: "math", text: seg.text });
      }
    } else {
      expanded.push(tok);
    }
  }
  return expanded;
}

function measureMathTokens(tokens, baseSize, maxHeight = 96) {
  let w = 0;
  for (const tok of tokens) {
    if (tok.kind === "matrix") {
      w += measureMatrixBox(tok, baseSize, maxHeight).totalW + 8;
    } else if (tok.kind === "frac") {
      const fSize = Math.round(baseSize * 0.78);
      ctx.font = `italic ${fSize}px "Cambria Math", Cambria, Georgia, serif`;
      w += Math.max(ctx.measureText(tok.num).width, ctx.measureText(tok.den).width) + 20;
    } else if (tok.kind === "math") {
      if (hasRichMathFeatures(tok.text)) {
        w += measureMathFlow(parseRichAST(tok.text), baseSize, maxHeight, "600", '"Cambria Math", Cambria, Georgia, serif').w;
      } else {
        ctx.font = `600 ${baseSize}px "Cambria Math", Cambria, Georgia, serif`;
        w += ctx.measureText(tok.text).width;
      }
    } else {
      ctx.font = `600 ${Math.round(baseSize * 0.88)}px "Segoe UI", sans-serif`;
      w += ctx.measureText(tok.text).width;
    }
  }
  return w;
}

function drawMathTokens(tokens, x, y, baseSize = 31, color = C.white, maxWidth = 890, maxHeight = 96) {
  const expanded = expandMathTokens(tokens);
  ctx.save();
  let sz = baseSize;
  while (sz > 16 && measureMathTokens(expanded, sz, maxHeight) > maxWidth) {
    sz -= 2;
  }
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  let cx = x;
  for (const tok of expanded) {
    if (tok.kind === "matrix") {
      const w = drawMatrixBox(tok, cx + 4, y, sz, maxHeight, color);
      cx += w + 8;
    } else if (tok.kind === "frac") {
      const fSize = Math.round(sz * 0.78);
      ctx.font = `italic ${fSize}px "Cambria Math", Cambria, Georgia, serif`;
      const nw = ctx.measureText(tok.num).width;
      const dw = ctx.measureText(tok.den).width;
      const fw = Math.max(nw, dw) + 14;
      ctx.fillStyle = color;
      ctx.textAlign = "center";
      ctx.fillText(tok.num, cx + fw / 2, y - sz * 0.44);
      ctx.fillText(tok.den, cx + fw / 2, y + sz * 0.46);
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.0;
      ctx.beginPath();
      ctx.moveTo(cx + 3, y);
      ctx.lineTo(cx + fw - 3, y);
      ctx.stroke();
      ctx.textAlign = "left";
      cx += fw + 6;
    } else if (tok.kind === "math") {
      if (hasRichMathFeatures(tok.text)) {
        const ast = parseRichAST(tok.text);
        const fm = measureMathFlow(ast, sz, maxHeight, "600", '"Cambria Math", Cambria, Georgia, serif');
        const baselineY = y + (fm.ascent - fm.descent) / 2;
        drawMathFlow(ast, cx, baselineY, sz, maxHeight, color, "600", '"Cambria Math", Cambria, Georgia, serif');
        cx += fm.w;
      } else {
        ctx.font = `600 ${sz}px "Cambria Math", Cambria, Georgia, serif`;
        ctx.fillStyle = color;
        ctx.fillText(tok.text, cx, y);
        cx += ctx.measureText(tok.text).width;
      }
    } else {
      ctx.font = `600 ${Math.round(sz * 0.88)}px "Segoe UI", sans-serif`;
      ctx.fillStyle = color;
      ctx.fillText(tok.text, cx, y);
      cx += ctx.measureText(tok.text).width;
    }
  }
  ctx.restore();
}

function drawCheckmark(cx, cy, r, p) {
  ctx.save();
  ctx.strokeStyle = C.emerald;
  ctx.lineWidth = 4.5;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * easeOutCubic(clamp(p * 1.6)));
  ctx.stroke();
  const cp = easeOutCubic(clamp((p - 0.25) / 0.75));
  if (cp > 0) {
    const p1 = [cx - r * 0.42, cy + r * 0.04];
    const p2 = [cx - r * 0.10, cy + r * 0.36];
    const p3 = [cx + r * 0.46, cy - r * 0.32];
    ctx.beginPath();
    ctx.moveTo(p1[0], p1[1]);
    if (cp < 0.4) {
      const k = cp / 0.4;
      ctx.lineTo(p1[0] + (p2[0] - p1[0]) * k, p1[1] + (p2[1] - p1[1]) * k);
    } else {
      const k = (cp - 0.4) / 0.6;
      ctx.lineTo(p2[0], p2[1]);
      ctx.lineTo(p2[0] + (p3[0] - p2[0]) * k, p2[1] + (p3[1] - p2[1]) * k);
    }
    ctx.stroke();
  }
  ctx.restore();
}

function drawArrow(x1, y1, x2, y2, color, lw = 3, head = 13, p = 1, dashed = false) {
  if (p <= 0.01) return;
  const ex = x1 + (x2 - x1) * p, ey = y1 + (y2 - y1) * p;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = lw;
  ctx.lineCap = "round";
  if (dashed) ctx.setLineDash([8, 7]);
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(ex, ey);
  ctx.stroke();
  ctx.setLineDash([]);
  if (p > 0.2) {
    const ang = Math.atan2(y2 - y1, x2 - x1);
    ctx.beginPath();
    ctx.moveTo(ex, ey);
    ctx.lineTo(ex - head * Math.cos(ang - 0.42), ey - head * Math.sin(ang - 0.42));
    ctx.lineTo(ex - head * Math.cos(ang + 0.42), ey - head * Math.sin(ang + 0.42));
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();
}

function formatSourcePill(sources) {
  if (!sources || !sources.length) return "";
  if (sources.length === 1) {
    const s = sources[0];
    return `CBSE ${s.year}  •  Set ${s.paper_code}  •  Q${s.question_number}`;
  }
  const s0 = sources[0];
  return `CBSE ${s0.year} • ${s0.paper_code} Q${s0.question_number}  (+${sources.length - 1} repeats)`;
}

function drawIntro(scene, t) {
  const lt = t - scene.start;
  const exit = prog(t, scene.end - 0.40, 0.40);
  const alpha = 1 - easeInOutQuart(exit);
  const scale = 1 + 0.03 * easeInOutQuart(exit);

  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.translate(W / 2, H / 2);
  ctx.scale(scale, scale);
  ctx.translate(-W / 2, -H / 2);

  const ringP = easeOutExpo(prog(lt, 0.0, 1.0));
  ctx.save();
  ctx.translate(W / 2, H / 2);
  ctx.strokeStyle = IS_BLACKBOARD ? "rgba(34, 243, 255, 0.22)" : "rgba(45, 212, 191, 0.14)";
  ctx.lineWidth = 2.4;
  ctx.beginPath(); ctx.arc(0, 0, 355 * ringP, 0, Math.PI * 2); ctx.stroke();
  ctx.strokeStyle = IS_BLACKBOARD ? "rgba(255, 228, 77, 0.22)" : "rgba(251, 191, 36, 0.12)";
  ctx.setLineDash([14, 20]);
  ctx.rotate(lt * 0.18);
  ctx.beginPath(); ctx.arc(0, 0, 420 * ringP, 0, Math.PI * 2); ctx.stroke();
  ctx.restore();

  const p0 = easeOutCubic(prog(lt, 0.08, 0.55));
  ctx.save();
  ctx.globalAlpha = alpha * p0;
  const badgeFont = '700 28px Consolas, monospace';
  ctx.font = badgeFont;
  const bw = ctx.measureText(scene.data.badge).width + 60;
  drawPill((W - bw) / 2, 232 + (1 - p0) * 26, scene.data.badge, C.gold, C.goldBg, badgeFont, 30, 58);
  ctx.restore();

  const p1 = easeOutCubic(prog(lt, 0.25, 0.55));
  ctx.save();
  ctx.globalAlpha = alpha * p1;
  const tagText = scene.data.chapter_tag || "";
  const tagSz = fitFontSize(tagText, 1720, "700", 40, 28, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${tagSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(tagText, W / 2, 376 + (1 - p1) * 24);
  ctx.restore();

  const p2 = easeOutExpo(prog(lt, 0.35, 0.70));
  ctx.save();
  ctx.globalAlpha = alpha * p2;
  const titleText = scene.data.title || "";
  const titleSz = fitFontSize(titleText, 1740, "700", 140, 84, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.white;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.shadowColor = "rgba(45, 212, 191, 0.24)";
  ctx.shadowBlur = 36;
  ctx.fillText(titleText, W / 2, 526 + (1 - p2) * 38);
  ctx.restore();

  const p3 = easeOutExpo(prog(lt, 0.55, 0.65));
  const barW = 640 * p3;
  const lg = ctx.createLinearGradient(W / 2 - barW / 2, 0, W / 2 + barW / 2, 0);
  lg.addColorStop(0, C.teal);
  lg.addColorStop(1, C.gold);
  ctx.fillStyle = lg;
  roundRectPath(W / 2 - barW / 2, 634, barW, 7, 4);
  ctx.fill();

  const p4 = easeOutCubic(prog(lt, 0.72, 0.60));
  ctx.save();
  ctx.globalAlpha = alpha * p4;
  const taglineText = scene.data.tagline || "";
  const tlSz = fitFontSize(taglineText, 1740, "500", 42, 28, '"Segoe UI", sans-serif');
  ctx.font = `500 ${tlSz}px "Segoe UI", sans-serif`;
  ctx.fillStyle = C.muted;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(taglineText, W / 2, 722 + (1 - p4) * 20);
  ctx.restore();
  ctx.restore();
}

function drawSection(scene, t) {
  const lt = t - scene.start;
  const pIn = easeOutExpo(prog(lt, 0, 0.55));
  const pOut = 1 - easeInOutQuart(prog(t, scene.end - 0.35, 0.35));
  ctx.save();
  ctx.globalAlpha = pIn * pOut;
  const tag = scene.data.badge || "SECTION";
  const badgeFont = '700 26px Consolas, monospace';
  ctx.font = badgeFont;
  const bw = ctx.measureText(tag).width + 56;
  drawPill((W - bw) / 2, 290 + (1 - pIn) * 20, tag, C.teal, C.tealGlow, badgeFont, 28, 54);
  const titleText = scene.data.title || "";
  const titleSz = fitFontSize(titleText, 1740, "700", 108, 68, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.white;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(titleText, W / 2, 466 + (1 - pIn) * 28);
  if (scene.data.subtitle) {
    const subSz = fitFontSize(scene.data.subtitle, 1720, "500", 38, 26, '"Segoe UI", sans-serif');
    ctx.font = `500 ${subSz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.muted;
    ctx.fillText(scene.data.subtitle, W / 2, 575 + (1 - pIn) * 20);
  }
  ctx.restore();
}

// ============================================================
// DIAGRAM 1: Animated Ray Graph y = 4x + 3 on [0, infinity)
// ============================================================
function drawLinearRayGraph(scene, t, bx, by, bw, bh) {
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  ctx.font = '700 22px "Bahnschrift", "Segoe UI", sans-serif';
  ctx.fillStyle = C.teal;
  ctx.textAlign = "left";
  ctx.fillText(scene.data.diagram.title, bx + 32, by + 44);

  const beats = scene.beats;
  const tProof = t - scene.proof_start;
  const b0 = beats[0], b1 = beats[1] || b0, b2 = beats[2] || b1;

  const px = bx + 64, py = by + 95, pw = bw - 110, ph = bh - 195;
  const xMin = -2.5, xMax = 4.0, yMin = -3.5, yMax = 16.5;
  const sx = x => px + ((x - xMin) / (xMax - xMin)) * pw;
  const sy = y => py + ph - ((y - yMin) / (yMax - yMin)) * ph;

  ctx.save();
  roundRectPath(px - 10, py - 10, pw + 20, ph + 20, 14);
  ctx.fillStyle = "rgba(7, 11, 24, 0.72)";
  ctx.fill();
  ctx.clip();

  ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
  ctx.lineWidth = 1;
  for (let gx = -2; gx <= 4; gx++) {
    ctx.beginPath(); ctx.moveTo(sx(gx), py); ctx.lineTo(sx(gx), py + ph); ctx.stroke();
  }
  for (let gy = -2; gy <= 16; gy += 2) {
    ctx.beginPath(); ctx.moveTo(px, sy(gy)); ctx.lineTo(px + pw, sy(gy)); ctx.stroke();
  }

  const pGap = easeOutCubic(prog(t, b1.start + 0.35, 0.9));
  if (pGap > 0) {
    const pulse = 0.14 + 0.05 * Math.sin((t - b1.start) * 3.5);
    ctx.fillStyle = `rgba(251, 113, 133, ${pulse * pGap})`;
    ctx.fillRect(px, sy(3), pw, sy(yMin) - sy(3));
    ctx.save();
    ctx.strokeStyle = `rgba(251, 191, 36, ${0.85 * pGap})`;
    ctx.lineWidth = 2;
    ctx.setLineDash([8, 6]);
    ctx.beginPath(); ctx.moveTo(px, sy(3)); ctx.lineTo(px + pw, sy(3)); ctx.stroke();
    ctx.restore();
    ctx.font = '700 20px "Segoe UI", sans-serif';
    ctx.fillStyle = `rgba(251, 113, 133, ${pGap})`;
    ctx.textAlign = "right";
    ctx.fillText("Missed Codomain: (−∞, 3)", px + pw - 16, sy(-2.1));
  }

  const pAxes = easeOutExpo(prog(tProof, 0.05, 0.75));
  const ox = sx(0), oy = sy(0);
  drawArrow(ox - (ox - px) * pAxes, oy, ox + (px + pw - ox) * pAxes, oy, "#94A3B8", 2.2, 10, 1);
  drawArrow(ox, oy + (py + ph - oy) * pAxes, ox, oy - (oy - py) * pAxes, "#94A3B8", 2.2, 10, 1);

  if (pAxes > 0.6) {
    ctx.font = 'italic 20px "Cambria Math", serif';
    ctx.fillStyle = C.muted;
    ctx.textAlign = "left";
    ctx.fillText("x", px + pw - 22, oy - 12);
    ctx.fillText("y", ox + 12, py + 20);
    ctx.font = '600 16px Consolas, monospace';
    ctx.fillStyle = C.dim;
    for (const gx of [-1, 1, 2, 3]) {
      ctx.fillText(String(gx), sx(gx) - 5, oy + 22);
    }
    for (const gy of [3, 7, 11, 15]) {
      ctx.textAlign = "right";
      ctx.fillText(String(gy), ox - 10, sy(gy) + 5);
    }
  }

  const pDom = easeOutCubic(prog(tProof, 0.45, 0.8));
  if (pDom > 0) {
    ctx.save();
    ctx.strokeStyle = C.teal;
    ctx.lineWidth = 6;
    ctx.shadowColor = C.teal;
    ctx.shadowBlur = 14;
    ctx.beginPath();
    ctx.moveTo(ox, oy);
    ctx.lineTo(ox + (px + pw - ox - 14) * pDom, oy);
    ctx.stroke();
    ctx.fillStyle = C.teal;
    ctx.beginPath(); ctx.arc(ox, oy, 7, 0, Math.PI * 2); ctx.fill();
    ctx.restore();
    ctx.font = '700 18px "Segoe UI", sans-serif';
    ctx.fillStyle = C.teal;
    ctx.textAlign = "right";
    ctx.fillText("Domain: [0, ∞)", px + pw - 16, oy + 26);
  }

  const pCounter = easeOutCubic(prog(t, b2.start + 0.25, 0.9));
  if (pCounter > 0) {
    ctx.save();
    ctx.strokeStyle = `rgba(251, 113, 133, ${0.72 * pCounter})`;
    ctx.lineWidth = 3;
    ctx.setLineDash([7, 7]);
    const ex = 0 + (-1.35) * pCounter;
    const ey = 4 * ex + 3;
    ctx.beginPath();
    ctx.moveTo(sx(0), sy(3));
    ctx.lineTo(sx(ex), sy(ey));
    ctx.stroke();
    ctx.restore();
  }

  const pRay = easeOutExpo(prog(tProof, 0.70, 1.1));
  if (pRay > 0) {
    const xEnd = 3.25 * pRay;
    const yEnd = 4 * xEnd + 3;
    ctx.save();
    ctx.strokeStyle = C.teal;
    ctx.lineWidth = 5;
    ctx.shadowColor = C.teal;
    ctx.shadowBlur = 18;
    ctx.beginPath();
    ctx.moveTo(sx(0), sy(3));
    ctx.lineTo(sx(xEnd), sy(yEnd));
    ctx.stroke();
    ctx.fillStyle = C.white;
    ctx.beginPath(); ctx.arc(sx(0), sy(3), 7.5, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = C.teal; ctx.lineWidth = 3; ctx.stroke();
    ctx.fillStyle = C.teal;
    ctx.beginPath(); ctx.arc(sx(xEnd), sy(yEnd), 6, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    if (pRay > 0.55) {
      // Positioned cleanly to the left of the ray so it never crosses the line
      drawPill(sx(0.45), sy(13.8), "y = 4x + 3", C.white, "rgba(15, 23, 42, 0.90)", '700 22px "Cambria Math", serif', 16, 40);
      ctx.font = '600 18px Consolas, monospace';
      ctx.fillStyle = C.gold;
      ctx.textAlign = "left";
      ctx.fillText("(0, 3)", sx(0) + 14, sy(3) - 12);
    }
  }

  const pHltIn = easeOutCubic(prog(t, b0.start + 1.8, 0.5));
  const pHltOut = 1 - easeOutCubic(prog(t, b1.start - 0.1, 0.45));
  const hltAlpha = pHltIn * pHltOut;
  if (hltAlpha > 0.02) {
    const sweep = 0.5 + 0.5 * Math.sin((t - b0.start - 1.8) * 1.9);
    const yTest = 5.2 + sweep * 7.5;
    const xHit = (yTest - 3) / 4;
    ctx.save();
    ctx.globalAlpha = hltAlpha;
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 2.5;
    ctx.setLineDash([10, 7]);
    ctx.beginPath(); ctx.moveTo(px, sy(yTest)); ctx.lineTo(px + pw, sy(yTest)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = C.emerald;
    ctx.shadowColor = C.emerald; ctx.shadowBlur = 16;
    ctx.beginPath(); ctx.arc(sx(xHit), sy(yTest), 9, 0, Math.PI * 2); ctx.fill();
    drawPill(px + pw - 265, sy(yTest) - 46, "1 hit only → One-One ✓", C.emerald, "rgba(6, 78, 59, 0.88)", '700 17px "Segoe UI", sans-serif', 14, 34);
    ctx.restore();
  }

  const pX = easeOutBack(prog(t, b2.start + 0.95, 0.6));
  if (pX > 0.01) {
    const hx = sx(-0.75), hy = sy(0);
    ctx.save();
    ctx.translate(hx, hy);
    ctx.scale(pX, pX);
    ctx.fillStyle = C.coral;
    ctx.shadowColor = C.coral; ctx.shadowBlur = 18;
    ctx.beginPath(); ctx.arc(0, 0, 14, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = C.white; ctx.lineWidth = 3.2; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(-6, -6); ctx.lineTo(6, 6); ctx.moveTo(6, -6); ctx.lineTo(-6, 6); ctx.stroke();
    ctx.restore();
    drawPill(px + 14, sy(0) - 56, "x = −3/4  ∉  [0, ∞)  ✕", C.coral, "rgba(136, 19, 55, 0.90)", '700 18px Consolas, monospace', 14, 36);
  }

  ctx.restore();

  const barY = by + bh - 76;
  const ontoReady = prog(t, b1.start + 0.8, 0.5);
  drawPill(bx + 36, barY, "One-One: YES ✓", C.emerald, C.emeraldBg, '700 19px "Segoe UI", sans-serif', 18, 44);
  if (ontoReady > 0) {
    ctx.save();
    ctx.globalAlpha = ontoReady;
    drawPill(bx + 260, barY, "Range = [3, ∞) ≠ ℝ  →  Onto: NO ✕", C.coral, C.coralBg, '700 19px "Segoe UI", sans-serif', 18, 44);
    ctx.restore();
  }
}

// ============================================================
// DIAGRAM 2: Animated 11 Singleton Equivalence Classes
// ============================================================
function drawSingletonDiagram(scene, t, bx, by, bw, bh) {
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  ctx.font = '700 22px "Bahnschrift", "Segoe UI", sans-serif';
  ctx.fillStyle = C.teal;
  ctx.textAlign = "left";
  ctx.fillText(scene.data.diagram.title, bx + 32, by + 44);

  const beats = scene.beats;
  const b0 = beats[0], b1 = beats[1] || b0, b2 = beats[2] || b1;
  const tProof = t - scene.proof_start;

  const nodes = [];
  const rows = [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10]];
  rows.forEach((row, r) => {
    const gapX = 162;
    const totalW = (row.length - 1) * gapX;
    const startX = bx + bw / 2 - totalW / 2;
    const cy = by + 178 + r * 172;
    row.forEach((val, c) => nodes.push({ val, x: startX + c * gapX, y: cy }));
  });

  const pCrossIn = easeOutCubic(prog(t, b0.start + 1.0, 0.4));
  const pCrossOut = 1 - easeOutCubic(prog(t, b1.start - 0.1, 0.4));
  const crossAlpha = pCrossIn * pCrossOut;
  if (crossAlpha > 0.02) {
    const n2 = nodes[2], n5 = nodes[5];
    ctx.save();
    ctx.globalAlpha = crossAlpha;
    drawArrow(n2.x - 18, n2.y + 24, n5.x + 18, n5.y - 24, C.coral, 3.2, 12, pCrossIn, true);
    const mx = (n2.x + n5.x) / 2, my = (n2.y + n5.y) / 2;
    drawPill(mx - 62, my - 18, "2 ≠ 5  ✕", C.coral, "rgba(136, 19, 55, 0.92)", '700 18px Consolas, monospace', 14, 34);
    ctx.restore();
  }

  let counted = 0;
  nodes.forEach((node, idx) => {
    const pNode = easeOutBack(prog(tProof, 0.08 + idx * 0.055, 0.42));
    if (pNode <= 0.01) return;

    const pLoop = easeOutCubic(prog(t, b0.start + 0.55 + idx * 0.08, 0.55));
    const pBubble = easeOutBack(prog(t, b1.start + 0.12 + idx * 0.14, 0.48));
    if (pBubble > 0.45) counted++;

    const isZeroTrap = node.val === 0 && t >= b2.start;
    const zeroPulse = isZeroTrap ? 0.5 + 0.5 * Math.sin((t - b2.start) * 5.5) : 0;

    ctx.save();
    ctx.translate(node.x, node.y);
    ctx.scale(pNode, pNode);

    if (pBubble > 0.01) {
      ctx.save();
      ctx.scale(pBubble, pBubble);
      const borderCol = isZeroTrap ? C.gold : C.emerald;
      const bgCol = isZeroTrap ? `rgba(251, 191, 36, ${0.18 + 0.10 * zeroPulse})` : "rgba(16, 185, 129, 0.13)";
      drawCard(-64, -58, 128, 118, 22, bgCol, borderCol, isZeroTrap ? 2.8 : 1.8, false);
      ctx.font = '700 17px Consolas, monospace';
      ctx.fillStyle = borderCol;
      ctx.textAlign = "center";
      ctx.fillText(`{${node.val}}`, 0, 44);
      ctx.restore();
    }

    if (pLoop > 0.01) {
      ctx.save();
      ctx.strokeStyle = isZeroTrap ? C.gold : C.teal;
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      const startA = Math.PI * 0.85;
      ctx.arc(0, -34, 17, startA, startA + Math.PI * 1.45 * pLoop);
      ctx.stroke();
      ctx.restore();
    }

    ctx.fillStyle = isZeroTrap ? "#422006" : C.panelSolid;
    ctx.strokeStyle = isZeroTrap ? C.gold : C.teal;
    ctx.lineWidth = isZeroTrap ? 3.2 : 2.4;
    if (isZeroTrap) { ctx.shadowColor = C.gold; ctx.shadowBlur = 18; }
    ctx.beginPath(); ctx.arc(0, -4, 26, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.shadowBlur = 0;

    ctx.font = '700 26px "Cambria Math", serif';
    ctx.fillStyle = C.white;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(node.val), 0, -3);

    if (isZeroTrap && t >= b2.start + 0.3) {
      drawPill(-58, -90, "Include 0!", C.gold, "rgba(66, 32, 6, 0.94)", '700 15px "Segoe UI", sans-serif', 12, 28);
    }
    ctx.restore();
  });

  const cw = bw - 72, cx = bx + 36, cy = by + bh - 122;
  const pCount = easeOutCubic(prog(t, b1.start + 0.1, 0.5));
  ctx.save();
  ctx.globalAlpha = Math.max(0.25, pCount);
  const doneAll = counted === 11 && t >= b2.start;
  drawCard(cx, cy, cw, 92, 18, doneAll ? C.emeraldBg : C.panelSoft, doneAll ? C.emerald : C.border, doneAll ? 2.2 : 1.4, false);
  ctx.font = '600 20px "Segoe UI", sans-serif';
  ctx.fillStyle = C.muted;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("EQUIVALENCE CLASSES COUNTED", cx + 28, cy + 30);
  ctx.font = '700 24px "Cambria Math", serif';
  ctx.fillStyle = t >= b2.start ? C.gold : C.white;
  ctx.fillText(t >= b2.start ? "10 − 0 + 1  =  11 singleton classes ✓" : "Each element x maps only to itself", cx + 28, cy + 64);
  ctx.font = '700 54px "Bahnschrift", Consolas, monospace';
  ctx.fillStyle = doneAll ? C.emerald : C.teal;
  ctx.textAlign = "right";
  ctx.fillText(`${counted} / 11`, cx + cw - 28, cy + 48);
  ctx.restore();
}

// ============================================================
// DIAGRAM 3 (Reusable): Parameterized Domain -> Codomain Mapping
// ============================================================
function drawMappingArrows(scene, t, bx, by, bw, bh) {
  const d = scene.data.diagram;
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  ctx.font = '700 22px "Bahnschrift", "Segoe UI", sans-serif';
  ctx.fillStyle = C.teal;
  ctx.textAlign = "left";
  ctx.fillText(d.title || "Mapping Diagram", bx + 32, by + 44);

  const tProof = t - scene.proof_start;
  const left = d.left || [], right = d.right || [], pairs = d.pairs || [];
  const missedRight = new Set(d.missed_right || []);
  const hitHighlightLeft = new Set(d.highlight_left || []);
  const lx = bx + 185, rx = bx + bw - 185, oy = by + 392;

  ctx.save();
  ctx.fillStyle = C.rowEven;
  ctx.strokeStyle = C.teal; ctx.lineWidth = 2.2;
  ctx.beginPath(); ctx.ellipse(lx, oy, 118, 246, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.strokeStyle = C.indigo;
  ctx.beginPath(); ctx.ellipse(rx, oy, 118, 246, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.font = '700 21px "Segoe UI", sans-serif';
  ctx.textAlign = "center";
  ctx.fillStyle = C.teal; ctx.fillText(d.left_label || "Domain", lx, by + 116);
  ctx.fillStyle = C.indigo; ctx.fillText(d.right_label || "Codomain", rx, by + 116);
  ctx.restore();

  const span = 320;
  const lPos = left.map((v, i) => ({ v, i, side: "L", x: lx, y: oy - span / 2 + (left.length > 1 ? i * (span / (left.length - 1)) : span / 2) }));
  const rPos = right.map((v, i) => ({ v, i, side: "R", x: rx, y: oy - span / 2 + (right.length > 1 ? i * (span / (right.length - 1)) : span / 2) }));

  pairs.forEach((pair, idx) => {
    const a = lPos[pair[0]], b = rPos[pair[1]];
    if (!a || !b) return;
    const p = easeOutCubic(prog(tProof, 0.4 + idx * 0.25, 0.65));
    const kind = pair[2] || "ok";
    const col = kind === "missed" ? C.coral : kind === "gold" ? C.gold : C.emerald;
    drawArrow(a.x + 34, a.y, b.x - 34, b.y, col, 3, 12, p, kind === "missed");
  });

  const pMiss = easeOutCubic(prog(tProof, 1.4, 0.6));
  [...lPos, ...rPos].forEach((n, idx) => {
    const p = easeOutBack(prog(tProof, 0.1 + idx * 0.06, 0.45));
    const isMissed = n.side === "R" && missedRight.has(n.i) && pMiss > 0.01;
    const isHiL = n.side === "L" && hitHighlightLeft.has(n.i) && pMiss > 0.01;
    ctx.save();
    ctx.translate(n.x, n.y);
    ctx.scale(p, p);
    ctx.fillStyle = isMissed ? "rgba(136, 19, 55, 0.85)" : isHiL ? "rgba(66, 32, 6, 0.88)" : C.panelSolid;
    ctx.strokeStyle = isMissed ? C.coral : isHiL ? C.gold : C.white;
    ctx.lineWidth = (isMissed || isHiL) ? 3.0 : 2.0;
    if (isMissed) { ctx.shadowColor = C.coral; ctx.shadowBlur = 14 * pMiss; }
    ctx.beginPath(); ctx.arc(0, 0, 27, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.shadowBlur = 0;
    const nStr = String(n.v);
    ctx.font = `700 ${nStr.length > 3 ? 17 : 22}px "Cambria Math", serif`;
    ctx.fillStyle = C.white;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(nStr, 0, 1);
    if (isMissed) {
      ctx.font = '700 15px Consolas, monospace';
      ctx.fillStyle = C.coral;
      ctx.textAlign = "left";
      ctx.fillText("✕", 34, 1);
    }
    ctx.restore();
  });

  if (d.status_pills && d.status_pills.length) {
    let px = bx + 32;
    const barY = by + bh - 82;
    d.status_pills.forEach((sp, i) => {
      const col = sp.color === "emerald" ? C.emerald : sp.color === "coral" ? C.coral : sp.color === "gold" ? C.gold : C.teal;
      const bg = sp.color === "emerald" ? C.emeraldBg : sp.color === "coral" ? C.coralBg : sp.color === "gold" ? C.goldBg : C.tealGlow;
      const pPill = easeOutCubic(prog(tProof, 0.8 + i * 0.5, 0.5));
      if (pPill > 0.01) {
        ctx.save(); ctx.globalAlpha = pPill;
        const w = drawPill(px, barY, sp.text, col, bg, '700 18px "Segoe UI", sans-serif', 16, 40);
        px += w + 14;
        ctx.restore();
      }
    });
  } else if (d.caption) {
    const fz = fitFontSize(d.caption, bw - 64, "500", 20, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${fz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.muted; ctx.textAlign = "center";
    ctx.fillText(d.caption, bx + bw / 2, by + bh - 44);
  }
}

// ============================================================
// DIAGRAM 4 (Reusable): Parameterized Cartesian Function Graph
// ============================================================
function graphColor(name) {
  if (name === "coral") return C.coral;
  if (name === "gold") return C.gold;
  if (name === "emerald") return C.emerald;
  if (name === "indigo") return C.indigo;
  if (name === "muted") return C.muted;
  return C.teal;
}

function evalCurve(curve, x) {
  const a = curve.a ?? 1, b = curve.b ?? 0, c = curve.c ?? 0, d = curve.d ?? 0;
  if (curve.expr === "linear") return a * x + b;
  if (curve.expr === "quad") return a * x * x + b * x + c;
  if (curve.expr === "cubic") return a * x * x * x + b * x * x + c * x + d;
  if (curve.expr === "exp_log") return x > 0.001 ? Math.exp(x) + Math.log(x) : NaN;
  const k = curve.b ?? 1;
  const u = k * x + c;
  if (curve.expr === "sin") return a * Math.sin(u) + d;
  if (curve.expr === "cos") return a * Math.cos(u) + d;
  if (curve.expr === "tan") return Math.abs(Math.cos(u)) > 1e-3 ? a * Math.tan(u) + d : NaN;
  if (curve.expr === "asin") return (u >= -1 && u <= 1) ? a * Math.asin(u) + d : NaN;
  if (curve.expr === "acos") return (u >= -1 && u <= 1) ? a * Math.acos(u) + d : NaN;
  if (curve.expr === "atan") return a * Math.atan(u) + d;
  if (curve.expr === "acot") return a * (Math.PI / 2 - Math.atan(u)) + d;
  if (curve.expr === "asec") return Math.abs(u) >= 1 ? a * Math.acos(1 / u) + d : NaN;
  if (curve.expr === "asec_neg") return Math.abs(u) >= 1 ? a * (-Math.acos(1 / u)) + d : NaN;
  if (curve.expr === "acsc") return Math.abs(u) >= 1 ? a * Math.asin(1 / u) + d : NaN;
  return a * x + b;
}

function drawMiniGraph(mg, bx, by, bw, bh, alpha) {
  if (!mg || alpha <= 0.01) return;
  const [xMin, xMax] = mg.x_range || [-2, 2];
  const [yMin, yMax] = mg.y_range || [-2, 2];
  const px = bx + 44, py = by + 22, pw = bw - 68, ph = bh - 46;
  const sx = x => px + ((x - xMin) / (xMax - xMin)) * pw;
  const sy = y => py + ph - ((y - yMin) / (yMax - yMin)) * ph;

  ctx.save();
  ctx.globalAlpha = alpha;
  roundRectPath(bx, by, bw, bh, 16);
  ctx.fillStyle = "rgba(7, 11, 24, 0.88)";
  ctx.fill();
  ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
  ctx.lineWidth = 1.5;
  ctx.stroke();

  roundRectPath(px - 6, py - 6, pw + 12, ph + 12, 10);
  ctx.clip();

  const ox = clamp(sx(0), px, px + pw), oy = clamp(sy(0), py, py + ph);
  drawArrow(px, oy, px + pw, oy, "#94A3B8", 1.8, 8, 1);
  drawArrow(ox, py + ph, ox, py, "#94A3B8", 1.8, 8, 1);

  ctx.font = 'italic 16px "Cambria Math", serif'; ctx.fillStyle = C.muted; ctx.textAlign = "left";
  ctx.fillText("x", px + pw - 14, oy - 8);
  ctx.fillText("y", ox + 8, py + 14);

  const xTicks = mg.x_ticks || [];
  const yTicks = mg.y_ticks || [];
  const xLabels = mg.x_tick_labels || [];
  const yLabels = mg.y_tick_labels || [];
  ctx.font = '600 13px Consolas, monospace'; ctx.fillStyle = "#CBD5E1";
  xTicks.forEach((gx, idx) => {
    if (Math.abs(gx) < 1e-6) return;
    const lbl = xLabels[idx] !== undefined ? xLabels[idx] : String(gx);
    ctx.textAlign = "center";
    ctx.fillText(lbl, sx(gx), Math.min(py + ph - 4, oy + 16));
  });
  yTicks.forEach((gy, idx) => {
    if (Math.abs(gy) < 1e-6) return;
    const lbl = yLabels[idx] !== undefined ? yLabels[idx] : String(gy);
    ctx.textAlign = "right";
    ctx.fillText(lbl, Math.max(px + 34, ox - 6), sy(gy) + 4);
  });

  (mg.asymptotes_y || []).forEach(as => {
    ctx.save();
    ctx.strokeStyle = graphColor(as.color || "gold");
    ctx.globalAlpha = alpha * 0.72;
    ctx.lineWidth = 1.6; ctx.setLineDash([6, 5]);
    ctx.beginPath(); ctx.moveTo(px, sy(as.y)); ctx.lineTo(px + pw, sy(as.y)); ctx.stroke();
    ctx.restore();
  });

  const curves = mg.curves || (mg.curve ? [mg.curve] : []);
  curves.forEach(cv => {
    const cStart = cv.x_start ?? xMin;
    const cEnd = cv.x_end ?? xMax;
    const steps = 220;
    const col = graphColor(cv.color || "teal");
    ctx.save();
    ctx.strokeStyle = col; ctx.lineWidth = cv.width || 3.4;
    if (cv.dashed) ctx.setLineDash([7, 5]);
    ctx.shadowColor = col; ctx.shadowBlur = cv.dashed ? 0 : 10;
    ctx.beginPath();
    let started = false, prevY = null;
    for (let i = 0; i <= steps; i++) {
      const xv = cStart + (cEnd - cStart) * (i / steps);
      const yv = evalCurve(cv, xv);
      if (!Number.isFinite(yv) || yv < yMin - 10 || yv > yMax + 10) {
        started = false; prevY = null; continue;
      }
      if (prevY !== null && Math.abs(yv - prevY) > (yMax - yMin) * 0.45) started = false;
      if (!started) { ctx.moveTo(sx(xv), sy(yv)); started = true; }
      else ctx.lineTo(sx(xv), sy(yv));
      prevY = yv;
    }
    ctx.stroke();
    ctx.restore();
  });

  (mg.points || []).forEach(pt => {
    const col = graphColor(pt.color || "gold");
    const cx = sx(pt.x), cy = sy(pt.y);
    ctx.save();
    ctx.fillStyle = col;
    ctx.beginPath(); ctx.arc(cx, cy, 4.8, 0, Math.PI * 2); ctx.fill();
    if (pt.label) {
      ctx.font = '700 13px Consolas, monospace'; ctx.fillStyle = col;
      ctx.textAlign = pt.align || "left";
      ctx.fillText(pt.label, cx + (pt.dx ?? 7), cy + (pt.dy ?? -7));
    }
    ctx.restore();
  });

  ctx.restore();
}

function drawFunctionGraph(scene, t, bx, by, bw, bh) {
  const d = scene.data.diagram || {};
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  const titleSz = fitFontSize(d.title || "Visual Graph", bw - 64, "700", 22, 17, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal; ctx.textAlign = "left";
  ctx.fillText(d.title || "Visual Graph", bx + 32, by + 44);

  const beats = scene.beats || [];
  const b0 = beats[0] || { start: scene.proof_start };
  const b1 = beats[1] || b0;
  const b2 = beats[2] || b1;
  const tProof = t - scene.proof_start;

  const px = bx + 64, py = by + 90, pw = bw - 104, ph = bh - 196;
  const [xMin, xMax] = d.x_range || [-3, 5];
  const [yMin, yMax] = d.y_range || [-3, 10];
  const sx = x => px + ((x - xMin) / (xMax - xMin)) * pw;
  const sy = y => py + ph - ((y - yMin) / (yMax - yMin)) * ph;

  ctx.save();
  roundRectPath(px - 10, py - 10, pw + 20, ph + 20, 14);
  ctx.fillStyle = "rgba(7, 11, 24, 0.75)";
  ctx.fill();
  ctx.clip();

  // Subtle grid
  ctx.strokeStyle = "rgba(148, 163, 184, 0.09)"; ctx.lineWidth = 1;
  const xTicks = d.x_ticks || [];
  const yTicks = d.y_ticks || [];
  for (const gx of xTicks) {
    ctx.beginPath(); ctx.moveTo(sx(gx), py); ctx.lineTo(sx(gx), py + ph); ctx.stroke();
  }
  for (const gy of yTicks) {
    ctx.beginPath(); ctx.moveTo(px, sy(gy)); ctx.lineTo(px + pw, sy(gy)); ctx.stroke();
  }

  // Missed vertical / horizontal bands
  const pGap = easeOutCubic(prog(t, b1.start + 0.25, 0.85));
  if (pGap > 0) {
    const pulse = 0.14 + 0.04 * Math.sin((t - b1.start) * 3.5);
    if (d.missed_y_below !== undefined) {
      const yCut = sy(d.missed_y_below);
      ctx.fillStyle = `rgba(251, 113, 133, ${pulse * pGap})`;
      ctx.fillRect(px, yCut, pw, py + ph - yCut);
      ctx.save();
      ctx.strokeStyle = `rgba(251, 191, 36, ${0.85 * pGap})`; ctx.lineWidth = 2; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(px, yCut); ctx.lineTo(px + pw, yCut); ctx.stroke();
      ctx.restore();
      if (d.missed_y_label) {
        ctx.font = '700 18px "Segoe UI", sans-serif'; ctx.fillStyle = `rgba(251, 113, 133, ${pGap})`;
        ctx.textAlign = "right";
        ctx.fillText(d.missed_y_label, px + pw - 14, Math.min(py + ph - 16, yCut + 34));
      }
    }
    if (d.missed_y_band) {
      const [yLo, yHi] = d.missed_y_band;
      ctx.fillStyle = `rgba(251, 113, 133, ${(pulse + 0.06) * pGap})`;
      ctx.fillRect(px, sy(yHi), pw, sy(yLo) - sy(yHi));
      ctx.save();
      ctx.strokeStyle = `rgba(251, 191, 36, ${0.85 * pGap})`; ctx.lineWidth = 2; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(px, sy(yHi)); ctx.lineTo(px + pw, sy(yHi)); ctx.stroke();
      ctx.restore();
      if (d.missed_y_label) {
        ctx.font = '700 17px "Segoe UI", sans-serif'; ctx.fillStyle = `rgba(251, 113, 133, ${pGap})`;
        ctx.textAlign = "right";
        ctx.fillText(d.missed_y_label, px + pw - 14, (sy(yLo) + sy(yHi)) / 2 + 5);
      }
    }
    if (d.missed_x_below !== undefined) {
      const xCut = sx(d.missed_x_below);
      ctx.fillStyle = `rgba(251, 113, 133, ${pulse * pGap})`;
      ctx.fillRect(px, py, Math.max(0, xCut - px), ph);
      ctx.save();
      ctx.strokeStyle = `rgba(251, 113, 133, ${0.85 * pGap})`; ctx.lineWidth = 2.4; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(xCut, py); ctx.lineTo(xCut, py + ph); ctx.stroke();
      ctx.restore();
      if (d.missed_x_label) {
        ctx.font = '700 18px "Segoe UI", sans-serif'; ctx.fillStyle = `rgba(251, 113, 133, ${pGap})`;
        ctx.textAlign = "left";
        ctx.fillText(d.missed_x_label, px + 14, py + 42);
      }
    }
  }

  // Axes
  const pAxes = easeOutExpo(prog(tProof, 0.05, 0.7));
  const ox = clamp(sx(0), px, px + pw), oy = clamp(sy(0), py, py + ph);
  drawArrow(ox - (ox - px) * pAxes, oy, ox + (px + pw - ox) * pAxes, oy, "#94A3B8", 2.0, 10, 1);
  drawArrow(ox, oy + (py + ph - oy) * pAxes, ox, oy - (oy - py) * pAxes, "#94A3B8", 2.0, 10, 1);

  if (pAxes > 0.6) {
    ctx.font = 'italic 19px "Cambria Math", serif'; ctx.fillStyle = C.muted; ctx.textAlign = "left";
    ctx.fillText("x", px + pw - 20, oy - 10);
    ctx.fillText("y", ox + 10, py + 18);
    ctx.font = '600 15px Consolas, monospace'; ctx.fillStyle = C.dim;
    const xLabels = d.x_tick_labels || [];
    const yLabels = d.y_tick_labels || [];
    xTicks.forEach((gx, idx) => {
      if (Math.abs(gx) < 1e-6) return;
      ctx.textAlign = "center";
      const lbl = xLabels[idx] !== undefined ? xLabels[idx] : String(gx);
      ctx.fillText(lbl, sx(gx), Math.min(py + ph - 8, oy + 20));
    });
    yTicks.forEach((gy, idx) => {
      if (Math.abs(gy) < 1e-6) return;
      ctx.textAlign = "right";
      const lbl = yLabels[idx] !== undefined ? yLabels[idx] : String(gy);
      ctx.fillText(lbl, Math.max(px + 42, ox - 8), sy(gy) + 5);
    });
  }

  // Optional horizontal / vertical asymptotes
  const pAsym = easeOutCubic(prog(tProof, 0.3, 0.7));
  if (pAsym > 0.01) {
    (d.asymptotes_y || []).forEach(as => {
      const col = graphColor(as.color || "gold");
      ctx.save();
      ctx.globalAlpha = 0.78 * pAsym;
      ctx.strokeStyle = col; ctx.lineWidth = 2.1; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(px, sy(as.y)); ctx.lineTo(px + pw, sy(as.y)); ctx.stroke();
      ctx.setLineDash([]);
      if (as.label) {
        ctx.font = '700 15px Consolas, monospace'; ctx.fillStyle = col;
        ctx.textAlign = as.align || "right";
        const lx = as.align === "left" ? px + 10 : px + pw - 10;
        ctx.fillText(as.label, lx, sy(as.y) + (as.dy ?? -7));
      }
      ctx.restore();
    });
    (d.asymptotes_x || []).forEach(as => {
      const col = graphColor(as.color || "coral");
      ctx.save();
      ctx.globalAlpha = 0.78 * pAsym;
      ctx.strokeStyle = col; ctx.lineWidth = 2.1; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(sx(as.x), py); ctx.lineTo(sx(as.x), py + ph); ctx.stroke();
      ctx.setLineDash([]);
      if (as.label) {
        ctx.font = '700 15px Consolas, monospace'; ctx.fillStyle = col;
        ctx.textAlign = "left";
        ctx.fillText(as.label, sx(as.x) + 8, py + 24);
      }
      ctx.restore();
    });
  }

  // Highlighted domain segment on x-axis
  if (d.domain) {
    const pDom = easeOutCubic(prog(tProof, 0.35, 0.75));
    if (pDom > 0) {
      const [d0, d1] = d.domain;
      const x0 = sx(d0), x1 = sx(d0 + (d1 - d0) * pDom);
      ctx.save();
      ctx.strokeStyle = C.teal; ctx.lineWidth = 5.5; ctx.shadowColor = C.teal; ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.moveTo(x0, oy); ctx.lineTo(x1, oy); ctx.stroke();
      ctx.restore();
      if (d.domain_label) {
        ctx.font = '700 17px "Segoe UI", sans-serif'; ctx.fillStyle = C.teal; ctx.textAlign = "right";
        ctx.fillText(d.domain_label, px + pw - 14, oy + 26);
      }
    }
  }

  // Function curve(s)
  const curveList = d.curves || (d.curve ? [d.curve] : []);
  if (curveList.length > 0) {
    const pCurve = easeOutExpo(prog(tProof, 0.55, 1.05));
    if (pCurve > 0.01) {
      curveList.forEach(cv => {
        const cStart = cv.x_start ?? xMin;
        const cEnd = cv.x_end ?? xMax;
        const curEnd = cStart + (cEnd - cStart) * pCurve;
        const steps = 260;
        const col = graphColor(cv.color || "teal");
        ctx.save();
        ctx.strokeStyle = col; ctx.lineWidth = cv.width || 4.5;
        if (cv.dashed) ctx.setLineDash([9, 6]);
        ctx.shadowColor = col; ctx.shadowBlur = cv.dashed ? 0 : 16;
        ctx.beginPath();
        let started = false, prevY = null;
        for (let i = 0; i <= steps; i++) {
          const xv = cStart + (curEnd - cStart) * (i / steps);
          const yv = evalCurve(cv, xv);
          if (!Number.isFinite(yv) || yv < yMin - 20 || yv > yMax + 20) {
            started = false; prevY = null; continue;
          }
          if (prevY !== null && Math.abs(yv - prevY) > (yMax - yMin) * 0.45) started = false;
          if (!started) { ctx.moveTo(sx(xv), sy(yv)); started = true; }
          else ctx.lineTo(sx(xv), sy(yv));
          prevY = yv;
        }
        ctx.stroke();
        ctx.restore();

        if (cv.label && pCurve > 0.65) {
          const [lx, ly] = cv.label_pos || [xMin + (xMax - xMin) * 0.1, yMax - (yMax - yMin) * 0.12];
          drawPill(sx(lx), sy(ly), cv.label, cv.dashed ? col : C.white, "rgba(15, 23, 42, 0.90)", '700 19px "Cambria Math", serif', 14, 34);
        }
      });
    }
  }

  // Horizontal line test
  if (d.horizontal_test) {
    const ht = d.horizontal_test;
    const pH = easeOutCubic(prog(t, b0.start + 0.9, 0.6));
    if (pH > 0.01) {
      const col = ht.pass ? C.emerald : C.coral;
      ctx.save();
      ctx.globalAlpha = pH;
      ctx.strokeStyle = col; ctx.lineWidth = 2.6; ctx.setLineDash([10, 7]);
      ctx.beginPath(); ctx.moveTo(px, sy(ht.y)); ctx.lineTo(px + pw, sy(ht.y)); ctx.stroke();
      ctx.setLineDash([]);
      (ht.hits || []).forEach(pt => {
        ctx.fillStyle = col; ctx.shadowColor = col; ctx.shadowBlur = 14;
        ctx.beginPath(); ctx.arc(sx(pt[0]), sy(pt[1]), 8, 0, Math.PI * 2); ctx.fill();
      });
      if (ht.label) {
        ctx.shadowBlur = 0;
        const fnt = '700 16px "Segoe UI", sans-serif';
        ctx.font = fnt;
        const pillW = ctx.measureText(ht.label).width + 28;
        drawPill(px + pw - pillW - 10, sy(ht.y) - 52, ht.label, col, ht.pass ? "rgba(6, 78, 59, 0.92)" : "rgba(136, 19, 55, 0.92)", fnt, 14, 32);
      }
      ctx.restore();
    }
  }

  // Key annotated points
  const pPts = easeOutBack(prog(t, b1.start + 0.35, 0.55));
  if (pPts > 0.01) {
    (d.points || []).forEach(pt => {
      const col = pt.color === "coral" ? C.coral : pt.color === "gold" ? C.gold : pt.color === "emerald" ? C.emerald : C.teal;
      const cx = sx(pt.x), cy = sy(pt.y);
      ctx.save();
      ctx.fillStyle = col; ctx.shadowColor = col; ctx.shadowBlur = 14;
      ctx.beginPath(); ctx.arc(cx, cy, 8 * Math.min(1.1, pPts), 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      if (pt.label) {
        ctx.font = '700 17px Consolas, monospace'; ctx.fillStyle = col;
        ctx.textAlign = pt.align || "left";
        ctx.fillText(pt.label, cx + (pt.dx ?? 12), cy + (pt.dy ?? -10));
      }
      ctx.restore();
    });
  }

  ctx.restore();

  // Status pills along bottom
  const barY = by + bh - 82;
  let pillX = bx + 32;
  (d.status_pills || []).forEach((sp, i) => {
    const col = sp.color === "emerald" ? C.emerald : sp.color === "coral" ? C.coral : sp.color === "gold" ? C.gold : C.teal;
    const bg = sp.color === "emerald" ? C.emeraldBg : sp.color === "coral" ? C.coralBg : sp.color === "gold" ? C.goldBg : C.tealGlow;
    const pP = easeOutCubic(prog(t, (i === 0 ? b0.start : b1.start) + 0.4, 0.5));
    if (pP > 0.01) {
      ctx.save(); ctx.globalAlpha = pP;
      const w = drawPill(pillX, barY, sp.text, col, bg, '700 18px "Segoe UI", sans-serif', 16, 40);
      pillX += w + 14;
      ctx.restore();
    }
  });
}

// ============================================================
// DIAGRAM 5 (Reusable): Parameterized Relation / Partition Graph
// ============================================================
function drawRelationGraph(scene, t, bx, by, bw, bh) {
  const d = scene.data.diagram || {};
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  const titleSz = fitFontSize(d.title || "Relation Graph", bw - 64, "700", 22, 17, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal; ctx.textAlign = "left";
  ctx.fillText(d.title || "Relation Graph", bx + 32, by + 44);

  const tProof = t - scene.proof_start;
  const gx = bx + 36, gy = by + 84, gw = bw - 72, gh = bh - 208;
  drawCard(gx, gy, gw, gh, 16, "rgba(7, 11, 24, 0.72)", "rgba(148, 163, 184, 0.14)", 1.2, false);

  const nodeMap = {};
  const nodes = (d.nodes || []).map(n => {
    const pos = { ...n, cx: gx + n.x * gw, cy: gy + n.y * gh };
    nodeMap[n.id] = pos;
    return pos;
  });

  // Optional partition groups (equivalence classes)
  (d.groups || []).forEach((grp, idx) => {
    const pts = (grp.node_ids || []).map(id => nodeMap[id]).filter(Boolean);
    if (!pts.length) return;
    const pG = easeOutCubic(prog(tProof, 0.9 + idx * 0.25, 0.6));
    if (pG <= 0.01) return;
    const minX = Math.min(...pts.map(p => p.cx)) - 58;
    const maxX = Math.max(...pts.map(p => p.cx)) + 58;
    const minY = Math.min(...pts.map(p => p.cy)) - 66;
    const maxY = Math.max(...pts.map(p => p.cy)) + 58;
    const col = grp.color === "gold" ? C.gold : grp.color === "teal" ? C.teal : C.emerald;
    ctx.save();
    ctx.globalAlpha = pG;
    drawCard(minX, minY, maxX - minX, maxY - minY, 26, "rgba(16, 185, 129, 0.10)", col, 2.0, false);
    if (grp.label) {
      ctx.font = '700 17px Consolas, monospace'; ctx.fillStyle = col; ctx.textAlign = "center";
      ctx.fillText(grp.label, (minX + maxX) / 2, maxY - 16);
    }
    ctx.restore();
  });

  // Edges (self-loops and curved/straight directed edges)
  const edges = d.edges || [];
  const edgeKeys = new Set(edges.map(e => `${e.from}->${e.to}`));
  edges.forEach((edge, idx) => {
    const a = nodeMap[edge.from], b = nodeMap[edge.to];
    if (!a || !b) return;
    const pE = easeOutCubic(prog(tProof, 0.35 + idx * 0.18, 0.55));
    if (pE <= 0.01) return;
    const col = edge.style === "bad" ? C.coral : edge.style === "gold" ? C.gold : C.emerald;
    const dashed = edge.dashed ?? (edge.style === "bad");

    if (edge.from === edge.to) {
      ctx.save();
      ctx.strokeStyle = col; ctx.lineWidth = 3.0;
      if (dashed) ctx.setLineDash([6, 5]);
      ctx.beginPath();
      const startA = Math.PI * 0.80;
      ctx.arc(a.cx, a.cy - 42, 22, startA, startA + Math.PI * 1.45 * pE);
      ctx.stroke();
      ctx.setLineDash([]);
      if (edge.label && pE > 0.7) {
        ctx.font = '700 15px Consolas, monospace'; ctx.fillStyle = col; ctx.textAlign = "center";
        ctx.fillText(edge.label, a.cx, a.cy - 74);
      }
      ctx.restore();
    } else {
      const hasOpp = edgeKeys.has(`${edge.to}->${edge.from}`);
      const dx = b.cx - a.cx, dy = b.cy - a.cy;
      const dist = Math.hypot(dx, dy) || 1;
      const ux = dx / dist, uy = dy / dist;
      const nx = -uy, ny = ux;
      const r = 34;
      const offset = hasOpp ? 13 : 0;
      const x1 = a.cx + ux * r + nx * offset, y1 = a.cy + uy * r + ny * offset;
      const x2 = b.cx - ux * r + nx * offset, y2 = b.cy - uy * r + ny * offset;
      drawArrow(x1, y1, x2, y2, col, 3.0, 12, pE, dashed);
      if (edge.label && pE > 0.65) {
        const mx = (x1 + x2) / 2 + nx * (hasOpp ? 26 : 20);
        const my = (y1 + y2) / 2 + ny * (hasOpp ? 26 : 20);
        drawPill(mx - 48, my - 15, edge.label, col, C.panelDeep, '700 15px Consolas, monospace', 10, 28);
      }
    }
  });

  // Nodes
  nodes.forEach((n, idx) => {
    const pN = easeOutBack(prog(tProof, 0.08 + idx * 0.08, 0.45));
    if (pN <= 0.01) return;
    const col = n.color === "coral" ? C.coral : n.color === "gold" ? C.gold : C.teal;
    ctx.save();
    ctx.translate(n.cx, n.cy); ctx.scale(pN, pN);
    ctx.fillStyle = C.panelSolid; ctx.strokeStyle = col; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.arc(0, 0, 30, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    const lbl = String(n.label ?? n.id);
    ctx.font = `700 ${lbl.length > 3 ? 18 : 26}px "Cambria Math", serif`;
    ctx.fillStyle = C.white; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(lbl, 0, 1);
    ctx.restore();
  });

  // Bottom R / S / T checklist pills
  const checks = d.checks || [];
  if (checks.length) {
    const cw = Math.floor((bw - 72 - (checks.length - 1) * 14) / checks.length);
    checks.forEach((chk, i) => {
      const pC = easeOutCubic(prog(tProof, 0.6 + i * 0.35, 0.5));
      if (pC <= 0.01) return;
      const cx = bx + 36 + i * (cw + 14), cy = by + bh - 104;
      const col = chk.ok ? C.emerald : C.coral;
      const bg = chk.ok ? C.emeraldBg : C.coralBg;
      ctx.save();
      ctx.globalAlpha = pC;
      drawCard(cx, cy, cw, 74, 16, bg, col, 1.8, false);
      ctx.font = '700 18px "Segoe UI", sans-serif'; ctx.fillStyle = col;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(`${chk.label} ${chk.ok ? "✓" : "✕"}`, cx + cw / 2, cy + 26);
      if (chk.note) {
        const nf = fitFontSize(chk.note, cw - 16, "500", 15, 12, 'Consolas, monospace');
        ctx.font = `500 ${nf}px Consolas, monospace`; ctx.fillStyle = C.white;
        ctx.fillText(chk.note, cx + cw / 2, cy + 54);
      }
      ctx.restore();
    });
  } else if (d.caption) {
    const fz = fitFontSize(d.caption, bw - 64, "500", 20, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${fz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.muted; ctx.textAlign = "center";
    ctx.fillText(d.caption, bx + bw / 2, by + bh - 50);
  }
}

// ============================================================
// MEDIA PRELOADER (Inline SVGs & Local Image Assets)
// ============================================================
const MEDIA_CACHE = new Map();

function loadOneImage(src) {
  return new Promise((resolve) => {
    if (!src || MEDIA_CACHE.has(src)) { resolve(); return; }
    const img = new Image();
    img.onload = () => { MEDIA_CACHE.set(src, img); resolve(); };
    img.onerror = () => { MEDIA_CACHE.set(src, null); resolve(); };
    img.src = src;
  });
}

function svgToDataUrl(svgStr) {
  const clean = String(svgStr || "").trim();
  if (!clean) return "";
  const withNs = clean.includes("xmlns=")
    ? clean
    : clean.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"');
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(withNs);
}

function collectMediaUrls(obj, urls) {
  if (!obj) return;
  if (Array.isArray(obj)) { obj.forEach(v => collectMediaUrls(v, urls)); return; }
  if (typeof obj !== "object") return;
  if (typeof obj._asset_url === "string") urls.add(obj._asset_url);
  if (typeof obj._image_url === "string") urls.add(obj._image_url);
  if (typeof obj.src === "string" && (obj.src.startsWith("data:") || obj.src.startsWith("/asset"))) urls.add(obj.src);
  if (typeof obj.svg === "string" && obj.svg.includes("<svg")) {
    const u = svgToDataUrl(obj.svg);
    obj._svg_url = u;
    urls.add(u);
  }
  Object.values(obj).forEach(v => { if (v && typeof v === "object") collectMediaUrls(v, urls); });
}

async function preloadMedia() {
  const urls = new Set();
  collectMediaUrls(TIMELINE, urls);
  await Promise.all(Array.from(urls).map(loadOneImage));
}

// ============================================================
// DIAGRAM 7 (Physics): Parameterized Electrical Circuit Renderer
// ============================================================
function drawCircuitDiagram(spec, t, bx, by, bw, bh, isInline = false) {
  const d = spec || {};
  if (!isInline) {
    drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  } else {
    drawCard(bx, by, bw, bh, 18, C.panelInline, C.border, 1.4, false);
  }
  const hasTitle = Boolean(d.title) && !isInline;
  if (hasTitle) {
    const titleSz = fitFontSize(d.title, bw - 64, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
    ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
    ctx.fillStyle = C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(d.title, bx + 32, by + 44);
  }

  const pills = (!isInline && d.status_pills) ? d.status_pills : [];
  const padX = isInline ? 36 : 64;
  const padTop = hasTitle ? 92 : (isInline ? 26 : 52);
  const padBot = pills.length ? 92 : (d.caption && !isInline ? 70 : (isInline ? 26 : 48));
  const px = bx + padX, py = by + padTop;
  const pw = Math.max(80, bw - padX * 2), ph = Math.max(80, bh - padTop - padBot);

  const nodes = d.nodes || {};
  const pt = (id) => {
    const p = Array.isArray(id) ? id : nodes[id];
    if (!p) return null;
    return { x: px + p[0] * pw, y: py + p[1] * ph };
  };
  const colOf = (c, def = "#E2E8F0") => {
    if (!c) return def;
    if (c === "teal") return C.teal;
    if (c === "gold") return C.gold;
    if (c === "coral") return C.coral;
    if (c === "emerald") return C.emerald;
    if (c === "indigo") return C.indigo;
    return c;
  };

  const comps = d.components || [];
  const wireLw = isInline ? 2.6 : 3.2;

  comps.forEach((comp) => {
    const a = pt(comp.from), b = pt(comp.to);
    if (!a || !b) return;
    const dx = b.x - a.x, dy = b.y - a.y;
    const len = Math.hypot(dx, dy) || 1;
    const ux = dx / len, uy = dy / len;
    const nx = -uy, ny = ux;
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const kind = comp.type || "wire";
    const strokeCol = colOf(comp.color, kind === "battery" || kind === "cell" ? C.gold : kind === "wire" ? "#CBD5E1" : "#F8FAFC");

    ctx.save();
    ctx.strokeStyle = strokeCol;
    ctx.fillStyle = strokeCol;
    ctx.lineWidth = wireLw;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    if (kind === "wire") {
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    } else if (kind === "resistor") {
      const bodyLen = Math.min(len * 0.56, isInline ? 54 : 84);
      const half = bodyLen / 2;
      const amp = isInline ? 8.5 : 12.5;
      const peaks = 6;
      const sx = mx - ux * half, sy = my - uy * half;
      const ex = mx + ux * half, ey = my + uy * half;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y); ctx.lineTo(sx, sy);
      for (let i = 0; i < peaks; i++) {
        const f = (i + 0.5) / peaks;
        const sign = i % 2 === 0 ? 1 : -1;
        ctx.lineTo(sx + ux * bodyLen * f + nx * amp * sign, sy + uy * bodyLen * f + ny * amp * sign);
      }
      ctx.lineTo(ex, ey); ctx.lineTo(b.x, b.y);
      ctx.stroke();
    } else if (kind === "battery" || kind === "cell") {
      const gap = isInline ? 10 : 14;
      const longH = isInline ? 18 : 26;
      const shortH = isInline ? 10 : 14;
      const sx = mx - ux * (gap / 2), sy = my - uy * (gap / 2);
      const ex = mx + ux * (gap / 2), ey = my + uy * (gap / 2);
      ctx.strokeStyle = "#CBD5E1";
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(sx, sy); ctx.moveTo(ex, ey); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.strokeStyle = C.gold; ctx.lineWidth = wireLw;
      ctx.beginPath(); ctx.moveTo(sx - nx * longH, sy - ny * longH); ctx.lineTo(sx + nx * longH, sy + ny * longH); ctx.stroke();
      ctx.lineWidth = wireLw * 1.9;
      ctx.beginPath(); ctx.moveTo(ex - nx * shortH, ey - ny * shortH); ctx.lineTo(ex + nx * shortH, ey + ny * shortH); ctx.stroke();
      // + and - markers
      ctx.font = `700 ${isInline ? 14 : 18}px Consolas, monospace`;
      ctx.fillStyle = C.gold; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("+", sx - ux * (isInline ? 12 : 16) + nx * (longH * 0.72), sy - uy * (isInline ? 12 : 16) + ny * (longH * 0.72));
      ctx.fillText("−", ex + ux * (isInline ? 12 : 16) + nx * (longH * 0.72), ey + uy * (isInline ? 12 : 16) + ny * (longH * 0.72));
    } else if (kind === "capacitor") {
      const gap = isInline ? 10 : 14, plateH = isInline ? 16 : 24;
      const sx = mx - ux * (gap / 2), sy = my - uy * (gap / 2);
      const ex = mx + ux * (gap / 2), ey = my + uy * (gap / 2);
      ctx.strokeStyle = "#CBD5E1";
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(sx, sy); ctx.moveTo(ex, ey); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.strokeStyle = C.teal; ctx.lineWidth = wireLw * 1.25;
      ctx.beginPath();
      ctx.moveTo(sx - nx * plateH, sy - ny * plateH); ctx.lineTo(sx + nx * plateH, sy + ny * plateH);
      ctx.moveTo(ex - nx * plateH, ey - ny * plateH); ctx.lineTo(ex + nx * plateH, ey + ny * plateH);
      ctx.stroke();
    } else if (kind === "inductor") {
      const loops = 4, bodyLen = Math.min(len * 0.56, isInline ? 56 : 84);
      const r = bodyLen / (loops * 2), half = bodyLen / 2;
      const sx = mx - ux * half, sy = my - uy * half;
      const ex = mx + ux * half, ey = my + uy * half;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(sx, sy); ctx.stroke();
      const ang = Math.atan2(dy, dx);
      for (let i = 0; i < loops; i++) {
        const cx = sx + ux * (r * (2 * i + 1)), cy = sy + uy * (r * (2 * i + 1));
        ctx.beginPath(); ctx.arc(cx, cy, r, ang + Math.PI, ang, false); ctx.stroke();
      }
      ctx.beginPath(); ctx.moveTo(ex, ey); ctx.lineTo(b.x, b.y); ctx.stroke();
    } else if (kind === "ammeter" || kind === "voltmeter" || kind === "galvanometer" || kind === "bulb") {
      const r = isInline ? 16 : 23;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y); ctx.lineTo(mx - ux * r, my - uy * r);
      ctx.moveTo(mx + ux * r, my + uy * r); ctx.lineTo(b.x, b.y);
      ctx.stroke();
      ctx.fillStyle = "#0F1D3A";
      ctx.beginPath(); ctx.arc(mx, my, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      if (kind === "bulb") {
        const k = r * 0.62;
        ctx.beginPath(); ctx.moveTo(mx - k, my - k); ctx.lineTo(mx + k, my + k); ctx.moveTo(mx - k, my + k); ctx.lineTo(mx + k, my - k); ctx.stroke();
      } else {
        const sym = kind === "ammeter" ? "A" : kind === "voltmeter" ? "V" : "G";
        ctx.font = `700 ${isInline ? 16 : 22}px "Bahnschrift", sans-serif`;
        ctx.fillStyle = strokeCol; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(sym, mx, my + 1);
      }
    } else if (kind === "switch") {
      const gap = isInline ? 28 : 40, half = gap / 2;
      const sx = mx - ux * half, sy = my - uy * half;
      const ex = mx + ux * half, ey = my + uy * half;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(sx, sy); ctx.moveTo(ex, ey); ctx.lineTo(b.x, b.y); ctx.stroke();
      const lift = comp.closed ? 0 : (isInline ? 16 : 22);
      ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex + nx * lift, ey + ny * lift); ctx.stroke();
      ctx.beginPath(); ctx.arc(sx, sy, 4, 0, Math.PI * 2); ctx.arc(ex, ey, 4, 0, Math.PI * 2); ctx.fill();
    } else if (kind === "diode") {
      const sz = isInline ? 13 : 18;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(mx - ux * sz + nx * sz, my - uy * sz + ny * sz);
      ctx.lineTo(mx - ux * sz - nx * sz, my - uy * sz - ny * sz);
      ctx.lineTo(mx + ux * sz, my + uy * sz);
      ctx.closePath(); ctx.fill();
      ctx.beginPath();
      ctx.moveTo(mx + ux * sz + nx * sz, my + uy * sz + ny * sz);
      ctx.lineTo(mx + ux * sz - nx * sz, my + uy * sz - ny * sz);
      ctx.stroke();
    }

    // Component label & value placement
    const hasLbl = Boolean(comp.label || comp.value);
    if (hasLbl) {
      const isHoriz = Math.abs(dx) >= Math.abs(dy);
      const side = comp.label_side || (isHoriz ? "top" : "right");
      const dist = isInline ? 24 : 34;
      let lx = mx, ly = my, align = "center";
      if (side === "top") { ly = my - dist; }
      else if (side === "bottom") { ly = my + dist; }
      else if (side === "right") { lx = mx + dist * 0.85; align = "left"; }
      else if (side === "left") { lx = mx - dist * 0.85; align = "right"; }
      const fMain = isInline ? 15 : 21;
      const fSub = isInline ? 14 : 19;
      ctx.textAlign = align; ctx.textBaseline = "middle";
      if (comp.label && comp.value) {
        ctx.font = `700 ${fMain}px "Segoe UI", sans-serif`; ctx.fillStyle = C.teal;
        ctx.fillText(comp.label, lx, ly - (isInline ? 8 : 11));
        ctx.font = `600 ${fSub}px "Cambria Math", "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
        ctx.fillText(comp.value, lx, ly + (isInline ? 9 : 12));
      } else {
        ctx.font = `700 ${fMain}px "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
        ctx.fillText(comp.label || comp.value, lx, ly);
      }
    }
    ctx.restore();
  });

  // Junction dots
  (d.junctions || []).forEach((jid) => {
    const p = pt(jid);
    if (!p) return;
    ctx.save();
    ctx.fillStyle = C.teal;
    ctx.beginPath(); ctx.arc(p.x, p.y, isInline ? 4.5 : 6, 0, Math.PI * 2); ctx.fill();
    ctx.restore();
  });

  // Optional current arrows
  (d.currents || []).forEach((cur) => {
    const a = pt(cur.from), b = pt(cur.to);
    if (!a || !b) return;
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
    const ux = dx / len, uy = dy / len;
    const col = colOf(cur.color, C.gold);
    const span = isInline ? 18 : 26;
    drawArrow(mx - ux * span, my - uy * span, mx + ux * span, my + uy * span, col, 3, 11, 1, false);
    if (cur.label) {
      ctx.font = `700 ${isInline ? 15 : 20}px "Cambria Math", serif`;
      ctx.fillStyle = col; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(cur.label, mx - uy * 18, my + ux * 18);
    }
  });

  if (pills.length) {
    const pwPill = Math.floor((bw - 64 - (pills.length - 1) * 14) / pills.length);
    pills.forEach((sp, i) => {
      const col = colOf(sp.color, C.teal);
      const sx = bx + 32 + i * (pwPill + 14), sy = by + bh - 68;
      drawCard(sx, sy, pwPill, 48, 14, C.panelSoft, col, 1.6, false);
      const fz = fitFontSize(sp.text, pwPill - 20, "700", 20, 14, '"Segoe UI", sans-serif');
      ctx.font = `700 ${fz}px "Segoe UI", sans-serif`; ctx.fillStyle = col;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(sp.text, sx + pwPill / 2, sy + 24);
    });
  } else if (d.caption && !isInline) {
    const fz = fitFontSize(d.caption, bw - 64, "500", 21, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${fz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.muted;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(d.caption, bx + bw / 2, by + bh - 36);
  }
}

// ============================================================
// DIAGRAM 8 (Chemistry): Parameterized Molecular & Ring Renderer
// ============================================================
function drawChemText(text, x, y, size, color = C.white, align = "center") {
  const s = String(text || "");
  const parts = [];
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    const isSubDigit = (/[0-9]/.test(ch) && i > 0 && /[A-Za-z)\]]/.test(s[i - 1])) || /[₀-₉]/.test(ch);
    const normCh = /[₀-₉]/.test(ch) ? String(ch.charCodeAt(0) - 0x2080) : ch;
    parts.push({ ch: normCh, sub: isSubDigit });
  }
  ctx.save();
  let totalW = 0;
  const widths = parts.map((p) => {
    const fz = p.sub ? Math.round(size * 0.70) : size;
    ctx.font = `700 ${fz}px "Segoe UI", Arial, sans-serif`;
    const w = ctx.measureText(p.ch).width;
    totalW += w;
    return w;
  });
  let cx = align === "center" ? x - totalW / 2 : align === "right" ? x - totalW : x;
  ctx.fillStyle = color; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  parts.forEach((p, i) => {
    const fz = p.sub ? Math.round(size * 0.70) : size;
    ctx.font = `700 ${fz}px "Segoe UI", Arial, sans-serif`;
    ctx.fillText(p.ch, cx, y + (p.sub ? size * 0.24 : 0));
    cx += widths[i];
  });
  ctx.restore();
  return totalW;
}

function drawMoleculeDiagram(spec, t, bx, by, bw, bh, isInline = false) {
  const d = spec || {};
  const lightCard = d.theme === "light";
  const panelBg = lightCard ? "#F8FAFC" : (isInline ? C.panelInline : C.panel);
  const ink = lightCard ? "#0F172A" : C.white;
  if (!isInline) drawCard(bx, by, bw, bh, 24, panelBg, C.border, 1.5);
  else drawCard(bx, by, bw, bh, 18, panelBg, "rgba(148, 163, 184, 0.25)", 1.4, false);

  const hasTitle = Boolean(d.title) && !isInline;
  if (hasTitle) {
    const titleSz = fitFontSize(d.title, bw - 64, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
    ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
    ctx.fillStyle = lightCard ? "#0F766E" : C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(d.title, bx + 32, by + 44);
  }

  const pills = (!isInline && d.status_pills) ? d.status_pills : [];
  const padX = isInline ? 24 : 44;
  const padTop = hasTitle ? 82 : (isInline ? 18 : 42);
  const padBot = pills.length ? 88 : (d.caption && !isInline ? 64 : (isInline ? 18 : 36));
  const px = bx + padX, py = by + padTop;
  const pw = Math.max(80, bw - padX * 2), ph = Math.max(80, bh - padTop - padBot);
  const pt = (p) => ({ x: px + p[0] * pw, y: py + p[1] * ph });
  const colOf = (c, def) => {
    if (!c) return def;
    if (c === "teal") return C.teal;
    if (c === "gold") return C.gold;
    if (c === "coral") return C.coral;
    if (c === "emerald") return C.emerald;
    if (c === "indigo") return C.indigo;
    return c;
  };
  const lwBase = isInline ? 2.6 : 3.4;

  // 1. Rings
  (d.rings || []).forEach((ring) => {
    const verts = (ring.vertices || []).map(pt);
    if (verts.length < 3) return;
    ctx.save();
    ctx.beginPath();
    verts.forEach((v, i) => (i === 0 ? ctx.moveTo(v.x, v.y) : ctx.lineTo(v.x, v.y)));
    ctx.closePath();
    if (ring.fill) { ctx.fillStyle = ring.fill; ctx.fill(); }
    ctx.strokeStyle = colOf(ring.stroke, ink);
    ctx.lineWidth = lwBase;
    ctx.lineJoin = "round";
    ctx.stroke();

    // Aromatic inner circle
    if (ring.aromatic) {
      const cx = verts.reduce((s, v) => s + v.x, 0) / verts.length;
      const cy = verts.reduce((s, v) => s + v.y, 0) / verts.length;
      const avgR = verts.reduce((s, v) => s + Math.hypot(v.x - cx, v.y - cy), 0) / verts.length;
      ctx.beginPath(); ctx.arc(cx, cy, avgR * 0.56, 0, Math.PI * 2); ctx.stroke();
    }

    // Inner double bonds
    const cx = verts.reduce((s, v) => s + v.x, 0) / verts.length;
    const cy = verts.reduce((s, v) => s + v.y, 0) / verts.length;
    (ring.double_bonds || []).forEach(([i1, i2]) => {
      const a = verts[i1], b = verts[i2];
      if (!a || !b) return;
      const ix1 = a.x + (cx - a.x) * 0.16, iy1 = a.y + (cy - a.y) * 0.16;
      const ix2 = b.x + (cx - b.x) * 0.16, iy2 = b.y + (cy - b.y) * 0.16;
      const s1x = ix1 + (ix2 - ix1) * 0.10, s1y = iy1 + (iy2 - iy1) * 0.10;
      const s2x = ix2 - (ix2 - ix1) * 0.10, s2y = iy2 - (iy2 - iy1) * 0.10;
      ctx.beginPath(); ctx.moveTo(s1x, s1y); ctx.lineTo(s2x, s2y); ctx.stroke();
    });

    // Haworth bold / wedge front edges
    (ring.bold_edges || []).forEach(([i1, i2]) => {
      const a = verts[i1], b = verts[i2];
      if (!a || !b) return;
      ctx.save();
      ctx.strokeStyle = colOf(ring.stroke, ink);
      ctx.lineWidth = lwBase * 2.5;
      ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.restore();
    });
    (ring.wedge_edges || []).forEach(([i1, i2]) => {
      const a = verts[i1], b = verts[i2];
      if (!a || !b) return;
      const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len, ny = dx / len;
      const hw = lwBase * 1.45;
      ctx.save();
      ctx.fillStyle = colOf(ring.stroke, ink);
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x + nx * hw, b.y + ny * hw);
      ctx.lineTo(b.x - nx * hw, b.y - ny * hw);
      ctx.closePath(); ctx.fill();
      ctx.restore();
    });
    ctx.restore();
  });

  // 2. Substituent bonds (drawn before heteroatom punch-outs so bonds never overlap labels)
  (d.bonds || []).forEach((bond) => {
    const a = pt(bond.from), b = pt(bond.to);
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len, ny = dx / len;
    const order = bond.order || 1;
    const col = colOf(bond.color, ink);
    ctx.save();
    ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineCap = "round";
    if (bond.style === "wedge") {
      const hw = lwBase * 1.5;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x + nx * hw, b.y + ny * hw); ctx.lineTo(b.x - nx * hw, b.y - ny * hw); ctx.closePath(); ctx.fill();
    } else if (bond.style === "dash") {
      ctx.lineWidth = lwBase; ctx.setLineDash([5, 5]);
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    } else if (order === 2) {
      const off = isInline ? 3.5 : 4.8;
      ctx.lineWidth = lwBase * 0.88;
      ctx.beginPath();
      ctx.moveTo(a.x + nx * off, a.y + ny * off); ctx.lineTo(b.x + nx * off, b.y + ny * off);
      ctx.moveTo(a.x - nx * off, a.y - ny * off); ctx.lineTo(b.x - nx * off, b.y - ny * off);
      ctx.stroke();
    } else if (order === 3) {
      const off = isInline ? 4.5 : 6.0;
      ctx.lineWidth = lwBase * 0.82;
      [-off, 0, off].forEach((o) => {
        ctx.beginPath(); ctx.moveTo(a.x + nx * o, a.y + ny * o); ctx.lineTo(b.x + nx * o, b.y + ny * o); ctx.stroke();
      });
    } else {
      ctx.lineWidth = bond.style === "bold" ? lwBase * 2.2 : lwBase;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    }
    ctx.restore();
  });

  // 2b. Ring heteroatom labels on top of both ring and substituent bonds
  (d.rings || []).forEach((ring) => {
    const verts = (ring.vertices || []).map(pt);
    const vLabels = ring.vertex_labels || {};
    Object.entries(vLabels).forEach(([idxStr, text]) => {
      const v = verts[Number(idxStr)];
      if (!v) return;
      const rBg = isInline ? 15 : 22;
      ctx.save();
      ctx.fillStyle = lightCard ? "#F8FAFC" : C.panelSolid;
      ctx.beginPath(); ctx.arc(v.x, v.y, rBg, 0, Math.PI * 2); ctx.fill();
      drawChemText(text, v.x, v.y, isInline ? 18 : 26, colOf(ring.hetero_color, lightCard ? "#0F172A" : C.teal), "center");
      ctx.restore();
    });
  });

  // 3. Atom / functional group labels
  (d.atoms || []).forEach((atom) => {
    const p = pt([atom.x, atom.y]);
    const sz = atom.size || (isInline ? 18 : 26);
    if (atom.bg) {
      ctx.save();
      ctx.fillStyle = lightCard ? "#F8FAFC" : C.panelSolid;
      ctx.beginPath(); ctx.arc(p.x, p.y, sz * 0.72, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    }
    drawChemText(atom.text, p.x, p.y, sz, colOf(atom.color, ink), atom.align || "center");
  });

  // 4. Text labels (e.g. "ribose (in RNA)", "uracil (in RNA)")
  (d.labels || []).forEach((lbl) => {
    const p = pt([lbl.x, lbl.y]);
    const sz = lbl.size || (isInline ? 16 : 24);
    ctx.save();
    ctx.font = `700 ${sz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = colOf(lbl.color, lightCard ? "#1E293B" : C.gold);
    ctx.textAlign = lbl.align || "center"; ctx.textBaseline = "middle";
    ctx.fillText(lbl.text, p.x, p.y);
    ctx.restore();
  });

  if (pills.length) {
    const pwPill = Math.floor((bw - 64 - (pills.length - 1) * 14) / pills.length);
    pills.forEach((sp, i) => {
      const col = colOf(sp.color, C.teal);
      const sx = bx + 32 + i * (pwPill + 14), sy = by + bh - 68;
      drawCard(sx, sy, pwPill, 48, 14, lightCard ? "#E2E8F0" : C.panelSoft, col, 1.6, false);
      const fz = fitFontSize(sp.text, pwPill - 20, "700", 20, 14, '"Segoe UI", sans-serif');
      ctx.font = `700 ${fz}px "Segoe UI", sans-serif`; ctx.fillStyle = lightCard ? "#0F172A" : col;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(sp.text, sx + pwPill / 2, sy + 24);
    });
  } else if (d.caption && !isInline) {
    const fz = fitFontSize(d.caption, bw - 64, "500", 21, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${fz}px "Segoe UI", sans-serif`; ctx.fillStyle = lightCard ? "#475569" : C.muted;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(d.caption, bx + bw / 2, by + bh - 34);
  }
}

// ============================================================
// DIAGRAM 9 (Universal): Inline Vector SVG & Image Asset Panel
// ============================================================
function drawSvgOrImageDiagram(spec, t, bx, by, bw, bh, isInline = false, animStart = 0) {
  const d = spec || {};
  const theme = d.theme || "dark";
  const isLight = theme === "light";
  const bg = isLight ? "#F8FAFC" : (isInline ? C.panelInline : C.panel);
  if (!isInline) drawCard(bx, by, bw, bh, 24, bg, C.border, 1.5);
  else drawCard(bx, by, bw, bh, 18, bg, C.border, 1.4, false);

  const hasTitle = Boolean(d.title) && !isInline;
  if (hasTitle) {
    const titleSz = fitFontSize(d.title, bw - 64, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
    ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
    ctx.fillStyle = isLight ? "#0F766E" : C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(d.title, bx + 32, by + 44);
  }

  const url = d._svg_url || d._asset_url || d._image_url || d.src || "";
  const img = MEDIA_CACHE.get(url);
  const padX = isInline ? 14 : 28;
  const padTop = hasTitle ? 82 : (isInline ? 12 : 28);
  const padBot = (d.caption && !isInline) ? 66 : (isInline ? 12 : 28);
  const ix = bx + padX, iy = by + padTop, iw = bw - padX * 2, ih = bh - padTop - padBot;

  if (img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    const fitCover = d.fit === "cover";
    const baseScale = fitCover
      ? Math.max(iw / img.naturalWidth, ih / img.naturalHeight)
      : Math.min(iw / img.naturalWidth, ih / img.naturalHeight);
    const zoom = d.ken_burns ? (1 + 0.055 * clamp((t - animStart) / 6.0)) : 1.0;
    const scale = baseScale * zoom;
    const dw = img.naturalWidth * scale, dh = img.naturalHeight * scale;
    const dx = ix + (iw - dw) / 2, dy = iy + (ih - dh) / 2;
    ctx.save();
    roundRectPath(ix, iy, iw, ih, 14);
    ctx.clip();
    if (theme === "invert") {
      ctx.filter = "invert(1) hue-rotate(180deg) contrast(1.15) brightness(1.06)";
      ctx.globalCompositeOperation = "screen";
    }
    ctx.drawImage(img, dx, dy, dw, dh);
    ctx.restore();
  }

  if (d.caption && !isInline) {
    const fz = fitFontSize(d.caption, bw - 64, "500", 21, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${fz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = isLight ? "#475569" : C.muted; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(d.caption, bx + bw / 2, by + bh - 34);
  }
}

// ============================================================
// DIAGRAM 10 (Lecture): Structured Comparison / Reference Table
// ============================================================
function rowMatchesBeat(row, activeBeatIdx) {
  if (activeBeatIdx < 0) return false;
  if (Array.isArray(row.beats)) return row.beats.includes(activeBeatIdx);
  if (row.beat !== undefined && row.beat !== null) return Number(row.beat) === activeBeatIdx;
  return false;
}

function rowReachedBeat(row, activeBeatIdx) {
  if (Array.isArray(row.beats) && row.beats.length) return activeBeatIdx >= Math.min(...row.beats);
  if (row.beat !== undefined && row.beat !== null) return activeBeatIdx >= Number(row.beat);
  return true;
}

function drawTablePanel(spec, t, bx, by, bw, bh, activeBeatIdx, animStart = 0) {
  const d = spec || {};
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  const titleSz = fitFontSize(d.title || "Reference Table", bw - 64, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  ctx.fillText(d.title || "Reference Table", bx + 32, by + 42);

  const cols = d.columns || [];
  const rows = d.rows || [];
  const padX = 28;
  const tx = bx + padX, tw = bw - padX * 2;
  const hasFooter = Boolean(d.footer_note || d.caption);
  const topY = by + 74;
  const botPad = hasFooter ? 56 : 24;
  const availH = Math.max(120, bh - 74 - botPad);
  const headH = cols.length ? 46 : 0;
  const nRows = Math.max(1, rows.length);
  const rowGap = nRows > 8 ? 5 : 8;
  const rowH = Math.max(30, Math.min(72, Math.floor((availH - headH - rowGap * Math.max(0, nRows - 1)) / nRows)));

  // Normalize column widths
  const rawW = cols.map(c => Number(c.width || (1 / Math.max(1, cols.length))));
  const sumW = rawW.reduce((a, b) => a + b, 0) || 1;
  const colXs = [];
  const colWs = [];
  let cx = tx;
  rawW.forEach((w) => {
    const cw = (w / sumW) * tw;
    colXs.push(cx);
    colWs.push(cw);
    cx += cw;
  });

  if (cols.length) {
    roundRectPath(tx, topY, tw, headH, 12);
    ctx.fillStyle = "rgba(45, 212, 191, 0.14)";
    ctx.fill();
    cols.forEach((col, ci) => {
      const lbl = col.label || "";
      const fz = fitFontSize(lbl, colWs[ci] - 18, "700", 19, 13, 'Consolas, monospace');
      ctx.font = `700 ${fz}px Consolas, monospace`;
      ctx.fillStyle = col.color === "gold" ? C.gold : C.teal;
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(lbl, colXs[ci] + 14, topY + headH / 2);
    });
  }

  const rowsTop = topY + headH + (headH ? 8 : 0);
  const revealByBeat = Boolean(d.reveal_by_beat);
  rows.forEach((row, ri) => {
    const reached = rowReachedBeat(row, activeBeatIdx);
    if (revealByBeat && !reached) return;
    const isHot = rowMatchesBeat(row, activeBeatIdx);
    const ry = rowsTop + ri * (rowH + rowGap);
    const pIn = easeOutCubic(prog(t, animStart + ri * 0.05, 0.35));
    const accent = row.accent === "gold" ? C.gold : row.accent === "coral" ? C.coral : row.accent === "emerald" ? C.emerald : C.teal;
    const fill = isHot ? C.goldBg : (ri % 2 === 0 ? C.rowEven : C.rowOdd);
    const stroke = isHot ? accent : "rgba(148, 163, 184, 0.14)";

    ctx.save();
    ctx.globalAlpha = pIn * (activeBeatIdx >= 0 && !isHot && !reached ? 0.50 : 1.0);
    drawCard(tx, ry, tw, rowH, 10, fill, stroke, isHot ? 2.0 : 1.0, false);
    if (isHot) {
      ctx.fillStyle = accent;
      roundRectPath(tx + 6, ry + 7, 4, rowH - 14, 2);
      ctx.fill();
    }
    const cells = Array.isArray(row) ? row : (row.cells || []);
    cells.forEach((cellVal, ci) => {
      if (ci >= colWs.length && colWs.length > 0) return;
      const cellX = (colXs[ci] ?? tx) + 14;
      const cellW = (colWs[ci] ?? tw) - 22;
      const txt = String(cellVal ?? "");
      const colCfg = cols[ci] || {};
      const cCol = (isHot && ci === 0) ? accent : (colCfg.color === "gold" ? C.gold : colCfg.color === "teal" ? C.teal : colCfg.color === "emerald" ? C.emerald : C.white);
      const maxFz = rowH >= 48 ? 22 : (rowH >= 38 ? 19 : 16);
      const fz = fitFontSize(txt, cellW, ci === 0 ? "700" : "500", maxFz, 13, '"Segoe UI", "Cambria Math", sans-serif');
      ctx.font = `${ci === 0 ? "700" : "500"} ${fz}px "Segoe UI", "Cambria Math", sans-serif`;
      ctx.fillStyle = cCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(txt, cellX, ry + rowH / 2);
    });
    ctx.restore();
  });

  const foot = d.footer_note || d.caption;
  if (foot) {
    const fz = fitFontSize(foot, tw, "600", 20, 14, '"Segoe UI", sans-serif');
    ctx.font = `600 ${fz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.gold; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(foot, bx + bw / 2, by + bh - 26);
  }
}

// ============================================================
// DIAGRAM 11 (Lecture): Single-Slide Rapid-Fire Exercise Digest
// ============================================================
function drawExerciseDigest(spec, t, bx, by, bw, bh, activeBeatIdx, animStart = 0) {
  const d = spec || {};
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  const titleSz = fitFontSize(d.title || "Quick Exercise Digest", bw - 64, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  ctx.fillText(d.title || "Quick Exercise Digest", bx + 32, by + 40);

  const rows = d.rows || [];
  const padX = 26;
  const tx = bx + padX, tw = bw - padX * 2;
  const hasLegend = Boolean(d.legend || d.caption);
  const headY = by + 68;
  const headH = 38;
  const botPad = hasLegend ? 46 : 20;
  const listTop = headY + headH + 8;
  const availH = Math.max(120, by + bh - botPad - listTop);
  const nRows = Math.max(1, rows.length);
  const gap = nRows > 10 ? 5 : 7;
  const rowH = Math.max(28, Math.min(58, Math.floor((availH - gap * Math.max(0, nRows - 1)) / nRows)));

  // Column proportions: Q# | Topic/Problem | Key Formula / Trick | Official Answer
  const wQ = Math.min(110, Math.round(tw * 0.085));
  const wAns = Math.min(340, Math.round(tw * 0.23));
  const wTopic = Math.round((tw - wQ - wAns) * 0.46);
  const wForm = tw - wQ - wAns - wTopic;
  const xQ = tx, xTopic = xQ + wQ, xForm = xTopic + wTopic, xAns = xForm + wForm;

  roundRectPath(tx, headY, tw, headH, 10);
  ctx.fillStyle = "rgba(45, 212, 191, 0.13)";
  ctx.fill();
  ctx.font = '700 16px Consolas, monospace';
  ctx.textAlign = "left"; ctx.textBaseline = "middle";
  ctx.fillStyle = C.teal; ctx.fillText("Q#", xQ + 14, headY + headH / 2);
  ctx.fillStyle = C.white; ctx.fillText("CONCEPT / PROBLEM", xTopic + 10, headY + headH / 2);
  ctx.fillStyle = C.gold; ctx.fillText("FORMULA / KEY IDEA", xForm + 10, headY + headH / 2);
  ctx.fillStyle = C.emerald; ctx.fillText("OFFICIAL ANSWER", xAns + 10, headY + headH / 2);

  rows.forEach((row, ri) => {
    const isHot = rowMatchesBeat(row, activeBeatIdx);
    const ry = listTop + ri * (rowH + gap);
    const pIn = easeOutCubic(prog(t, animStart + ri * 0.03, 0.30));
    const dimOthers = activeBeatIdx >= 0 && !isHot;
    const fill = isHot ? C.goldBg : (ri % 2 === 0 ? C.rowEven : C.rowOdd);
    const stroke = isHot ? C.gold : (row.hot ? "rgba(251, 191, 36, 0.30)" : "rgba(148, 163, 184, 0.14)");

    ctx.save();
    ctx.globalAlpha = pIn * (dimOthers ? 0.62 : 1.0);
    drawCard(tx, ry, tw, rowH, 9, fill, stroke, isHot ? 2.0 : 1.0, false);

    // Q# pill
    const qLbl = (row.hot ? "★ " : "") + String(row.q || "");
    const qFz = fitFontSize(qLbl, wQ - 16, "700", rowH >= 40 ? 18 : 15, 12, 'Consolas, monospace');
    ctx.font = `700 ${qFz}px Consolas, monospace`;
    ctx.fillStyle = isHot || row.hot ? C.gold : C.teal;
    ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(qLbl, xQ + 12, ry + rowH / 2);

    // Topic
    const tTxt = String(row.topic || "");
    const tFz = fitFontSize(tTxt, wTopic - 18, "600", rowH >= 40 ? 20 : 16, 12, '"Segoe UI", sans-serif');
    ctx.font = `600 ${tFz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.white;
    ctx.fillText(tTxt, xTopic + 10, ry + rowH / 2);

    // Formula / Trick
    const fTxt = String(row.formula || "");
    const fFz = fitFontSize(fTxt, wForm - 18, "600", rowH >= 40 ? 20 : 16, 12, '"Cambria Math", "Segoe UI", sans-serif');
    ctx.font = `600 ${fFz}px "Cambria Math", "Segoe UI", sans-serif`;
    ctx.fillStyle = isHot ? "#FDE68A" : "#CBD5E1";
    ctx.fillText(fTxt, xForm + 10, ry + rowH / 2);

    // Official Answer
    const aTxt = String(row.answer || "");
    const aFz = fitFontSize(aTxt, wAns - 20, "700", rowH >= 40 ? 19 : 15, 12, '"Segoe UI", "Cambria Math", sans-serif');
    ctx.font = `700 ${aFz}px "Segoe UI", "Cambria Math", sans-serif`;
    ctx.fillStyle = C.emerald;
    ctx.fillText(aTxt, xAns + 10, ry + rowH / 2);
    ctx.restore();
  });

  const leg = d.legend || d.caption;
  if (leg) {
    const lFz = fitFontSize(leg, tw, "600", 19, 13, '"Segoe UI", sans-serif');
    ctx.font = `600 ${lFz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.gold; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(leg, bx + bw / 2, by + bh - 22);
  }
}

function drawPromptFigure(fig, t, fx, fy, fw, fh, alpha) {
  if (!fig) return;
  ctx.save();
  ctx.globalAlpha = alpha;
  const kind = fig.kind || (fig.svg ? "svg_diagram" : (fig.src || fig._asset_url ? "image_diagram" : "svg_diagram"));
  if (kind === "circuit_diagram") drawCircuitDiagram(fig, t, fx, fy, fw, fh, true);
  else if (kind === "molecule_diagram") drawMoleculeDiagram(fig, t, fx, fy, fw, fh, true);
  else if (kind === "svg_diagram" || kind === "image_diagram" || kind === "svg" || kind === "image") drawSvgOrImageDiagram(fig, t, fx, fy, fw, fh, true);
  else drawMiniGraph(fig, fx, fy, fw, fh, alpha);
  ctx.restore();
}

// ============================================================
// DIAGRAM 6 (Universal): Structured Formula / Concept / Law Panel
// ============================================================
function drawKeyPointsPanel(scene, t, bx, by, bw, bh) {
  const d = scene.data.diagram || {};
  drawCard(bx, by, bw, bh, 24, C.panel, C.border, 1.5);
  const titleSz = fitFontSize(d.title || "Key Concept & Visual Notes", bw - 64, "700", 26, 19, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal;
  ctx.textAlign = "left";
  ctx.fillText(d.title || "Key Concept & Visual Notes", bx + 32, by + 46);

  const cards = d.cards || [];
  const tProof = t - scene.proof_start;
  const n = Math.max(1, cards.length);
  const gap = n >= 4 ? 16 : 22;
  const cardH = Math.min(168, Math.floor((bh - 116 - gap * (n - 1)) / n));
  const maxTextW = bw - 108;

  cards.forEach((item, idx) => {
    const p = easeOutExpo(prog(tProof, 0.2 + idx * 0.35, 0.55));
    if (p <= 0.01) return;
    const y = by + 86 + idx * (cardH + gap) + (1 - p) * 24;
    const col = item.accent === "gold" ? C.gold : item.accent === "coral" ? C.coral : item.accent === "emerald" ? C.emerald : C.teal;
    ctx.save();
    ctx.globalAlpha = p;
    drawCard(bx + 30, y, bw - 60, cardH, 18, C.panelSoft, col, 1.6, false);
    const hf = fitFontSize(item.heading || "", maxTextW, "700", 20, 15, 'Consolas, monospace');
    ctx.font = `700 ${hf}px Consolas, monospace`;
    ctx.fillStyle = col; ctx.fillText(item.heading || "", bx + 54, y + 26);
    const formulaText = item.formula || "";
    if (hasInlineMatrix(formulaText) || hasRichMathFeatures(formulaText)) {
      drawRichMathLine(formulaText, bx + 54, y + Math.round(cardH * 0.52), maxTextW, 28, 15, Math.max(54, cardH - 68), C.white, "700", '"Cambria Math", Cambria, serif');
    } else {
      const ff = fitFontSize(formulaText, maxTextW, "700", 31, 20, '"Cambria Math", serif');
      ctx.font = `700 ${ff}px "Cambria Math", serif`;
      ctx.fillStyle = C.white; ctx.fillText(formulaText, bx + 54, y + Math.round(cardH * 0.54));
    }
    const nf = fitFontSize(item.note || "", maxTextW, "500", 22, 16, '"Segoe UI", sans-serif');
    ctx.font = `500 ${nf}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.muted; ctx.fillText(item.note || "", bx + 54, y + cardH - 22);
    ctx.restore();
  });
}

// ============================================================
// DIAGRAM 12 (Cinematic): Glowing Mind Map + Camera Journey
// ============================================================
function cinemaAccent(name) {
  if (name === "gold") return C.gold;
  if (name === "coral") return C.coral;
  if (name === "emerald") return C.emerald;
  if (name === "indigo") return C.indigo;
  return C.teal;
}

function cinemaAccentRgba(name, a) {
  if (name === "gold") return `rgba(251, 191, 36, ${a})`;
  if (name === "coral") return `rgba(251, 113, 133, ${a})`;
  if (name === "emerald") return `rgba(52, 211, 153, ${a})`;
  if (name === "indigo") return `rgba(129, 140, 248, ${a})`;
  return `rgba(45, 212, 191, ${a})`;
}

function drawGlyphIcon(icon, cx, cy, r, color) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = Math.max(1.8, r * 0.16);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  if (icon === "bolt") {
    ctx.beginPath();
    ctx.moveTo(cx + r * 0.15, cy - r * 0.72);
    ctx.lineTo(cx - r * 0.42, cy + r * 0.05);
    ctx.lineTo(cx + r * 0.05, cy + r * 0.05);
    ctx.lineTo(cx - r * 0.18, cy + r * 0.75);
    ctx.lineTo(cx + r * 0.46, cy - r * 0.08);
    ctx.lineTo(cx - r * 0.02, cy - r * 0.08);
    ctx.closePath();
    ctx.stroke();
  } else if (icon === "atom") {
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.18, 0, Math.PI * 2); ctx.fill();
    for (let k = 0; k < 3; k++) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate((k * Math.PI) / 3);
      ctx.beginPath(); ctx.ellipse(0, 0, r * 0.78, r * 0.30, 0, 0, Math.PI * 2); ctx.stroke();
      ctx.restore();
    }
  } else if (icon === "flask") {
    ctx.beginPath();
    ctx.moveTo(cx - r * 0.24, cy - r * 0.68); ctx.lineTo(cx + r * 0.24, cy - r * 0.68);
    ctx.moveTo(cx - r * 0.16, cy - r * 0.68); ctx.lineTo(cx - r * 0.16, cy - r * 0.20);
    ctx.lineTo(cx - r * 0.62, cy + r * 0.56);
    ctx.quadraticCurveTo(cx - r * 0.68, cy + r * 0.72, cx - r * 0.45, cy + r * 0.72);
    ctx.lineTo(cx + r * 0.45, cy + r * 0.72);
    ctx.quadraticCurveTo(cx + r * 0.68, cy + r * 0.72, cx + r * 0.62, cy + r * 0.56);
    ctx.lineTo(cx + r * 0.16, cy - r * 0.20); ctx.lineTo(cx + r * 0.16, cy - r * 0.68);
    ctx.stroke();
  } else if (icon === "battery") {
    roundRectPath(cx - r * 0.62, cy - r * 0.38, r * 1.12, r * 0.76, 3);
    ctx.stroke();
    ctx.fillRect(cx + r * 0.50, cy - r * 0.18, r * 0.16, r * 0.36);
    ctx.fillRect(cx - r * 0.44, cy - r * 0.20, r * 0.32, r * 0.40);
  } else if (icon === "dna") {
    for (let s = -1; s <= 1; s += 2) {
      ctx.beginPath();
      for (let i = 0; i <= 16; i++) {
        const u = i / 16;
        const yy = cy - r * 0.7 + u * r * 1.4;
        const xx = cx + s * Math.sin(u * Math.PI * 2.2) * r * 0.42;
        if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.stroke();
    }
  } else {
    // ring / molecule
    for (let i = 0; i < 6; i++) {
      const a = (i * Math.PI) / 3 - Math.PI / 6;
      const vx = cx + Math.cos(a) * r * 0.62, vy = cy + Math.sin(a) * r * 0.62;
      if (i === 0) ctx.beginPath(), ctx.moveTo(vx, vy); else ctx.lineTo(vx, vy);
    }
    ctx.closePath(); ctx.stroke();
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.30, 0, Math.PI * 2); ctx.stroke();
  }
  ctx.restore();
}

function resolveMindmapCamSpec(cam, nodeMap) {
  if (!cam) return { x: 0.5, y: 0.5, zoom: 1.0 };
  if (cam.focus && cam.focus !== "all" && nodeMap[cam.focus]) {
    const n = nodeMap[cam.focus];
    return { x: cam.x ?? n.x, y: cam.y ?? n.y, zoom: cam.zoom ?? 1.72 };
  }
  return { x: cam.x ?? 0.5, y: cam.y ?? 0.5, zoom: cam.zoom ?? 1.0 };
}

function evalCubicBezier(p0, p1, p2, p3, u) {
  const m = 1 - u;
  return {
    x: m * m * m * p0.x + 3 * m * m * u * p1.x + 3 * m * u * u * p2.x + u * u * u * p3.x,
    y: m * m * m * p0.y + 3 * m * m * u * p1.y + 3 * m * u * u * p2.y + u * u * u * p3.y,
  };
}

function drawMindmapJourney(scene, t, bx, by, bw, bh, animStart = 0) {
  const d = scene.data.diagram || {};
  drawCard(bx, by, bw, bh, 24, "rgba(6, 11, 25, 0.92)", C.border, 1.5);

  const nodes = d.nodes || [];
  const edges = d.edges || [];
  const nodeMap = {};
  nodes.forEach(n => { nodeMap[n.id] = n; });

  const beats = scene.beats || [];
  let activeIdx = 0;
  for (let i = 0; i < beats.length; i++) {
    if (t >= beats[i].start - 0.05) activeIdx = i;
  }
  const curBeat = beats[activeIdx] || null;
  const prevBeat = activeIdx > 0 ? beats[activeIdx - 1] : null;
  const c0 = prevBeat ? resolveMindmapCamSpec(prevBeat.camera || d.initial_camera, nodeMap) : resolveMindmapCamSpec(d.initial_camera, nodeMap);
  const c1 = curBeat ? resolveMindmapCamSpec(curBeat.camera || d.initial_camera, nodeMap) : resolveMindmapCamSpec(d.initial_camera, nodeMap);
  const transDur = (curBeat && curBeat.camera && curBeat.camera.duration) || 1.25;
  const uCam = curBeat ? easeInOutQuart(prog(t, curBeat.start, transDur)) : 1.0;

  let camX = c0.x + (c1.x - c0.x) * uCam + 0.003 * Math.sin(t * 0.42);
  let camY = c0.y + (c1.y - c0.y) * uCam + 0.002 * Math.cos(t * 0.34);
  const beatAge = Math.max(0, t - (curBeat ? curBeat.start : animStart));
  const camZ = Math.max(0.85, c0.zoom + (c1.zoom - c0.zoom) * uCam + 0.014 * clamp(beatAge / 8.0));

  if (camZ > 1.04) {
    const halfSpan = 0.5 / camZ;
    camX = clamp(camX, halfSpan * 0.70, 1 - halfSpan * 0.70);
    camY = clamp(camY, halfSpan * 0.70, 1 - halfSpan * 0.70);
  }

  const hiRaw = (curBeat && Array.isArray(curBeat.highlight_nodes) && curBeat.highlight_nodes.length)
    ? curBeat.highlight_nodes
    : (curBeat && curBeat.camera && curBeat.camera.focus && curBeat.camera.focus !== "all" ? [curBeat.camera.focus] : []);
  const hiSet = new Set(hiRaw);
  hiRaw.forEach(id => {
    const n = nodeMap[id];
    if (n && n.pillar) hiSet.add(n.pillar);
  });
  const hasFocus = hiSet.size > 0;

  ctx.save();
  roundRectPath(bx + 2, by + 2, bw - 4, bh - 4, 22);
  ctx.clip();

  // Parallax cosmic nebula + faint hexagons behind camera
  const pxOff = (camX - 0.5) * -bw * 0.25;
  const pyOff = (camY - 0.5) * -bh * 0.25;
  [
    { x: 0.20, y: 0.52, r: 420, c: "rgba(45, 212, 191, 0.09)" },
    { x: 0.50, y: 0.52, r: 380, c: "rgba(52, 211, 153, 0.08)" },
    { x: 0.80, y: 0.52, r: 440, c: "rgba(251, 191, 36, 0.08)" },
  ].forEach(neb => {
    const nx = bx + neb.x * bw + pxOff, ny = by + neb.y * bh + pyOff;
    const ng = ctx.createRadialGradient(nx, ny, 20, nx, ny, neb.r);
    ng.addColorStop(0, neb.c); ng.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = ng; ctx.fillRect(bx, by, bw, bh);
  });

  // World-space transform for continuous camera journey
  ctx.save();
  ctx.translate(bx + bw / 2, by + bh / 2);
  ctx.scale(camZ, camZ);
  ctx.translate(-camX * bw, -camY * bh);

  // 1. Pillar background containers
  nodes.filter(n => n.kind === "pillar_bg").forEach(n => {
    const nw = (n.w || 0.29) * bw, nh = (n.h || 0.72) * bh;
    const nx = n.x * bw - nw / 2, ny = n.y * bh - nh / 2;
    const col = cinemaAccent(n.accent);
    const active = !hasFocus || hiSet.has(n.id);
    ctx.save();
    ctx.globalAlpha = active ? 0.95 : 0.42;
    drawCard(nx, ny, nw, nh, 22, "rgba(13, 21, 42, 0.62)", cinemaAccentRgba(n.accent, active ? 0.55 : 0.20), active ? 2.0 : 1.2, false);
    ctx.fillStyle = col;
    roundRectPath(nx + 12, ny, nw - 24, 5, 3);
    ctx.fill();
    ctx.restore();
  });

  // 2. Glowing Edges & Traveling Energy Packets
  edges.forEach((edge, ei) => {
    const a = nodeMap[edge.from], b = nodeMap[edge.to];
    if (!a || !b) return;
    const ax = a.x * bw, ay = a.y * bh;
    const bxPt = b.x * bw, byPt = b.y * bh;
    const dx = bxPt - ax, dy = byPt - ay;
    const isBridge = edge.style === "bridge" || edge.style === "dashed";
    const p0 = { x: ax, y: ay };
    const p3 = { x: bxPt, y: byPt };
    let p1, p2;
    if (Math.abs(dx) > Math.abs(dy) * 1.2) {
      p1 = { x: ax + dx * 0.45, y: ay };
      p2 = { x: bxPt - dx * 0.45, y: byPt };
    } else {
      p1 = { x: ax, y: ay + dy * 0.45 };
      p2 = { x: bxPt, y: byPt - dy * 0.45 };
    }
    const edgeHi = !hasFocus || (hiSet.has(edge.from) && hiSet.has(edge.to)) || (hiSet.has(edge.to) && a.kind === "hub");
    const col = cinemaAccent(edge.accent || b.accent || "teal");

    ctx.save();
    ctx.globalAlpha = edgeHi ? 0.92 : 0.28;
    ctx.strokeStyle = col;
    ctx.lineWidth = isBridge ? 2.6 : 2.2;
    if (isBridge) ctx.setLineDash([9, 7]);
    if (edgeHi) { ctx.shadowColor = col; ctx.shadowBlur = 12; }
    ctx.beginPath();
    ctx.moveTo(p0.x, p0.y);
    ctx.bezierCurveTo(p1.x, p1.y, p2.x, p2.y, p3.x, p3.y);
    ctx.stroke();
    ctx.setLineDash([]);

    // Traveling photon pulse
    if (edge.pulse !== false && edgeHi) {
      const pu = (t * 0.42 + ei * 0.19) % 1.0;
      const pt = evalCubicBezier(p0, p1, p2, p3, pu);
      ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = col; ctx.shadowBlur = 18;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 4.5, 0, Math.PI * 2); ctx.fill();
    }

    if (edge.label && (edgeHi || camZ > 1.2)) {
      const mid = evalCubicBezier(p0, p1, p2, p3, 0.5);
      const lf = '700 16px Consolas, monospace';
      ctx.font = lf;
      const lw = ctx.measureText(edge.label).width + 24;
      drawPill(mid.x - lw / 2, mid.y - 15, edge.label, col, "rgba(7, 12, 26, 0.94)", lf, 12, 30);
    }
    ctx.restore();
  });

  // 3. Mindmap Nodes (hub, pillar, unit)
  nodes.filter(n => n.kind !== "pillar_bg").forEach(n => {
    const nw = (n.w || (n.kind === "hub" ? 0.56 : 0.25)) * bw;
    const nh = (n.h || (n.kind === "hub" ? 0.105 : n.kind === "pillar" ? 0.10 : 0.115)) * bh;
    const nx = n.x * bw - nw / 2, ny = n.y * bh - nh / 2;
    const col = cinemaAccent(n.accent);
    const isHi = !hasFocus || hiSet.has(n.id);
    const isDirect = hiSet.has(n.id);
    const pop = isDirect ? (1 + 0.025 * (0.5 + 0.5 * Math.sin(t * 3.0))) : 1.0;

    ctx.save();
    ctx.globalAlpha = isHi ? 1.0 : 0.44;
    ctx.translate(n.x * bw, n.y * bh);
    ctx.scale(pop, pop);
    ctx.translate(-n.x * bw, -n.y * bh);

    if (isDirect) { ctx.shadowColor = col; ctx.shadowBlur = 24; }
    const fill = n.kind === "hub"
      ? C.panelActive
      : n.kind === "pillar"
        ? C.panelDeep
        : (isDirect ? C.panelActive : C.panelMuted);
    drawCard(nx, ny, nw, nh, 16, fill, isDirect ? col : cinemaAccentRgba(n.accent, 0.45), isDirect ? 2.4 : 1.4, false);
    ctx.shadowBlur = 0;

    if (n.kind === "hub") {
      const tSz = fitFontSize(n.title || "", nw - 60, "700", 34, 22, '"Bahnschrift", "Segoe UI", sans-serif');
      ctx.font = `700 ${tSz}px "Bahnschrift", "Segoe UI", sans-serif`;
      ctx.fillStyle = C.white; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(n.title || "", n.x * bw, ny + nh * 0.36);
      if (n.subtitle) {
        const sSz = fitFontSize(n.subtitle, nw - 56, "500", 21, 15, '"Segoe UI", sans-serif');
        ctx.font = `500 ${sSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = col;
        ctx.fillText(n.subtitle, n.x * bw, ny + nh * 0.72);
      }
    } else if (n.kind === "pillar") {
      if (n.icon) drawGlyphIcon(n.icon, nx + 34, ny + nh * 0.50, Math.min(20, nh * 0.28), col);
      const tx = n.icon ? nx + 62 : nx + 20;
      const tMaxW = nw - (tx - nx) - 18;
      const tSz = fitFontSize(n.title || "", tMaxW, "700", 26, 18, '"Bahnschrift", "Segoe UI", sans-serif');
      ctx.font = `700 ${tSz}px "Bahnschrift", "Segoe UI", sans-serif`;
      ctx.fillStyle = col; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(n.title || "", tx, ny + (n.subtitle ? nh * 0.35 : nh * 0.5));
      if (n.subtitle) {
        const sSz = fitFontSize(n.subtitle, tMaxW, "500", 19, 14, '"Segoe UI", sans-serif');
        ctx.font = `500 ${sSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = "#CBD5E1";
        ctx.fillText(n.subtitle, tx, ny + nh * 0.72);
      }
    } else {
      // Unit node card
      ctx.fillStyle = col;
      roundRectPath(nx + 10, ny + 10, 5, nh - 20, 3);
      ctx.fill();
      let headY = ny + 21;
      let textLeft = nx + 24;
      if (n.badge) {
        const bf = '700 16px Consolas, monospace';
        ctx.font = bf;
        const bwPill = drawPill(textLeft, ny + 8, n.badge, col, cinemaAccentRgba(n.accent, 0.16), bf, 10, 26);
        textLeft += bwPill + 10;
      }
      if (n.icon) {
        drawGlyphIcon(n.icon, nx + nw - 24, ny + 21, 12, col);
      }
      const titleMaxW = nw - (textLeft - nx) - (n.icon ? 42 : 16);
      const tSz = fitFontSize(n.title || "", titleMaxW, "700", 22, 16, '"Segoe UI", sans-serif');
      ctx.font = `700 ${tSz}px "Segoe UI", sans-serif`;
      ctx.fillStyle = C.white; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(n.title || "", textLeft, headY);

      if (n.prereq) {
        const pTxt = `Need: ${n.prereq}`;
        const pSz = fitFontSize(pTxt, nw - 36, "600", 17, 13, '"Segoe UI", sans-serif');
        ctx.font = `600 ${pSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = "#94A3B8";
        ctx.fillText(pTxt, nx + 24, ny + nh * 0.59);
      }
      if (n.real_life) {
        const rTxt = `Life: ${n.real_life}`;
        const rSz = fitFontSize(rTxt, nw - 36, "600", 17, 13, '"Segoe UI", sans-serif');
        ctx.font = `600 ${rSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = "#FDE68A";
        ctx.fillText(rTxt, nx + 24, ny + nh * 0.83);
      }
    }
    ctx.restore();
  });

  ctx.restore();

  // Top overlay HUD badge
  const hudTitle = d.title || "CLASS 12 CHEMISTRY MIND MAP";
  drawPill(bx + 20, by + 16, hudTitle, C.teal, "rgba(10, 17, 36, 0.88)", '700 19px Consolas, monospace', 16, 36);
  const zoomLbl = camZ > 1.08 ? `CAMERA ZOOM ${camZ.toFixed(1)}x` : "FULL TEXTBOOK MAP";
  ctx.font = '700 17px Consolas, monospace';
  const zw = ctx.measureText(zoomLbl).width + 30;
  drawPill(bx + bw - 20 - zw, by + 16, zoomLbl, C.gold, "rgba(10, 17, 36, 0.88)", '700 17px Consolas, monospace', 15, 34);

  ctx.restore();
}

// ============================================================
// DIAGRAM 13 (Cinematic): 3D Molecular & Chemical Reaction Cinema
// ============================================================
function draw3DSphere(cx, cy, r, baseCol, lightCol, label = "", labelCol = "#FFFFFF") {
  ctx.save();
  ctx.shadowColor = "rgba(0, 0, 0, 0.45)";
  ctx.shadowBlur = Math.max(8, r * 0.55);
  ctx.shadowOffsetY = Math.max(3, r * 0.22);
  const g = ctx.createRadialGradient(cx - r * 0.40, cy - r * 0.40, r * 0.04, cx, cy, r);
  g.addColorStop(0, "rgba(255, 255, 255, 0.72)");
  g.addColorStop(0.24, lightCol);
  g.addColorStop(0.62, baseCol);
  g.addColorStop(1, "rgba(5, 9, 20, 0.94)");
  ctx.fillStyle = g;
  ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fill();
  ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
  ctx.strokeStyle = "rgba(255,255,255,0.22)";
  ctx.lineWidth = 1.2;
  ctx.stroke();
  if (label) {
    const fz = Math.max(11, Math.round(r * 0.62));
    ctx.font = `700 ${fz}px "Segoe UI", sans-serif`;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.strokeStyle = "rgba(5, 9, 20, 0.92)";
    ctx.lineWidth = Math.max(3.4, fz * 0.28);
    ctx.lineJoin = "round";
    ctx.strokeText(label, cx, cy + 1);
    ctx.fillStyle = labelCol;
    ctx.fillText(label, cx, cy + 1);
  }
  ctx.restore();
}

function draw3DBondLine(x1, y1, x2, y2, lw, color, dashed = false) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = lw;
  ctx.lineCap = "round";
  if (dashed) ctx.setLineDash([6, 6]);
  ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  ctx.restore();
}

function project3DPoint(x, y, z, cx, cy, scale, rotY, rotX = 0.24) {
  const cy1 = Math.cos(rotY), sy1 = Math.sin(rotY);
  const x1 = x * cy1 + z * sy1;
  const z1 = -x * sy1 + z * cy1;
  const cx1 = Math.cos(rotX), sx1 = Math.sin(rotX);
  const y2 = y * cx1 - z1 * sx1;
  const z2 = y * sx1 + z1 * cx1;
  const persp = 4.2 / Math.max(1.5, 4.2 - z2 * 0.45);
  return { x: cx + x1 * scale * persp, y: cy + y2 * scale * persp, z: z2, s: persp };
}

function drawWaterDipole(cx, cy, r, ang, alpha = 1) {
  ctx.save();
  ctx.globalAlpha *= alpha;
  const ox = cx, oy = cy;
  const h1x = ox + Math.cos(ang - 0.91) * r * 1.18, h1y = oy + Math.sin(ang - 0.91) * r * 1.18;
  const h2x = ox + Math.cos(ang + 0.91) * r * 1.18, h2y = oy + Math.sin(ang + 0.91) * r * 1.18;
  draw3DBondLine(ox, oy, h1x, h1y, 2.5, "#94A3B8");
  draw3DBondLine(ox, oy, h2x, h2y, 2.5, "#94A3B8");
  draw3DSphere(ox, oy, r * 0.62, "#DC2626", "#FCA5A5", "O");
  draw3DSphere(h1x, h1y, r * 0.36, "#94A3B8", "#F8FAFC", "");
  draw3DSphere(h2x, h2y, r * 0.36, "#94A3B8", "#F8FAFC", "");
  ctx.restore();
}

function drawChemistryCinema(spec, t, bx, by, bw, bh, animStart = 0, beatDur = 8.0) {
  const d = spec || {};
  const lt = Math.max(0, t - animStart);
  drawCard(bx, by, bw, bh, 24, "rgba(7, 12, 27, 0.94)", C.border, 1.5);

  const stageTitle = d.title || "Chemistry Visualization";
  const tSz = fitFontSize(stageTitle, bw * 0.52, "700", 28, 20, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${tSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  ctx.fillText(stageTitle, bx + 32, by + 38);

  if (d.equation) {
    const eqSz = fitFontSize(d.equation, bw * 0.42, "700", 20, 16, '"Cambria Math", Consolas, serif');
    const eqFont = `700 ${eqSz}px "Cambria Math", Consolas, serif`;
    ctx.font = eqFont;
    const eqW = Math.min(bw * 0.44, ctx.measureText(d.equation).width + 32);
    drawPill(bx + bw - 28 - eqW, by + 18, d.equation, C.gold, C.goldBg, eqFont, 16, 40);
  }

  const hasFooter = Boolean(d.prereq || d.real_life || d.caption);
  const vx = bx + 32, vy = by + 72, vw = bw - 64, vh = bh - (hasFooter ? 148 : 98);
  drawCard(vx, vy, vw, vh, 18, C.panelInline, C.border, 1.2, false);

  const preset = d.preset || "three_world_overview";
  const mode = d.mode || "";
  const cx = vx + vw / 2, cy = vy + vh / 2;

  ctx.save();
  roundRectPath(vx + 2, vy + 2, vw - 4, vh - 4, 16);
  ctx.clip();

  if (preset === "three_world_overview") {
    // Central 3D spinning atom + 3 glowing world satellites
    const rot = t * 0.7;
    const rings = [
      { ang: 0.35, col: C.teal },
      { ang: -0.70, col: C.emerald },
      { ang: 1.40, col: C.gold },
    ];
    rings.forEach((rg, ri) => {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(rg.ang + t * 0.18 * (ri % 2 === 0 ? 1 : -1));
      ctx.strokeStyle = rg.col; ctx.globalAlpha = 0.45; ctx.lineWidth = 2.6;
      ctx.beginPath(); ctx.ellipse(0, 0, 155, 58, 0, 0, Math.PI * 2); ctx.stroke();
      const ea = t * 1.9 + ri * 2.1;
      ctx.globalAlpha = 1.0; ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = rg.col; ctx.shadowBlur = 16;
      ctx.beginPath(); ctx.arc(Math.cos(ea) * 155, Math.sin(ea) * 58, 7, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    });
    draw3DSphere(cx, cy, 44, "#0F766E", C.teal, "12th", "#FFFFFF");

    const worlds = [
      { x: vx + vw * 0.20, y: vy + vh * 0.28, title: "PHYSICAL", sub: "Quantities • Electricity • Speed", icon: "bolt", accent: "teal", col: C.teal },
      { x: vx + vw * 0.80, y: vy + vh * 0.28, title: "INORGANIC", sub: "d/f Elements • 3D Complexes", icon: "atom", accent: "emerald", col: C.emerald },
      { x: vx + vw * 0.50, y: vy + vh * 0.82, title: "ORGANIC", sub: "Carbon Functional Groups • Life", icon: "flask", accent: "gold", col: C.gold },
    ];
    worlds.forEach((w, wi) => {
      const pulse = 0.5 + 0.5 * Math.sin(t * 2.2 + wi * 2.0);
      ctx.save();
      ctx.strokeStyle = w.col; ctx.globalAlpha = 0.45 + 0.25 * pulse; ctx.lineWidth = 2.4; ctx.setLineDash([8, 6]);
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(w.x, w.y); ctx.stroke();
      ctx.setLineDash([]);
      const cw = 390, ch = 116;
      ctx.globalAlpha = 1.0;
      ctx.shadowColor = w.col; ctx.shadowBlur = 18 * pulse;
      drawCard(w.x - cw / 2, w.y - ch / 2, cw, ch, 18, "rgba(15, 25, 50, 0.94)", w.col, 2.0, false);
      ctx.shadowBlur = 0;
      drawGlyphIcon(w.icon, w.x - cw / 2 + 44, w.y, 24, w.col);
      ctx.font = '700 26px "Bahnschrift", "Segoe UI", sans-serif';
      ctx.fillStyle = w.col; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(w.title, w.x - cw / 2 + 84, w.y - 16);
      const subSzW = fitFontSize(w.sub, cw - 98, "500", 20, 15, '"Segoe UI", sans-serif');
      ctx.font = `500 ${subSzW}px "Segoe UI", sans-serif`;
      ctx.fillStyle = "#E2E8F0";
      ctx.fillText(w.sub, w.x - cw / 2 + 84, w.y + 18);
      ctx.restore();
    });

  } else if (preset === "salt_dissolution") {
    // NaCl crystal lattice left -> water dipoles hydrating ions right
    const lx0 = vx + vw * 0.22, ly0 = vy + vh * 0.52;
    const cols = 4, rows = 3, sp = 56;
    const dissolve = clamp(lt / 4.8);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const isNa = (r + c) % 2 === 0;
        const baseX = lx0 + (c - 1.5) * sp;
        const baseY = ly0 + (r - 1.0) * sp;
        const outerIdx = (c === 3 ? 0 : (c === 2 && r !== 1 ? 1 : -1));
        let ix = baseX, iy = baseY;
        if (outerIdx >= 0) {
          const pull = easeOutCubic(clamp((dissolve - outerIdx * 0.25) * 1.4));
          ix = baseX + pull * (vw * 0.34 + (r - 1) * 45);
          iy = baseY + pull * ((r - 1) * 58 + Math.sin(t * 1.8 + r) * 10);
          if (pull > 0.35) {
            for (let w = 0; w < 4; w++) {
              const wa = t * 1.1 + w * Math.PI / 2 + r;
              drawWaterDipole(ix + Math.cos(wa) * 52, iy + Math.sin(wa) * 52, 16, wa + (isNa ? Math.PI : 0), pull);
            }
          }
        }
        draw3DSphere(ix, iy, isNa ? 20 : 25, isNa ? "#7C3AED" : "#059669", isNa ? "#C4B5FD" : "#6EE7B7", isNa ? "Na⁺" : "Cl⁻");
      }
    }
    // Free swimming water molecules
    for (let k = 0; k < 5; k++) {
      const wx = vx + vw * (0.48 + 0.14 * Math.sin(t * 0.7 + k));
      const wy = vy + vh * (0.18 + 0.16 * k) + Math.cos(t * 0.9 + k) * 12;
      drawWaterDipole(wx, wy, 14, t * 0.6 + k, 0.85);
    }
    // Right-side Concentration & Colligative meter
    const mx = vx + vw * 0.72, my = vy + 46, mw = vw * 0.24, mh = vh - 92;
    drawCard(mx, my, mw, mh, 18, "rgba(15, 25, 48, 0.90)", C.teal, 1.6, false);
    ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
    ctx.fillText("SOLUTIONS CORE", mx + mw / 2, my + 34);
    const items = [
      { lbl: "Molarity (M)", val: "mol / L soln", c: C.teal },
      { lbl: "Molality (m)", val: "mol / kg solv", c: C.emerald },
      { lbl: "Raoult's Law", val: "p = p° · χ", c: C.gold },
      { lbl: "Colligative", val: "RLVP, ΔTb, ΔTf, π", c: C.coral },
    ];
    items.forEach((it, idx) => {
      const iy = my + 74 + idx * Math.floor((mh - 92) / 4);
      drawCard(mx + 16, iy, mw - 32, Math.floor((mh - 110) / 4), 12, "rgba(8, 14, 30, 0.85)", it.c, 1.2, false);
      const lSzS = fitFontSize(it.lbl, mw - 56, "700", 20, 16, '"Segoe UI", sans-serif');
      ctx.font = `700 ${lSzS}px "Segoe UI", sans-serif`; ctx.fillStyle = it.c; ctx.textAlign = "left";
      ctx.fillText(it.lbl, mx + 28, iy + 24);
      const vSzS = fitFontSize(it.val, mw - 56, "600", 19, 15, 'Consolas, monospace');
      ctx.font = `600 ${vSzS}px Consolas, monospace`; ctx.fillStyle = C.white;
      ctx.fillText(it.val, mx + 28, iy + 54);
    });
    ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.muted; ctx.textAlign = "center";
    ctx.fillText("NaCl Crystal Lattice", lx0, vy + vh - 32);
    ctx.fillStyle = C.teal;
    ctx.fillText("Hydrated Ions in Water", vx + vw * 0.54, vy + vh - 32);

  } else if (preset === "galvanic_cell") {
    // Left Zn Beaker, Right Cu Beaker, Salt Bridge, Top Wire + Bulb + e- flow
    const bW = 290, bH = 260;
    const b1x = vx + vw * 0.20, b2x = vx + vw * 0.80, byB = vy + vh * 0.62;
    [
      { x: b1x, title: "ANODE (−) • Zn", liq: "rgba(56, 189, 248, 0.18)", elec: "#94A3B8", note: "Zn → Zn²⁺ + 2e⁻", col: C.teal },
      { x: b2x, title: "CATHODE (+) • Cu", liq: "rgba(37, 99, 235, 0.24)", elec: "#D97706", note: "Cu²⁺ + 2e⁻ → Cu", col: C.gold },
    ].forEach(bk => {
      drawCard(bk.x - bW / 2, byB - bH / 2, bW, bH, 16, bk.liq, "rgba(148,163,184,0.45)", 2.0, false);
      ctx.fillStyle = bk.elec;
      roundRectPath(bk.x - 22, byB - bH / 2 - 28, 44, bH * 0.72, 6); ctx.fill();
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = bk.col; ctx.textAlign = "center";
      ctx.fillText(bk.title, bk.x, byB + bH / 2 + 26);
      ctx.font = '700 20px "Cambria Math", serif'; ctx.fillStyle = C.white;
      ctx.fillText(bk.note, bk.x, byB + bH / 2 + 56);
    });
    // Salt bridge
    ctx.save();
    ctx.strokeStyle = "rgba(52, 211, 153, 0.75)"; ctx.lineWidth = 22; ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(b1x + 70, byB + 10);
    ctx.lineTo(b1x + 70, byB - 145);
    ctx.quadraticCurveTo(cx, byB - 190, b2x - 70, byB - 145);
    ctx.lineTo(b2x - 70, byB + 10);
    ctx.stroke();
    ctx.font = '700 19px Consolas, monospace'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
    ctx.fillText("Salt Bridge (K⁺ / NO₃⁻)", cx, byB - 115);
    ctx.restore();

    // Overhead wire + glowing bulb
    const wireY = vy + 64;
    ctx.save();
    ctx.strokeStyle = C.gold; ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(b1x, byB - bH / 2 - 28); ctx.lineTo(b1x, wireY);
    ctx.lineTo(b2x, wireY); ctx.lineTo(b2x, byB - bH / 2 - 28);
    ctx.stroke();
    // Moving electron sparks along wire
    for (let e = 0; e < 6; e++) {
      const eu = (t * 0.35 + e / 6) % 1.0;
      const ex = b1x + (b2x - b1x) * eu;
      draw3DSphere(ex, wireY, 10, "#D97706", "#FEF08A", "e⁻", "#1E293B");
    }
    // Glowing bulb / voltmeter at top center
    const glow = 0.7 + 0.3 * Math.sin(t * 4.0);
    ctx.shadowColor = C.gold; ctx.shadowBlur = 32 * glow;
    drawCard(cx - 105, wireY - 32, 210, 64, 32, "rgba(66, 32, 6, 0.94)", C.gold, 2.4, false);
    ctx.shadowBlur = 0;
    ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText("⚡ E° = 1.10 V", cx, wireY);
    ctx.restore();

    // Dissolving Zn2+ and plating Cu2+
    for (let i = 0; i < 3; i++) {
      const u1 = (t * 0.45 + i * 0.33) % 1.0;
      draw3DSphere(b1x + 28 + u1 * 54, byB - 10 + (i - 1) * 34, 15, "#0284C7", "#7DD3FC", "Zn²⁺");
      const u2 = (t * 0.45 + i * 0.33) % 1.0;
      draw3DSphere(b2x - 82 + u2 * 52, byB - 10 + (i - 1) * 34, 15, "#2563EB", "#93C5FD", "Cu²⁺");
    }

  } else if (preset === "molecular_collision") {
    // Left: colliding 3D reactant spheres -> spark -> product AB; Right: Activation Energy Ea curve
    const boxW = vw * 0.44, boxH = vh - 60, bx0 = vx + 22, by0 = vy + 30;
    drawCard(bx0, by0, boxW, boxH, 16, "rgba(8, 14, 30, 0.88)", C.teal, 1.4, false);
    ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
    ctx.fillText("COLLISION THEORY", bx0 + boxW / 2, by0 + 28);

    const cyc = (t * 0.55) % 2.0; // 0..1 approach, 1..1.25 flash, 1.25..2 products separate
    const midX = bx0 + boxW / 2, midY = by0 + boxH * 0.54;
    if (cyc < 1.05) {
      const sep = (1 - easeOutCubic(cyc / 1.0)) * 130 + 22;
      draw3DSphere(midX - sep, midY - 22, 22, "#0284C7", "#7DD3FC", "A");
      draw3DSphere(midX - sep, midY + 22, 22, "#0284C7", "#7DD3FC", "A");
      draw3DSphere(midX + sep, midY - 22, 22, "#E11D48", "#FDA4AF", "B");
      draw3DSphere(midX + sep, midY + 22, 22, "#E11D48", "#FDA4AF", "B");
      drawArrow(midX - sep + 30, midY, midX - 38, midY, C.gold, 2.6, 10, 1);
      drawArrow(midX + sep - 30, midY, midX + 38, midY, C.gold, 2.6, 10, 1);
    } else {
      const sep = easeOutCubic((cyc - 1.05) / 0.95) * 115;
      if (cyc < 1.35) {
        const spR = 72 * (1 - (cyc - 1.05) / 0.30);
        ctx.save(); ctx.fillStyle = "rgba(251, 191, 36, 0.35)"; ctx.beginPath(); ctx.arc(midX, midY, spR, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      }
      draw3DSphere(midX - 22, midY - 24 - sep * 0.55, 22, "#0284C7", "#7DD3FC", "A");
      draw3DSphere(midX + 22, midY - 24 - sep * 0.55, 22, "#E11D48", "#FDA4AF", "B");
      draw3DSphere(midX - 22, midY + 24 + sep * 0.55, 22, "#0284C7", "#7DD3FC", "A");
      draw3DSphere(midX + 22, midY + 24 + sep * 0.55, 22, "#E11D48", "#FDA4AF", "B");
    }
    ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold;
    ctx.fillText(cyc < 1.05 ? "Reactants Collide (E ≥ Ea)" : "Products Formed! (2 AB)", midX, by0 + boxH - 28);

    // Right: Activation energy curve
    const gx0 = vx + vw * 0.50, gy0 = vy + 30, gw = vw * 0.47, gh = vh - 60;
    drawCard(gx0, gy0, gw, gh, 16, "rgba(8, 14, 30, 0.88)", C.gold, 1.4, false);
    ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
    ctx.fillText("ACTIVATION ENERGY BARRIER (Ea)", gx0 + gw / 2, gy0 + 28);
    const px = gx0 + 56, py = gy0 + 64, pw = gw - 96, ph = gh - 124;
    drawArrow(px, py + ph, px + pw, py + ph, "#94A3B8", 2, 9, 1);
    drawArrow(px, py + ph, px, py, "#94A3B8", 2, 9, 1);
    const curveY = (u, peak) => {
      const base = 0.58 + 0.18 * u;
      const bump = peak * Math.exp(-Math.pow((u - 0.46) / 0.17, 2));
      return py + ph * clamp(base - bump, 0.08, 0.92);
    };
    // Uncatalyzed curve
    ctx.save(); ctx.strokeStyle = C.coral; ctx.lineWidth = 4; ctx.beginPath();
    for (let i = 0; i <= 80; i++) {
      const u = i / 80, xx = px + u * pw, yy = curveY(u, 0.48);
      if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
    }
    ctx.stroke();
    // Catalyzed curve
    ctx.strokeStyle = C.emerald; ctx.lineWidth = 3.2; ctx.setLineDash([8, 6]); ctx.beginPath();
    for (let i = 0; i <= 80; i++) {
      const u = i / 80, xx = px + u * pw, yy = curveY(u, 0.28);
      if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
    }
    ctx.stroke(); ctx.setLineDash([]);
    // Animated particle crossing barrier
    const bu = (t * 0.28) % 1.0;
    draw3DSphere(px + bu * pw, curveY(bu, 0.28), 11, "#059669", "#6EE7B7", "");
    ctx.font = '700 18px "Segoe UI", sans-serif'; ctx.textAlign = "left";
    ctx.fillStyle = C.coral; ctx.fillText("Without Catalyst (High Ea)", px + pw * 0.48, py + 44);
    ctx.fillStyle = C.emerald; ctx.fillText("With Catalyst (Lower Ea → Faster!)", px + pw * 0.40, py + 78);
    ctx.restore();

  } else if (preset === "d_orbital_crystal") {
    if (mode === "d_block") {
      // Transition series strip + colorful ions + catalytic d-orbitals
      const stripY = vy + 36, elems = ["Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn"];
      const eCols = ["#38BDF8", "#60A5FA", "#818CF8", "#34D399", "#E879F9", "#FBBF24", "#FB7185", "#2DD4BF", "#3B82F6", "#94A3B8"];
      const ew = Math.min(130, (vw - 80) / elems.length);
      const sx0 = cx - (elems.length * ew) / 2;
      elems.forEach((el, i) => {
        const hot = Math.floor(t * 2.0) % elems.length === i;
        drawCard(sx0 + i * ew + 4, stripY, ew - 8, 92, 12, hot ? "rgba(52, 211, 153, 0.22)" : "rgba(15, 25, 48, 0.88)", eCols[i], hot ? 2.5 : 1.4, false);
        ctx.font = '700 28px "Bahnschrift", sans-serif'; ctx.fillStyle = C.white; ctx.textAlign = "center";
        ctx.fillText(el, sx0 + i * ew + ew / 2, stripY + 38);
        ctx.font = '600 17px Consolas, monospace'; ctx.fillStyle = eCols[i];
        ctx.fillText(`Z=${21 + i}`, sx0 + i * ew + ew / 2, stripY + 72);
      });
      // Left: 3D spinning cloverleaf d-orbital; Right: 4 glowing properties
      const ox = vx + vw * 0.28, oy = vy + vh * 0.64;
      ctx.save(); ctx.translate(ox, oy); ctx.rotate(t * 0.55);
      for (let k = 0; k < 4; k++) {
        ctx.save(); ctx.rotate((k * Math.PI) / 2);
        const lg = ctx.createRadialGradient(54, 0, 6, 54, 0, 56);
        lg.addColorStop(0, "#FFFFFF"); lg.addColorStop(0.4, k % 2 === 0 ? C.emerald : C.gold); lg.addColorStop(1, "rgba(15,23,42,0.2)");
        ctx.fillStyle = lg;
        ctx.beginPath(); ctx.ellipse(58, 0, 56, 28, 0, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }
      draw3DSphere(0, 0, 18, "#0F766E", C.teal, "M");
      ctx.restore();
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
      ctx.fillText("Partially Filled (n−1)d Orbitals", ox, vy + vh - 28);

      const props = [
        { t: "Variable Oxidation States", s: "Fe²⁺/Fe³⁺, Mn²⁺ to Mn⁷⁺", c: C.emerald },
        { t: "Coloured Ions & Compounds", s: "d–d electron transitions", c: C.gold },
        { t: "Paramagnetism & Alloys", s: "Unpaired d-electrons • Steel", c: C.teal },
        { t: "Industrial Catalysis", s: "Fe (Haber), V₂O₅, Pt/Pd", c: C.coral },
      ];
      const px = vx + vw * 0.52, pw = vw * 0.44;
      props.forEach((p, i) => {
        const py = vy + 160 + i * 86;
        drawCard(px, py, pw, 72, 14, "rgba(15, 25, 48, 0.90)", p.c, 1.5, false);
        ctx.font = '700 22px "Segoe UI", sans-serif'; ctx.fillStyle = p.c; ctx.textAlign = "left";
        ctx.fillText(p.t, px + 22, py + 26);
        ctx.font = '500 19px Consolas, monospace'; ctx.fillStyle = "#E2E8F0";
        ctx.fillText(p.s, px + 22, py + 54);
      });
    } else {
      // 3D Octahedral Coordination Complex [ML6] + CFT splitting
      const ox = vx + vw * 0.30, oy = vy + vh * 0.50;
      const rot = t * 0.65;
      const ligs = [
        { x: 1.5, y: 0, z: 0 }, { x: -1.5, y: 0, z: 0 },
        { x: 0, y: 1.5, z: 0 }, { x: 0, y: -1.5, z: 0 },
        { x: 0, y: 0, z: 1.5 }, { x: 0, y: 0, z: -1.5 },
      ].map((p, idx) => ({ ...project3DPoint(p.x, p.y, p.z, ox, oy, 108, rot, 0.32), idx }));
      const center = { x: ox, y: oy, z: 0, isCenter: true };
      const allPts = [...ligs, center].sort((a, b) => a.z - b.z);
      ligs.forEach(p => draw3DBondLine(ox, oy, p.x, p.y, 3.2, C.emerald));
      allPts.forEach(p => {
        if (p.isCenter) draw3DSphere(ox, oy, 30, "#059669", "#6EE7B7", "Mⁿ⁺");
        else draw3DSphere(p.x, p.y, 19 * p.s, "#D97706", "#FDE68A", "L");
      });
      ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
      ctx.fillText("3D Octahedral Complex [ML₆]", ox, vy + vh - 28);

      // Right: Crystal Field Splitting + Real Life Biomolecules
      const fx = vx + vw * 0.56, fy = vy + 36, fw = vw * 0.40, fh = vh - 72;
      drawCard(fx, fy, fw, fh, 16, "rgba(15, 25, 48, 0.90)", C.emerald, 1.5, false);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
      ctx.fillText("CRYSTAL FIELD SPLITTING (Δ₀)", fx + fw / 2, fy + 32);
      // eg (2 boxes) & t2g (3 boxes)
      const egY = fy + 106, t2gY = fy + 216;
      [-45, 45].forEach(dx => drawCard(fx + fw / 2 + dx - 32, egY, 64, 22, 6, C.coralBg, C.coral, 2, false));
      [-76, 0, 76].forEach(dx => drawCard(fx + fw / 2 + dx - 30, t2gY, 60, 22, 6, C.tealGlow, C.teal, 2, false));
      drawArrow(fx + fw / 2, t2gY - 8, fx + fw / 2, egY + 30, C.gold, 3, 10, 1);
      ctx.font = '700 20px "Cambria Math", serif'; ctx.fillStyle = C.gold; ctx.textAlign = "left";
      ctx.fillText("Δ₀ (Colour!)", fx + fw / 2 + 14, (egY + t2gY) / 2 + 10);
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.coral; ctx.textAlign = "right";
      ctx.fillText("eg", fx + fw / 2 - 96, egY + 12);
      ctx.fillStyle = C.teal; ctx.fillText("t₂g", fx + fw / 2 - 118, t2gY + 12);
      drawCard(fx + 22, fy + fh - 114, fw - 44, 90, 12, "rgba(8, 14, 30, 0.85)", C.gold, 1.2, false);
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("Life-Saving Complexes", fx + fw / 2, fy + fh - 84);
      const bioSz = fitFontSize("Haemoglobin (Fe²⁺) • Chlorophyll (Mg²⁺) • Cisplatin (Pt)", fw - 64, "600", 19, 15, '"Segoe UI", sans-serif');
      ctx.font = `600 ${bioSz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
      ctx.fillText("Haemoglobin (Fe²⁺) • Chlorophyll (Mg²⁺) • Cisplatin (Pt)", fx + fw / 2, fy + fh - 48);
    }

  } else if (preset === "haloalkane_substitution") {
    if (mode === "haloalkane") {
      // Animated SN2 Backside Attack with 3D umbrella flip
      const u = (lt * 0.28) % 1.0;
      const nucX = vx + vw * (0.14 + u * 0.28);
      const halX = vx + vw * (0.52 + Math.max(0, u - 0.45) * 0.56);
      const cX = cx, cY = cy;
      const flip = clamp((u - 0.35) / 0.35);
      const hDx = (1 - flip * 2) * 52;
      const hs = [{ dx: hDx, dy: -82 }, { dx: hDx * 0.7, dy: 72 }, { dx: -hDx * 0.4, dy: 24 }];
      if (u < 0.65) draw3DBondLine(cX, cY, halX, cY, 3.5, C.emerald, u > 0.45);
      if (u > 0.25) draw3DBondLine(nucX, cY, cX, cY, 3.5, C.gold, u < 0.55);
      hs.forEach(h => {
        draw3DBondLine(cX, cY, cX + h.dx, cY + h.dy, 3, "#94A3B8");
        draw3DSphere(cX + h.dx, cY + h.dy, 18, "#64748B", "#F8FAFC", "H");
      });
      draw3DSphere(cX, cY, 30, "#1E293B", "#94A3B8", "Cδ⁺");
      draw3DSphere(nucX, cY, 24, "#D97706", "#FDE68A", "HO⁻");
      draw3DSphere(halX, cY, 26, "#059669", "#6EE7B7", u > 0.55 ? "X⁻" : "Xδ⁻");
      ctx.font = '700 22px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText(u < 0.45 ? "1. Nucleophile HO⁻ attacks polar Cδ⁺–Xδ⁻ from backside" : "2. Umbrella Inversion (SN2) → Alcohol formed + X⁻ leaves!", cx, vy + vh - 34);
    } else {
      // Alcohol H-bonding + Phenoxide resonance
      const c1x = vx + vw * 0.26, c2x = vx + vw * 0.52, mY = cy;
      draw3DBondLine(c1x - 70, mY, c1x, mY, 3, "#94A3B8");
      draw3DBondLine(c1x, mY, c1x + 56, mY - 34, 3, "#94A3B8");
      draw3DBondLine(c1x + 56, mY - 34, c2x - 58, mY - 34, 3, C.teal, true);
      draw3DBondLine(c2x - 58, mY - 34, c2x, mY, 3, "#94A3B8");
      draw3DBondLine(c2x, mY, c2x + 70, mY, 3, "#94A3B8");
      draw3DSphere(c1x - 70, mY, 24, "#334155", "#94A3B8", "R");
      draw3DSphere(c1x, mY, 26, "#DC2626", "#FCA5A5", "Oδ⁻");
      draw3DSphere(c1x + 56, mY - 34, 17, "#64748B", "#F8FAFC", "Hδ⁺");
      draw3DSphere(c2x - 58, mY - 34, 26, "#DC2626", "#FCA5A5", "Oδ⁻");
      draw3DSphere(c2x, mY, 17, "#64748B", "#F8FAFC", "H");
      draw3DSphere(c2x + 70, mY, 24, "#334155", "#94A3B8", "R");
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
      ctx.fillText("O−H ··· O Hydrogen Bonding", (c1x + c2x) / 2, mY - 82);

      // Right card: Phenol acidity
      const px = vx + vw * 0.66, pw = vw * 0.30;
      drawCard(px, vy + 46, pw, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.6, false);
      ctx.font = '700 22px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("Why is Phenol Acidic?", px + pw / 2, vy + 86);
      drawGlyphIcon("ring", px + pw / 2, cy - 10, 48, C.gold);
      ctx.font = '600 19px "Segoe UI", sans-serif'; ctx.fillStyle = C.white;
      ctx.fillText("Phenoxide ion (C₆H₅O⁻)", px + pw / 2, cy + 72);
      ctx.fillStyle = C.emerald;
      ctx.fillText("stabilized by Resonance!", px + pw / 2, cy + 104);
    }

  } else if (preset === "carbonyl_reaction") {
    if (mode === "amines") {
      // Pyramidal R-NH2 with glowing lone pair + Diazonium rainbow
      const ax = vx + vw * 0.30, ay = cy;
      draw3DBondLine(ax - 88, ay + 34, ax, ay, 3.5, "#94A3B8");
      draw3DBondLine(ax, ay, ax - 42, ay + 74, 3.5, "#94A3B8");
      draw3DBondLine(ax, ay, ax + 68, ay + 48, 3.5, "#94A3B8");
      // Glowing lone pair lobe
      ctx.save();
      const lg = ctx.createRadialGradient(ax, ay - 62, 6, ax, ay - 62, 54);
      lg.addColorStop(0, "rgba(251, 191, 36, 0.90)"); lg.addColorStop(1, "rgba(251, 191, 36, 0.0)");
      ctx.fillStyle = lg; ctx.beginPath(); ctx.ellipse(ax, ay - 62, 30, 48, 0, 0, Math.PI * 2); ctx.fill();
      ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = "#FEF08A"; ctx.textAlign = "center";
      ctx.fillText(":", ax, ay - 64);
      ctx.restore();
      draw3DSphere(ax, ay, 30, "#2563EB", "#93C5FD", "N");
      draw3DSphere(ax - 88, ay + 34, 22, "#334155", "#94A3B8", "R");
      draw3DSphere(ax - 42, ay + 74, 17, "#64748B", "#F8FAFC", "H");
      draw3DSphere(ax + 68, ay + 48, 17, "#64748B", "#F8FAFC", "H");
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("Nitrogen Lone Pair = Lewis Base", ax, vy + vh - 32);

      const rx = vx + vw * 0.56, rw = vw * 0.40;
      drawCard(rx, vy + 40, rw, vh - 80, 16, "rgba(15, 25, 48, 0.90)", C.coral, 1.6, false);
      ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = C.coral; ctx.textAlign = "center";
      ctx.fillText("DIAZONIUM SALT HIGHWAY", rx + rw / 2, vy + 78);
      ctx.font = '700 23px "Cambria Math", serif'; ctx.fillStyle = C.white;
      ctx.fillText("Ar−NH₂  →  Ar−N₂⁺Cl⁻ (0–5°C)", rx + rw / 2, vy + 132);
      const dyes = ["#EF4444", "#F59E0B", "#10B981", "#3B82F6", "#A855F7"];
      dyes.forEach((dc, di) => {
        draw3DSphere(rx + rw * 0.20 + di * (rw * 0.15), vy + 228, 22, dc, "#FFFFFF", "");
      });
      ctx.font = '600 20px "Segoe UI", sans-serif'; ctx.fillStyle = "#FDE68A";
      ctx.fillText("Azo Dyes • Antihistamines • Adrenaline", rx + rw / 2, vy + vh - 68);
    } else {
      // C=O Carbonyl Nucleophilic Addition + Oxidation Ladder
      const kx = vx + vw * 0.28, ky = cy;
      const u = (lt * 0.30) % 1.0;
      draw3DBondLine(kx - 75, ky + 48, kx, ky, 3.5, "#94A3B8");
      draw3DBondLine(kx + 75, ky + 48, kx, ky, 3.5, "#94A3B8");
      draw3DBondLine(kx - 5, ky, kx - 5, ky - 88, 3.5, C.gold);
      draw3DBondLine(kx + 5, ky, kx + 5, ky - 88, 3.5, u > 0.5 ? "rgba(251,191,36,0.25)" : C.gold);
      const nuY = ky + 110 - easeOutCubic(u) * 62;
      draw3DBondLine(kx, ky, kx, nuY, 3, C.teal, u < 0.5);
      draw3DSphere(kx, ky, 28, "#1E293B", "#94A3B8", "Cδ⁺");
      draw3DSphere(kx, ky - 92, 26, "#DC2626", "#FCA5A5", "Oδ⁻");
      draw3DSphere(kx - 75, ky + 48, 21, "#334155", "#94A3B8", "R");
      draw3DSphere(kx + 75, ky + 48, 21, "#334155", "#94A3B8", "H/R'");
      draw3DSphere(kx, nuY, 20, "#0F766E", C.teal, "Nu⁻");
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("Nucleophilic Addition at Polar C=O", kx, vy + vh - 26);

      // Right: Oxidation-Reduction Ladder
      const lx = vx + vw * 0.54, lw = vw * 0.42;
      drawCard(lx, vy + 36, lw, vh - 72, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.5, false);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("ORGANIC OXIDATION LADDER", lx + lw / 2, vy + 72);
      const rungs = ["Alcohols  (−OH)", "Aldehydes / Ketones  (C=O)", "Carboxylic Acids  (−COOH)"];
      rungs.forEach((rg, ri) => {
        const ry = vy + 112 + ri * 94;
        drawCard(lx + 28, ry, lw - 56, 56, 12, "rgba(8, 14, 30, 0.88)", ri === 1 ? C.gold : C.teal, 1.5, false);
        ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.white; ctx.textAlign = "center";
        ctx.fillText(rg, lx + lw / 2, ry + 28);
        if (ri < 2) drawArrow(lx + lw / 2, ry + 58, lx + lw / 2, ry + 90, C.emerald, 2.8, 9, 1);
      });
    }

  } else if (preset === "biomolecules_life") {
    // Rotating 3D DNA Double Helix left + Enzyme Lock-and-Key & 5 Life Pillars right
    const hx = vx + vw * 0.28, hTop = vy + 48, hBot = vy + vh - 66;
    const nRungs = 11;
    const pts = [];
    for (let i = 0; i < nRungs; i++) {
      const u = i / (nRungs - 1);
      const py = hTop + u * (hBot - hTop);
      const ang = t * 1.4 + u * Math.PI * 2.4;
      const x1 = hx + Math.sin(ang) * 98, z1 = Math.cos(ang);
      const x2 = hx + Math.sin(ang + Math.PI) * 98, z2 = Math.cos(ang + Math.PI);
      pts.push({ py, x1, z1, x2, z2, i });
    }
    pts.forEach(p => {
      const col = p.i % 2 === 0 ? C.teal : C.gold;
      draw3DBondLine(p.x1, p.py, p.x2, p.py, 3.0, col);
      if (p.z1 < p.z2) {
        draw3DSphere(p.x1, p.py, 11 * (1 + 0.18 * p.z1), "#0F766E", C.teal, "");
        draw3DSphere(p.x2, p.py, 11 * (1 + 0.18 * p.z2), "#D97706", C.gold, "");
      } else {
        draw3DSphere(p.x2, p.py, 11 * (1 + 0.18 * p.z2), "#D97706", C.gold, "");
        draw3DSphere(p.x1, p.py, 11 * (1 + 0.18 * p.z1), "#0F766E", C.teal, "");
      }
    });
    ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
    ctx.fillText("3D DNA Double Helix (H-Bonds)", hx, vy + vh - 26);

    const rx = vx + vw * 0.52, rw = vw * 0.44;
    const bioList = [
      { t: "Carbohydrates", s: "Glucose rings → Glycosidic bonds (Energy)", c: C.gold },
      { t: "Proteins & Enzymes", s: "Amino acids → Peptide chains (Catalysts)", c: C.teal },
      { t: "Nucleic Acids", s: "DNA & RNA → Genetic blueprint", c: C.emerald },
      { t: "Vitamins & Hormones", s: "Biochemical regulators & messengers", c: C.coral },
    ];
    bioList.forEach((b, bi) => {
      const byCard = vy + 36 + bi * Math.floor((vh - 72) / 4);
      drawCard(rx, byCard, rw, Math.floor((vh - 96) / 4), 14, "rgba(15, 25, 48, 0.90)", b.c, 1.5, false);
      ctx.font = '700 22px "Segoe UI", sans-serif'; ctx.fillStyle = b.c; ctx.textAlign = "left";
      ctx.fillText(b.t, rx + 22, byCard + 26);
      const bSubSz = fitFontSize(b.s, rw - 44, "500", 19, 15, '"Segoe UI", sans-serif');
      ctx.font = `500 ${bSubSz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
      ctx.fillText(b.s, rx + 22, byCard + 58);
    });

  } else if (preset === "relations_waves") {
    // Maths: Domain->Codomain mapping + Inverse Trig Unit Circle / Wave
    const mx = vx + vw * 0.25, my = cy;
    drawCard(vx + 28, vy + 34, vw * 0.42, vh - 68, 16, "rgba(8, 14, 30, 0.88)", C.teal, 1.4, false);
    ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
    ctx.fillText("BIJECTION & INVERSE MAP  f ↔ f⁻¹", mx, vy + 66);
    const lX = mx - 130, rX = mx + 130;
    for (let i = 0; i < 4; i++) {
      const yy = my - 105 + i * 70;
      const p = easeOutCubic(clamp((lt * 0.6 - i * 0.15)));
      drawArrow(lX + 26, yy, rX - 26, yy, i % 2 === 0 ? C.teal : C.gold, 3, 10, p);
      draw3DSphere(lX, yy, 20, "#0F766E", C.teal, `x${i + 1}`);
      draw3DSphere(rX, yy, 20, "#D97706", C.gold, `y${i + 1}`);
    }
    const wx = vx + vw * 0.72, wy = cy, ww = vw * 0.44;
    drawCard(vx + vw * 0.50, vy + 34, ww, vh - 68, 16, "rgba(8, 14, 30, 0.88)", C.gold, 1.4, false);
    ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
    ctx.fillText("INVERSE TRIG PRINCIPAL BRANCH", wx, vy + 66);
    ctx.strokeStyle = C.teal; ctx.lineWidth = 4; ctx.beginPath();
    for (let i = 0; i <= 80; i++) {
      const u = i / 80, px = (vx + vw * 0.54) + u * (ww - 80), py = wy - Math.sin(u * Math.PI * 2 - Math.PI) * 95;
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.stroke();
    const ang = t * 1.4;
    draw3DSphere((vx + vw * 0.54) + ((Math.sin(ang) + 1) * 0.5) * (ww - 80), wy - Math.sin((Math.sin(ang) * Math.PI)) * 95, 11, "#D97706", C.gold, "");

  } else if (preset === "matrix_transform") {
    // Maths: Animated 2D Linear Transformation Grid + Matrix Determinant Area
    const gx = vx + vw * 0.28, gy = cy;
    const shear = 0.35 * Math.sin(t * 0.9), scl = 1.0 + 0.14 * Math.cos(t * 0.9);
    const mapP = (x, y) => ({ x: gx + (x * scl + y * shear) * 85, y: gy - (y * scl + x * 0.12 * Math.sin(t * 0.9)) * 85 });
    ctx.save();
    for (let k = -2; k <= 2; k++) {
      const a = mapP(-2, k), b = mapP(2, k), c = mapP(k, -2), dPt = mapP(k, 2);
      draw3DBondLine(a.x, a.y, b.x, b.y, 1.8, "rgba(45,212,191,0.35)");
      draw3DBondLine(c.x, c.y, dPt.x, dPt.y, 1.8, "rgba(45,212,191,0.35)");
    }
    const o = mapP(0, 0), e1 = mapP(1.4, 0), e2 = mapP(0, 1.4), e12 = mapP(1.4, 1.4);
    ctx.fillStyle = "rgba(251, 191, 36, 0.18)";
    ctx.beginPath(); ctx.moveTo(o.x, o.y); ctx.lineTo(e1.x, e1.y); ctx.lineTo(e12.x, e12.y); ctx.lineTo(e2.x, e2.y); ctx.closePath(); ctx.fill();
    drawArrow(o.x, o.y, e1.x, e1.y, C.teal, 4, 12, 1);
    drawArrow(o.x, o.y, e2.x, e2.y, C.gold, 4, 12, 1);
    ctx.restore();
    ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
    ctx.fillText("Matrix A Transforms Space • |A| = Area Scale", gx, vy + vh - 28);
    const rx = vx + vw * 0.56, rw = vw * 0.40;
    drawCard(rx, vy + 46, rw, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.5, false);
    ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
    ctx.fillText("SYSTEM SOLVER ENGINE", rx + rw / 2, vy + 88);
    ctx.font = '700 29px "Cambria Math", serif'; ctx.fillStyle = C.white;
    ctx.fillText("A · X = B   ⇒   X = A⁻¹B", rx + rw / 2, cy - 22);
    ctx.font = '600 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.emerald;
    ctx.fillText("A⁻¹ = adj(A) / |A|   (|A| ≠ 0)", rx + rw / 2, cy + 36);
    ctx.fillStyle = "#CBD5E1";
    const matSubSz = fitFontSize("Drives 3D Graphics, Robotics & Economics", rw - 44, "600", 20, 16, '"Segoe UI", sans-serif');
    ctx.font = `600 ${matSubSz}px "Segoe UI", sans-serif`;
    ctx.fillText("Drives 3D Graphics, Robotics & Economics", rx + rw / 2, cy + 92);

  } else if (preset === "calculus_motion") {
    // Maths: Live Tangent Slope + Shaded Integral Area + Differential Field
    const px = vx + 68, py = vy + 64, pw = vw * 0.56, ph = vh - 140;
    drawCard(px - 24, py - 24, pw + 48, ph + 70, 16, "rgba(8, 14, 30, 0.88)", C.teal, 1.4, false);
    const f = u => 0.62 - 0.34 * Math.sin(u * Math.PI * 1.35) - 0.16 * u;
    const x0 = px + pw * 0.12, x1 = px + pw * 0.86;
    // Shaded integral area
    ctx.save();
    ctx.fillStyle = "rgba(45, 212, 191, 0.18)";
    ctx.beginPath(); ctx.moveTo(x0, py + ph);
    for (let i = 0; i <= 50; i++) {
      const u = 0.12 + (i / 50) * 0.74;
      ctx.lineTo(px + u * pw, py + f(u) * ph);
    }
    ctx.lineTo(x1, py + ph); ctx.closePath(); ctx.fill();
    // Curve
    ctx.strokeStyle = C.teal; ctx.lineWidth = 4.5; ctx.beginPath();
    for (let i = 0; i <= 80; i++) {
      const u = i / 80; const xx = px + u * pw, yy = py + f(u) * ph;
      if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
    }
    ctx.stroke();
    // Moving tangent line
    const tu = 0.2 + 0.6 * (0.5 + 0.5 * Math.sin(t * 0.9));
    const tx = px + tu * pw, ty = py + f(tu) * ph;
    const df = (f(tu + 0.01) - f(tu - 0.01)) / 0.02;
    draw3DBondLine(tx - 90, ty - df * (ph / pw) * 90, tx + 90, ty + df * (ph / pw) * 90, 3.5, C.gold);
    draw3DSphere(tx, ty, 12, "#D97706", C.gold, "");
    ctx.restore();
    ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
    ctx.fillText("Tangent Slope = dy/dx   •   Shaded Area = ∫ f(x) dx", px + pw / 2, py + ph + 28);
    const rx = vx + vw * 0.66, rw = vw * 0.31;
    [["DERIVATIVES (Ch 5–6)", "Instant rate & Maxima/Minima", C.gold], ["INTEGRALS (Ch 7–8)", "Accumulation & Area under curve", C.teal], ["DIFF. EQNS (Ch 9)", "Growth, decay & motion laws", C.emerald]].forEach((c, idx) => {
      const cyCard = vy + 46 + idx * 124;
      drawCard(rx, cyCard, rw, 104, 14, "rgba(15, 25, 48, 0.92)", c[2], 1.5, false);
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = c[2]; ctx.textAlign = "left";
      ctx.fillText(c[0], rx + 18, cyCard + 34);
      const cSubSz = fitFontSize(c[1], rw - 36, "500", 19, 15, '"Segoe UI", sans-serif');
      ctx.font = `500 ${cSubSz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
      ctx.fillText(c[1], rx + 18, cyCard + 70);
    });

  } else if (preset === "vectors_3d" || preset === "lpp_opt" || preset === "prob_bayes") {
    if (preset === "vectors_3d") {
      const ox = vx + vw * 0.34, oy = cy + 40;
      const rot = t * 0.55;
      const pts = [
        project3DPoint(1.5, 0, 0, ox, oy, 110, rot, 0.35),
        project3DPoint(0, -1.4, 0, ox, oy, 110, rot, 0.35),
        project3DPoint(0, 0, 1.5, ox, oy, 110, rot, 0.35),
        project3DPoint(1.2, -1.1, 1.1, ox, oy, 110, rot, 0.35),
      ];
      drawArrow(ox, oy, pts[0].x, pts[0].y, C.coral, 3.5, 11, 1);
      drawArrow(ox, oy, pts[1].x, pts[1].y, C.emerald, 3.5, 11, 1);
      drawArrow(ox, oy, pts[2].x, pts[2].y, C.teal, 3.5, 11, 1);
      drawArrow(ox, oy, pts[3].x, pts[3].y, C.gold, 4.5, 13, 1);
      draw3DSphere(pts[3].x, pts[3].y, 13, "#D97706", C.gold, "r⃗");
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("3D Space Vector r⃗ = xî + yĵ + zk̂", ox, vy + vh - 28);
      drawCard(vx + vw * 0.60, vy + 46, vw * 0.36, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.teal, 1.5, false);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
      ctx.fillText("VECTORS & 3D GEOMETRY", vx + vw * 0.78, vy + 86);
      ctx.font = '600 21px "Cambria Math", serif'; ctx.fillStyle = C.white;
      ctx.fillText("a⃗ · b⃗ = |a||b|cosθ   (Projection)", vx + vw * 0.78, cy - 30);
      ctx.fillText("a⃗ × b⃗ = Area Vector (⊥)", vx + vw * 0.78, cy + 25);
      ctx.fillStyle = C.gold;
      const vSubSz = fitFontSize("Shortest Distance Between Skew Lines", vw * 0.36 - 36, "600", 20, 16, '"Cambria Math", serif');
      ctx.font = `600 ${vSubSz}px "Cambria Math", serif`;
      ctx.fillText("Shortest Distance Between Skew Lines", vx + vw * 0.78, cy + 82);
    } else if (preset === "lpp_opt") {
      const px = vx + 80, py = vy + 52, pw = vw * 0.44, ph = vh - 110;
      const poly = [[0.15, 0.85], [0.15, 0.30], [0.48, 0.22], [0.76, 0.56], [0.68, 0.85]].map(p => [px + p[0] * pw, py + p[1] * ph]);
      ctx.save();
      ctx.fillStyle = "rgba(52, 211, 153, 0.22)"; ctx.strokeStyle = C.emerald; ctx.lineWidth = 3;
      ctx.beginPath(); poly.forEach((p, i) => i === 0 ? ctx.moveTo(p[0], p[1]) : ctx.lineTo(p[0], p[1])); ctx.closePath(); ctx.fill(); ctx.stroke();
      const optIdx = 2;
      poly.forEach((p, i) => draw3DSphere(p[0], p[1], i === optIdx ? 15 : 10, i === optIdx ? "#D97706" : "#059669", i === optIdx ? C.gold : C.emerald, i === optIdx ? "★" : ""));
      ctx.restore();
      ctx.font = '700 20px "Segoe UI", sans-serif'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
      ctx.fillText("Feasible Polygon → Optimum at Corner Point ★", px + pw / 2, vy + vh - 26);
      drawCard(vx + vw * 0.56, vy + 64, vw * 0.40, vh - 128, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.5, false);
      ctx.font = '700 22px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("LINEAR PROGRAMMING", vx + vw * 0.76, vy + 108);
      ctx.font = '600 22px "Segoe UI", sans-serif'; ctx.fillStyle = C.white;
      ctx.fillText("Maximize Z = ax + by", vx + vw * 0.76, cy - 12);
      ctx.fillStyle = C.emerald;
      ctx.fillText("Subject to Linear Constraints", vx + vw * 0.76, cy + 38);
    } else {
      // Bayes Probability Tree
      const rootX = vx + vw * 0.16, rootY = cy;
      const b1 = { x: vx + vw * 0.44, y: cy - 110 }, b2 = { x: vx + vw * 0.44, y: cy + 110 };
      const e1 = { x: vx + vw * 0.74, y: cy - 150 }, e2 = { x: vx + vw * 0.74, y: cy - 60 };
      const e3 = { x: vx + vw * 0.74, y: cy + 60 }, e4 = { x: vx + vw * 0.74, y: cy + 150 };
      drawArrow(rootX, rootY, b1.x, b1.y, C.teal, 3.5, 11, 1);
      drawArrow(rootX, rootY, b2.x, b2.y, C.gold, 3.5, 11, 1);
      [[b1, e1, C.emerald], [b1, e2, C.coral], [b2, e3, C.emerald], [b2, e4, C.coral]].forEach(([a, b, col]) => drawArrow(a.x, a.y, b.x, b.y, col, 2.8, 10, 1));
      draw3DSphere(rootX, rootY, 22, "#0F766E", C.teal, "Ω");
      draw3DSphere(b1.x, b1.y, 20, "#0284C7", "#7DD3FC", "E₁");
      draw3DSphere(b2.x, b2.y, 20, "#D97706", C.gold, "E₂");
      [e1, e2, e3, e4].forEach((p, idx) => draw3DSphere(p.x, p.y, 17, idx % 2 === 0 ? "#059669" : "#E11D48", idx % 2 === 0 ? C.emerald : C.coral, idx % 2 === 0 ? "A" : "A'"));
      ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("Bayes' Theorem updates probability with new evidence!", cx, vy + vh - 26);
    }

  } else if (preset === "electro_fields" || preset === "circuits_mag" || preset === "emi_waves" || preset === "optics_rays" || preset === "quantum_nuclei" || preset === "semiconductors") {
    if (preset === "electro_fields") {
      const q1x = vx + vw * 0.30, q2x = vx + vw * 0.70, qy = cy;
      for (let k = -2; k <= 2; k++) {
        ctx.save(); ctx.strokeStyle = C.teal; ctx.lineWidth = 2.4; ctx.globalAlpha = 0.72;
        ctx.beginPath(); ctx.moveTo(q1x, qy); ctx.quadraticCurveTo(cx, qy + k * 78, q2x, qy); ctx.stroke();
        const u = (t * 0.45 + (k + 2) * 0.18) % 1.0;
        const px = (1 - u) * (1 - u) * q1x + 2 * (1 - u) * u * cx + u * u * q2x;
        const py = (1 - u) * (1 - u) * qy + 2 * (1 - u) * u * (qy + k * 78) + u * u * qy;
        draw3DSphere(px, py, 6, "#0F766E", C.teal, "");
        ctx.restore();
      }
      draw3DSphere(q1x, qy, 32, "#E11D48", "#FDA4AF", "+q");
      draw3DSphere(q2x, qy, 32, "#0284C7", "#7DD3FC", "−q");
      ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
      ctx.fillText("Electric Field Lines (+q → −q) • Potential V • Capacitor Energy", cx, vy + vh - 28);
    } else if (preset === "circuits_mag") {
      // Helical charge trajectory in B-field + Current loop
      const hx0 = vx + vw * 0.12, hy0 = cy;
      ctx.save(); ctx.strokeStyle = C.teal; ctx.lineWidth = 3.5; ctx.beginPath();
      for (let i = 0; i <= 120; i++) {
        const u = i / 120, xx = hx0 + u * vw * 0.46, yy = hy0 + Math.sin(u * Math.PI * 6 - t * 3) * 74;
        if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.stroke();
      const cu = (t * 0.35) % 1.0;
      draw3DSphere(hx0 + cu * vw * 0.46, hy0 + Math.sin(cu * Math.PI * 6 - t * 3) * 74, 15, "#D97706", C.gold, "q⁺");
      ctx.restore();
      drawCard(vx + vw * 0.62, vy + 46, vw * 0.34, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.5, false);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("MOVING CHARGES → MAGNETISM", vx + vw * 0.79, vy + 86);
      ctx.font = '600 20px "Cambria Math", serif'; ctx.fillStyle = C.white;
      ctx.fillText("I = n e A v_d  (Current)", vx + vw * 0.79, cy - 28);
      ctx.fillText("F⃗ = q (v⃗ × B⃗)  (Lorentz Force)", vx + vw * 0.79, cy + 24);
      ctx.fillStyle = C.emerald;
      const cmSz = fitFontSize("Motors • Solenoids • MRI Magnets", vw * 0.34 - 36, "600", 20, 16, '"Segoe UI", sans-serif');
      ctx.font = `600 ${cmSz}px "Segoe UI", sans-serif`;
      ctx.fillText("Motors • Solenoids • MRI Magnets", vx + vw * 0.79, cy + 80);
    } else if (preset === "emi_waves") {
      // Perpendicular E and B oscillating EM wave
      const x0 = vx + 70, len = vw - 140;
      drawArrow(x0, cy, x0 + len, cy, "#94A3B8", 2.4, 10, 1);
      ctx.save();
      ctx.strokeStyle = C.teal; ctx.lineWidth = 3.5; ctx.beginPath();
      for (let i = 0; i <= 120; i++) {
        const u = i / 120, xx = x0 + u * len, yy = cy - Math.sin(u * Math.PI * 4 - t * 3.2) * 105;
        if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.stroke();
      ctx.strokeStyle = C.gold; ctx.lineWidth = 3.5; ctx.beginPath();
      for (let i = 0; i <= 120; i++) {
        const u = i / 120, xx = x0 + u * len + Math.sin(u * Math.PI * 4 - t * 3.2) * 32, yy = cy + Math.sin(u * Math.PI * 4 - t * 3.2) * 44;
        if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.stroke();
      ctx.restore();
      ctx.font = '700 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
      ctx.fillText("Changing Φ_B → Induced EMF (Faraday) → Transverse E ⊥ B Waves (c = 3×10⁸ m/s)", cx, vy + vh - 28);
    } else if (preset === "optics_rays") {
      // Converging Lens + Interference Fringes
      const lx = vx + vw * 0.34, ly = cy;
      ctx.save(); ctx.strokeStyle = C.teal; ctx.lineWidth = 4; ctx.fillStyle = "rgba(56, 189, 248, 0.16)";
      ctx.beginPath(); ctx.ellipse(lx, ly, 24, 128, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      const fx = lx + 210;
      [-82, -41, 0, 41, 82].forEach(dy => {
        draw3DBondLine(lx - 240, ly + dy, lx, ly + dy, 2.6, C.gold);
        draw3DBondLine(lx, ly + dy, fx, ly, 2.6, C.gold);
      });
      draw3DSphere(fx, ly, 12, "#D97706", C.gold, "F");
      ctx.restore();
      // Right: Interference bright/dark fringe bars
      const rx = vx + vw * 0.62, rw = vw * 0.32;
      drawCard(rx, vy + 46, rw, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.gold, 1.5, false);
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("WAVE OPTICS FRINGES", rx + rw / 2, vy + 82);
      for (let b = 0; b < 7; b++) {
        const byF = vy + 112 + b * 36;
        ctx.fillStyle = `rgba(45, 212, 191, ${b % 2 === 0 ? 0.85 : 0.12})`;
        roundRectPath(rx + 42, byF, rw - 84, 24, 6); ctx.fill();
      }
      const optSubSz = fitFontSize("Ray Lenses + Wave Interference (β = λD/d)", rw - 32, "600", 19, 15, '"Segoe UI", sans-serif');
      ctx.font = `600 ${optSubSz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.white;
      ctx.fillText("Ray Lenses + Wave Interference (β = λD/d)", rx + rw / 2, vy + vh - 60);
    } else if (preset === "quantum_nuclei") {
      // Bohr Atom Photon Emission + E = mc^2
      const ax = vx + vw * 0.32, ay = cy;
      [62, 108, 154].forEach((rr, idx) => {
        ctx.strokeStyle = idx === 1 ? C.teal : "rgba(148,163,184,0.38)"; ctx.lineWidth = 2.2;
        ctx.beginPath(); ctx.arc(ax, ay, rr, 0, Math.PI * 2); ctx.stroke();
        const ea = t * (2.2 - idx * 0.5) + idx;
        draw3DSphere(ax + Math.cos(ea) * rr, ay + Math.sin(ea) * rr, 9, "#0284C7", "#7DD3FC", "");
      });
      draw3DSphere(ax, ay, 24, "#E11D48", "#FDA4AF", "Z⁺");
      const pu = (t * 0.8) % 1.0;
      drawArrow(ax + 108, ay - 40, ax + 240 + pu * 60, ay - 80, C.gold, 3.2, 10, 1);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "left";
      ctx.fillText("hν = ΔE", ax + 185, ay - 95);
      drawCard(vx + vw * 0.58, vy + 46, vw * 0.38, vh - 92, 16, "rgba(15, 25, 48, 0.90)", C.emerald, 1.5, false);
      ctx.font = '700 21px Consolas, monospace'; ctx.fillStyle = C.emerald; ctx.textAlign = "center";
      ctx.fillText("MODERN PHYSICS", vx + vw * 0.77, vy + 86);
      ctx.font = '700 22px "Cambria Math", serif'; ctx.fillStyle = C.white;
      ctx.fillText("K_max = hν − φ₀   (Photons)", vx + vw * 0.77, cy - 28);
      ctx.fillText("λ = h / p   (de Broglie Waves)", vx + vw * 0.77, cy + 22);
      ctx.fillStyle = C.gold;
      const qSubSz = fitFontSize("ΔE = Δm · c²   (Nuclear Binding)", vw * 0.38 - 32, "700", 21, 16, '"Cambria Math", serif');
      ctx.font = `700 ${qSubSz}px "Cambria Math", serif`;
      ctx.fillText("ΔE = Δm · c²   (Nuclear Binding)", vx + vw * 0.77, cy + 74);
    } else {
      // Semiconductors: p-n Junction Depletion + Diode Rectifier
      const jx = vx + vw * 0.24, jy = cy, jw = vw * 0.44, jh = 150;
      drawCard(jx - jw / 2, jy - jh / 2, jw * 0.45, jh, 12, "rgba(251, 113, 133, 0.22)", C.coral, 2, false);
      drawCard(jx + jw * 0.05, jy - jh / 2, jw * 0.45, jh, 12, "rgba(45, 212, 191, 0.22)", C.teal, 2, false);
      drawCard(jx - jw * 0.05, jy - jh / 2, jw * 0.10, jh, 4, "rgba(251, 191, 36, 0.26)", C.gold, 1.5, false);
      ctx.font = '700 25px "Bahnschrift", sans-serif';
      ctx.fillStyle = C.coral; ctx.textAlign = "center"; ctx.fillText("p-type (Holes)", jx - jw * 0.28, jy);
      ctx.fillStyle = C.teal; ctx.fillText("n-type (e⁻)", jx + jw * 0.28, jy);
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.gold;
      ctx.fillText("p–n Junction & Depletion Barrier", jx, jy + jh / 2 + 34);
      // Rectified wave right
      const rx = vx + vw * 0.56, rw = vw * 0.40;
      drawCard(rx, vy + 56, rw, vh - 112, 16, "rgba(15, 25, 48, 0.90)", C.teal, 1.5, false);
      ctx.font = '700 20px Consolas, monospace'; ctx.fillStyle = C.teal; ctx.textAlign = "center";
      ctx.fillText("DIODE RECTIFIER (AC → DC)", rx + rw / 2, vy + 92);
      ctx.strokeStyle = C.emerald; ctx.lineWidth = 4; ctx.beginPath();
      for (let i = 0; i <= 100; i++) {
        const u = i / 100, xx = rx + 36 + u * (rw - 72), yy = cy + 40 - Math.abs(Math.sin(u * Math.PI * 3)) * 88;
        if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.stroke();
    }
  }

  // Optional Real-Life Image Carousel (shows 1 image at a time, scrolls one by one, then vanishes)
  const rlImgs = Array.isArray(d.real_life_images) ? d.real_life_images : [];
  if (rlImgs.length) {
    const nImgs = rlImgs.length;
    const endMargin = Math.min(2.2, Math.max(0.85, beatDur * 0.10));
    const defaultDelay = Math.max(1.6, Math.min(beatDur * 0.42, Math.max(1.6, beatDur - endMargin - nImgs * 3.2)));
    const rlStart = d.real_life_delay ?? defaultDelay;
    const maxWindow = Math.max(1.5, beatDur - endMargin - rlStart);
    const perImg = d.real_life_each_s ?? Math.min(3.3, Math.max(1.2, maxWindow / nImgs));
    const rlEnd = rlStart + nImgs * perImg;

    if (lt >= rlStart && lt < rlEnd) {
      const fadeIn = easeOutExpo(prog(lt, rlStart, 0.45));
      const fadeOut = 1 - easeInOutQuart(prog(lt, Math.max(rlStart, rlEnd - 0.45), 0.45));
      const pRl = clamp(fadeIn * fadeOut, 0, 1);

      if (pRl > 0.01) {
        const cardW = Math.min(390, Math.floor(vw * 0.24));
        const padX = 16, padTop = 16, labelH = 44;
        const ih = Math.round(cardW * 350 / 560);
        const galW = cardW + padX * 2;
        const galH = padTop + ih + labelH;
        const gx = vx + vw - galW - 22;
        const gy = vy + vh - galH - 18 + (1 - fadeIn) * 30 + (1 - fadeOut) * 26;

        const elapsed = clamp(lt - rlStart, 0, Math.max(0.01, rlEnd - rlStart - 0.001));
        const idx = Math.min(nImgs - 1, Math.floor(elapsed / perImg));
        const localT = elapsed - idx * perImg;
        const scrollDur = Math.min(0.45, perImg * 0.24);
        const isScrolling = idx > 0 && localT < scrollDur;
        const uScroll = isScrolling ? easeInOutQuart(localT / scrollDur) : 1.0;
        const slideGap = cardW + 20;

        ctx.save();
        ctx.globalAlpha *= pRl;
        ctx.shadowColor = "rgba(0, 0, 0, 0.65)"; ctx.shadowBlur = 28;
        drawCard(gx, gy, galW, galH, 18, "rgba(7, 12, 27, 0.95)", C.gold, 2.0, false);
        ctx.shadowBlur = 0;

        const ix = gx + padX;
        const iy = gy + padTop;
        drawCard(ix, iy, cardW, ih, 12, "rgba(15, 23, 42, 0.9)", "rgba(148,163,184,0.3)", 1.2, false);

        const drawCarouselImg = (item, offsetX, slotAge) => {
          const url = item._asset_url || item._image_url || item.src || "";
          const img = MEDIA_CACHE.get(url);
          if (img && img.naturalWidth > 0) {
            const sc = Math.max(cardW / img.naturalWidth, ih / img.naturalHeight) * (1 + 0.04 * clamp(slotAge / perImg));
            const dw = img.naturalWidth * sc, dh = img.naturalHeight * sc;
            ctx.drawImage(img, ix + offsetX + (cardW - dw) / 2, iy + (ih - dh) / 2, dw, dh);
          }
        };

        ctx.save();
        roundRectPath(ix + 1, iy + 1, cardW - 2, ih - 2, 11);
        ctx.clip();
        if (isScrolling) {
          drawCarouselImg(rlImgs[idx - 1], -uScroll * slideGap, perImg);
          drawCarouselImg(rlImgs[idx], (1 - uScroll) * slideGap, localT);
        } else {
          drawCarouselImg(rlImgs[idx], 0, localT);
        }
        ctx.restore();

        const drawCarouselLabel = (item, offsetX) => {
          if (!item || !item.label) return;
          const lSz = fitFontSize(item.label, cardW - 12, "700", 20, 15, '"Segoe UI", sans-serif');
          ctx.font = `700 ${lSz}px "Segoe UI", sans-serif`;
          ctx.fillStyle = "#FDE68A"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.fillText(item.label, ix + cardW / 2 + offsetX, iy + ih + labelH / 2 + 2);
        };

        ctx.save();
        roundRectPath(gx + 6, iy + ih, galW - 12, labelH, 8);
        ctx.clip();
        if (isScrolling) {
          drawCarouselLabel(rlImgs[idx - 1], -uScroll * slideGap);
          drawCarouselLabel(rlImgs[idx], (1 - uScroll) * slideGap);
        } else {
          drawCarouselLabel(rlImgs[idx], 0);
        }
        ctx.restore();

        ctx.restore();
      }
    }
  }

  ctx.restore();

  if (hasFooter) {
    const fy = by + bh - 54;
    if (d.prereq && d.real_life) {
      const maxPillW = Math.floor((bw - 84) * 0.48);
      const prTxt = `FUNDAMENTALS: ${d.prereq}`;
      const prSz = fitFontSize(prTxt, maxPillW - 28, "700", 19, 15, 'Consolas, monospace');
      drawPill(bx + 32, fy, prTxt, C.teal, C.tealGlow, `700 ${prSz}px Consolas, monospace`, 14, 38);

      const rlTxt = `REAL LIFE: ${d.real_life}`;
      const rlSz = fitFontSize(rlTxt, maxPillW - 28, "700", 19, 15, '"Segoe UI", sans-serif');
      const rlFont = `700 ${rlSz}px "Segoe UI", sans-serif`;
      ctx.font = rlFont;
      const rw = ctx.measureText(rlTxt).width + 28;
      drawPill(bx + bw - 32 - rw, fy, rlTxt, C.gold, C.goldBg, rlFont, 14, 38);
    } else if (d.prereq) {
      const prTxt = `FUNDAMENTALS: ${d.prereq}`;
      const prSz = fitFontSize(prTxt, bw - 96, "700", 19, 15, 'Consolas, monospace');
      drawPill(bx + 32, fy, prTxt, C.teal, C.tealGlow, `700 ${prSz}px Consolas, monospace`, 14, 38);
    } else if (d.real_life) {
      const rlTxt = `REAL LIFE: ${d.real_life}`;
      const rlSz = fitFontSize(rlTxt, bw - 96, "700", 19, 15, '"Segoe UI", sans-serif');
      const rlFont = `700 ${rlSz}px "Segoe UI", sans-serif`;
      ctx.font = rlFont;
      const rw = ctx.measureText(rlTxt).width + 28;
      drawPill(bx + bw - 32 - rw, fy, rlTxt, C.gold, C.goldBg, rlFont, 14, 38);
    }
    if (d.caption && !d.prereq && !d.real_life) {
      ctx.font = '600 21px "Segoe UI", sans-serif'; ctx.fillStyle = C.muted; ctx.textAlign = "center";
      ctx.fillText(d.caption, bx + bw / 2, fy + 18);
    }
  }
}

function resolveActiveDiagram(scene, t) {
  const beats = scene.beats || [];
  let activeBeatIdx = -1;
  let activeBeat = null;
  let activeDiag = scene.data.diagram || null;
  let diagAnimStart = scene.proof_start || 0;
  let diagBeatIdx = 0;

  for (let i = 0; i < beats.length; i++) {
    const b = beats[i];
    if (t >= b.start - 0.05) {
      activeBeatIdx = i;
      activeBeat = b;
      if (b.diagram) {
        activeDiag = b.diagram;
        diagAnimStart = b.start;
        diagBeatIdx = i;
      }
    }
  }
  let diagEnd = scene.end || (activeBeat ? activeBeat.end : 8.0) || 8.0;
  for (let j = diagBeatIdx + 1; j < beats.length; j++) {
    if (beats[j].diagram) {
      diagEnd = beats[j].start;
      break;
    }
  }
  return {
    diagram: activeDiag || { kind: "key_points_panel" },
    activeBeatIdx,
    activeBeat,
    animStart: diagAnimStart,
    beatDur: Math.max(3.0, diagEnd - diagAnimStart),
  };
}

function drawDiagramPanel(scene, t, rx, ry, rw, rh) {
  const resolved = resolveActiveDiagram(scene, t);
  const d = resolved.diagram;
  const kind = d.kind || "key_points_panel";
  const sceneView = { ...scene, data: { ...scene.data, diagram: d } };
  const swapFade = resolved.animStart > (scene.proof_start || 0) + 0.05
    ? easeOutCubic(prog(t, resolved.animStart, 0.30))
    : 1.0;

  ctx.save();
  ctx.globalAlpha *= swapFade;
  if (kind === "linear_ray_graph") drawLinearRayGraph(sceneView, t, rx, ry, rw, rh);
  else if (kind === "singleton_classes") drawSingletonDiagram(sceneView, t, rx, ry, rw, rh);
  else if (kind === "mapping_arrows") drawMappingArrows(sceneView, t, rx, ry, rw, rh);
  else if (kind === "function_graph") drawFunctionGraph(sceneView, t, rx, ry, rw, rh);
  else if (kind === "relation_graph") drawRelationGraph(sceneView, t, rx, ry, rw, rh);
  else if (kind === "circuit_diagram") drawCircuitDiagram(d, t, rx, ry, rw, rh, false);
  else if (kind === "molecule_diagram") drawMoleculeDiagram(d, t, rx, ry, rw, rh, false);
  else if (kind === "svg_diagram" || kind === "image_diagram" || kind === "svg" || kind === "image") drawSvgOrImageDiagram(d, t, rx, ry, rw, rh, false, resolved.animStart);
  else if (kind === "table_panel") drawTablePanel(d, t, rx, ry, rw, rh, resolved.activeBeatIdx, resolved.animStart);
  else if (kind === "exercise_digest") drawExerciseDigest(d, t, rx, ry, rw, rh, resolved.activeBeatIdx, resolved.animStart);
  else if (kind === "mindmap_journey") drawMindmapJourney(sceneView, t, rx, ry, rw, rh, resolved.animStart);
  else if (kind === "chemistry_cinema" || kind === "cinema_stage") drawChemistryCinema(d, t, rx, ry, rw, rh, resolved.animStart, resolved.beatDur);
  else drawKeyPointsPanel(sceneView, t, rx, ry, rw, rh);
  ctx.restore();
}

function drawFullSlideTicker(scene, t, lx, ty, lw, th) {
  const beats = scene.beats || [];
  let activeIdx = 0;
  for (let i = 0; i < beats.length; i++) {
    if (t >= beats[i].start - 0.05) activeIdx = i;
  }
  const beat = beats[activeIdx];
  if (!beat) return;
  const pIn = easeOutCubic(prog(t, beat.start, 0.32));
  const neonFallback = C.neonPalette ? C.neonPalette[activeIdx % C.neonPalette.length] : C.teal;
  const accent = beat.accent === "gold" ? C.gold : beat.accent === "coral" ? C.coral : beat.is_trick ? C.gold : neonFallback;
  const bg = (beat.is_trick && !IS_BLACKBOARD) ? C.goldBg : C.panelMuted;

  ctx.save();
  ctx.globalAlpha *= pIn;
  drawCard(lx, ty, lw, th, 18, bg, accent, 1.8, true);
  ctx.fillStyle = accent;
  roundRectPath(lx + 14, ty + 14, 6, th - 28, 3);
  ctx.fill();

  const tagTxt = beat.tag || `ITEM ${activeIdx + 1}`;
  const pillW = drawPill(lx + 34, ty + 14, tagTxt, accent, beat.is_trick ? C.goldBg : C.tealGlow, '700 19px Consolas, monospace', 14, 32);

  if (beat.tokens && beat.tokens.length) {
    const tokX = lx + 34 + pillW + 18;
    const tokW = Math.max(300, lw - (tokX - lx) - 220);
    drawMathTokens(beat.tokens, tokX, ty + 30, 28, C.white, tokW, 44);
  }
  if (beat.sub) {
    const subCol = (beat.is_trick && !IS_BLACKBOARD) ? C.textWarm : C.textSecondary;
    const subLines = wrapLines(beat.sub, lw - 220, '500 24px "Segoe UI", sans-serif');
    if (subLines.length === 1 || th < 112) {
      const subSz = fitFontSize(beat.sub, lw - 220, "500", 24, 17, '"Segoe UI", sans-serif');
      ctx.font = `500 ${subSz}px "Segoe UI", sans-serif`;
      ctx.fillStyle = subCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(beat.sub, lx + 34, ty + th - 26);
    } else {
      const lines2 = subLines.slice(0, 2);
      ctx.font = '500 22px "Segoe UI", sans-serif';
      ctx.fillStyle = subCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      lines2.forEach((ln, li) => ctx.fillText(ln, lx + 34, ty + th - 46 + li * 27));
    }
  }

  // Beat progress dots on the right
  if (beats.length > 1) {
    const dotR = 6, gap = 18;
    const startX = lx + lw - 32 - (beats.length - 1) * gap;
    beats.forEach((b, i) => {
      ctx.beginPath();
      ctx.arc(startX + i * gap, ty + 28, i === activeIdx ? dotR + 2 : dotR, 0, Math.PI * 2);
      ctx.fillStyle = i === activeIdx ? accent : (t >= b.end ? C.emerald : "rgba(148, 163, 184, 0.35)");
      ctx.fill();
    });
  }
  ctx.restore();
}

function drawSplitBoard(scene, t, sceneAlpha, morph, badgeRightText) {
  const q = scene.data;
  ctx.save();
  ctx.globalAlpha = sceneAlpha * morph;
  ctx.translate(0, 32 * (1 - morph));

  const allBeats = scene.beats || [];
  if (q.layout === "cinematic") {
    const cx0 = 48, cy0 = 84, cw = 1824;
    const tickerH = allBeats.length ? 122 : 0;
    const mainH = (1018 - cy0) - (tickerH ? tickerH + 14 : 0);
    drawDiagramPanel(scene, t, cx0, cy0, cw, mainH);
    if (tickerH) {
      drawFullSlideTicker(scene, t, cx0, cy0 + mainH + 14, cw, tickerH);
    }
    ctx.restore();
    return;
  }

  const promptObj = q.prompt || {};
  const isSinglePageEx = q.layout === "single_page_exercise" || Boolean(q.question_box);
  const arFallback = promptObj.assertion
    ? ("Assertion (A): " + promptObj.assertion + (promptObj.reason ? "   •   Reason (R): " + promptObj.reason : ""))
    : "";
  const fullQText = promptObj.question_line || promptObj.math_line || arFallback || promptObj.short_math_line || q.title || "";
  const headerLine = promptObj.short_math_line || promptObj.math_line || promptObj.question_line || arFallback || q.title || "";

  let rightPillW = 0;
  let bFont = '700 22px "Segoe UI", sans-serif';
  if (badgeRightText) {
    const bf = fitFontSize(badgeRightText, 640, "700", 24, 17, '"Segoe UI", sans-serif');
    bFont = `700 ${bf}px "Segoe UI", sans-serif`;
    ctx.font = bFont;
    rightPillW = ctx.measureText(badgeRightText).width + 40;
  }
  const headerMaxW = Math.max(420, 1776 - rightPillW - 104);

  let headerH = 88;
  if (isSinglePageEx) {
    const qBoxLay = layoutRichMathBlock(fullQText, headerMaxW, 28, 17, 210, "600", '"Segoe UI", "Cambria Math", sans-serif');
    headerH = Math.max(104, Math.min(254, Math.ceil(qBoxLay.height + 40)));
    drawCard(72, 86, 1776, headerH, 18, C.panel, C.teal, 1.8, true);
    ctx.fillStyle = C.teal;
    roundRectPath(86, 102, 6, headerH - 32, 3);
    ctx.fill();
    if (badgeRightText) {
      drawPill(1848 - 22 - rightPillW, 86 + Math.round((headerH - 48) / 2), badgeRightText, C.emerald, C.emeraldBg, bFont, 20, 48);
    }
    drawRichMathLine(fullQText, 110, 86 + headerH / 2, headerMaxW, 28, 17, headerH - 28, C.white, "600", '"Segoe UI", "Cambria Math", sans-serif');
  } else {
    const headerHasMat = hasInlineMatrix(headerLine) || hasTallMath(headerLine);
    const hBoxLay = layoutRichMathBlock(headerLine, headerMaxW, 34, 18, 168, "700", '"Cambria Math", Cambria, serif');
    headerH = Math.max(headerHasMat ? 104 : 88, Math.min(180, Math.ceil(hBoxLay.height + 28)));
    drawCard(72, 86, 1776, headerH, 18, C.panel, C.border, 1.4, true);
    if (badgeRightText) {
      drawPill(1848 - 22 - rightPillW, 86 + Math.round((headerH - 48) / 2), badgeRightText, C.emerald, C.emeraldBg, bFont, 20, 48);
    }
    drawRichMathLine(headerLine, 108, 86 + headerH / 2, headerMaxW, 34, 18, headerH - 16, C.white, "700", '"Cambria Math", Cambria, serif');
  }

  const lx = 72, ly0 = 86 + headerH + 18, lw = 972;
  const boardH = 1004 - ly0;

  if (q.layout === "full_slide") {
    const tickerH = allBeats.length ? 98 : 0;
    const mainH = boardH - (tickerH ? tickerH + 16 : 0);
    drawDiagramPanel(scene, t, 72, ly0, 1776, mainH);
    if (tickerH) {
      drawFullSlideTicker(scene, t, 72, ly0 + mainH + 16, 1776, tickerH);
    }
    ctx.restore();
    return;
  }

  // Group into pages when beats specify explicit .page or when >5 beats would crowd cards
  const pages = [];
  if (allBeats.some(b => b.page != null)) {
    const byPage = new Map();
    for (const b of allBeats) {
      const pKey = b.page || 1;
      if (!byPage.has(pKey)) byPage.set(pKey, []);
      byPage.get(pKey).push(b);
    }
    for (const k of Array.from(byPage.keys()).sort((a, b) => a - b)) pages.push(byPage.get(k));
  } else if (allBeats.length > 5) {
    for (let i = 0; i < allBeats.length; i += 4) pages.push(allBeats.slice(i, i + 4));
  } else {
    pages.push(allBeats);
  }
  let pageIdx = 0;
  for (let pi = 0; pi < pages.length; pi++) {
    if (pages[pi].length && t >= pages[pi][0].start - 0.05) pageIdx = pi;
  }
  const beats = pages[pageIdx] || [];
  const pageHeaderH = pages.length > 1 ? 30 : 0;
  if (pages.length > 1) {
    const pgLabel = `SOLUTION STEPS  •  PAGE ${pageIdx + 1} / ${pages.length}`;
    drawPill(lx, ly0 - 2, pgLabel, C.teal, C.tealGlow, '700 16px Consolas, monospace', 14, 28);
  }
  const listY0 = ly0 + pageHeaderH + (pageHeaderH ? 8 : 0);
  const listH = boardH - pageHeaderH - (pageHeaderH ? 8 : 0);
  const count = Math.max(1, beats.length);
  const gap = count > 4 ? 14 : 20;
  const cardH = Math.min(184, Math.floor((listH - gap * (count - 1)) / count));

  beats.forEach((beat, idx) => {
    if (t < beat.start - 0.05) return;
    const pIn = easeOutExpo(prog(t, beat.start, 0.50));
    const isActive = t >= beat.start && t < beat.end;
    const isDone = t >= beat.end;
    const neonDefault = C.neonPalette ? C.neonPalette[idx % C.neonPalette.length] : C.teal;
    const accent = beat.accent === "gold" ? C.gold : beat.accent === "coral" ? C.coral : neonDefault;
    const bg = (beat.is_trick && !IS_BLACKBOARD)
      ? C.goldBg
      : isActive ? C.panelActive : C.panelMuted;
    const borderCol = isActive ? accent : beat.is_trick ? C.gold : (IS_BLACKBOARD ? "rgba(255,255,255,0.22)" : "rgba(148,163,184,0.16)");
    const cy = listY0 + idx * (cardH + gap) + (1 - pIn) * 28;

    ctx.save();
    ctx.globalAlpha = sceneAlpha * morph * pIn * (isDone && !beat.is_trick ? (IS_BLACKBOARD ? 1.0 : 0.78) : 1.0);
    if (isActive) {
      ctx.save();
      ctx.shadowColor = accent; ctx.shadowBlur = 20;
      drawCard(lx, cy, lw, cardH, 20, bg, borderCol, 2.2, false);
      ctx.restore();
    } else {
      drawCard(lx, cy, lw, cardH, 20, bg, borderCol, 1.4, true);
    }
    ctx.fillStyle = accent;
    roundRectPath(lx + 16, cy + 18, 6, cardH - 36, 3);
    ctx.fill();

    const msBadge = beat.ms_badge || beat.marks_tag || "";
    let msBadgeW = 0;
    if (msBadge) {
      const msFont = '700 16px Consolas, monospace';
      ctx.font = msFont;
      msBadgeW = ctx.measureText(msBadge).width + 24;
      const msCol = beat.is_trick ? C.gold : C.emerald;
      const msBg = beat.is_trick ? C.goldBg : C.emeraldBg;
      drawPill(lx + lw - 22 - msBadgeW, cy + 13, msBadge, msCol, msBg, msFont, 12, 28);
    }
    const tagMaxW = lw - 68 - (msBadgeW ? msBadgeW + 14 : 0);
    const tagSz = fitFontSize(beat.tag || "", tagMaxW, "700", 20, 15, 'Consolas, monospace');
    ctx.font = `700 ${tagSz}px Consolas, monospace`;
    ctx.fillStyle = accent; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(beat.tag || "", lx + 40, cy + 27);

    drawMathTokens(beat.tokens || [], lx + 40, cy + Math.round(cardH * 0.50), beat.is_trick ? 31 : 35, C.white, lw - 68, Math.max(58, cardH - 80));
    const subText = beat.sub || "";
    if (subText) {
      const subFontTest = '500 22px "Segoe UI", sans-serif';
      const subLines = wrapLines(subText, lw - 68, subFontTest);
      const subCol = IS_BLACKBOARD ? C.textSecondary : (beat.is_trick ? C.textWarm : "#94A3B8");
      if (subLines.length === 1) {
        const subSz = fitFontSize(subText, lw - 68, "500", 23, 16, '"Segoe UI", sans-serif');
        ctx.font = `500 ${subSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = subCol;
        ctx.fillText(subText, lx + 40, cy + cardH - 22);
      } else {
        const subSz = cardH >= 155 ? 20 : 18;
        const subLh = Math.round(subSz * 1.24);
        const linesCapped = wrapLines(subText, lw - 68, `500 ${subSz}px "Segoe UI", sans-serif`).slice(0, 2);
        ctx.font = `500 ${subSz}px "Segoe UI", sans-serif`;
        ctx.fillStyle = subCol;
        const baseSubY = cy + cardH - (linesCapped.length === 2 ? 32 : 22);
        linesCapped.forEach((ln, li) => ctx.fillText(ln, lx + 40, baseSubY + li * subLh));
      }
    }
    ctx.restore();
  });

  drawDiagramPanel(scene, t, 1072, ly0, 776, boardH);
  ctx.restore();
}

function drawMcqScene(scene, t) {
  const q = scene.data;
  const lt = t - scene.start;
  const enter = easeOutCubic(prog(lt, 0, 0.40));
  const exit = easeInOutQuart(prog(t, scene.end - 0.30, 0.30));
  const sceneAlpha = enter * (1 - exit);

  ctx.save();
  ctx.globalAlpha = sceneAlpha;

  const pillFont = '700 22px Consolas, monospace';
  const w1 = drawPill(72, 24, q.number_label || "MCQ", C.teal, C.tealGlow, pillFont, 20, 46);
  const typeBadge = q.mcq_subtype === "assertion_reason"
    ? `${q.marks || 1} MARK  •  ASSERTION-REASON`
    : `${q.marks || 1} MARK  •  MCQ`;
  drawPill(72 + w1 + 16, 24, typeBadge, C.gold, C.goldBg, pillFont, 20, 46);

  const srcText = formatSourcePill(q.sources);
  if (srcText) {
    const srcFont = '600 22px Consolas, monospace';
    ctx.font = srcFont;
    const sw = ctx.measureText(srcText).width + 40;
    drawPill(W - 72 - sw, 24, srcText, C.muted, C.panelSoft, srcFont, 20, 46);
  }

  const morph = easeInOutQuart(prog(t, scene.proof_start - 0.10, 0.65));

  if (morph < 0.99) {
    ctx.save();
    ctx.globalAlpha = sceneAlpha * (1 - morph);
    ctx.translate(0, -40 * morph);

    const pPrompt = easeOutExpo(prog(lt, 0.08, 0.55));
    ctx.save();
    ctx.globalAlpha = sceneAlpha * (1 - morph) * pPrompt;
    const pcX = 90, pcY = 94 + (1 - pPrompt) * 28, pcW = 1740, pcH = 324;
    drawCard(pcX, pcY, pcW, pcH, 26, C.panel, C.border, 1.8);

    const ag = ctx.createLinearGradient(0, pcY + 26, 0, pcY + pcH - 26);
    ag.addColorStop(0, C.teal); ag.addColorStop(1, C.indigo);
    ctx.fillStyle = ag;
    roundRectPath(pcX + 26, pcY + 34, 7, pcH - 68, 4);
    ctx.fill();

    const mathX = pcX + 74;
    const hasMiniGraph = Boolean(q.prompt.mini_graph);
    const hasFigure = Boolean(q.prompt.figure);
    const promptMaxW = (hasMiniGraph || hasFigure) ? pcW - 830 : pcW - 310;

    if (q.prompt.assertion && q.prompt.reason) {
      const aHasMat = hasInlineMatrix(q.prompt.assertion);
      const rHasMat = hasInlineMatrix(q.prompt.reason);
      const aPillY = aHasMat ? pcY + 84 : pcY + 48;
      const rPillY = aHasMat ? pcY + 236 : pcY + 188;
      drawPill(mathX, aPillY, "ASSERTION (A)", C.teal, C.tealGlow, '700 19px Consolas, monospace', 16, 38);
      if (aHasMat) {
        drawRichMathLine(q.prompt.assertion, mathX + 210, pcY + 104, promptMaxW - 216, 30, 18, 152, C.white, "600", '"Segoe UI", "Cambria Math", sans-serif');
      } else {
        const aTestFont = '600 32px "Segoe UI", "Cambria Math", sans-serif';
        const aLines = wrapLines(q.prompt.assertion, promptMaxW - 216, aTestFont);
        const aFont = aLines.length <= 2 ? aTestFont : '600 27px "Segoe UI", "Cambria Math", sans-serif';
        const aLh = aLines.length <= 2 ? 40 : 34;
        drawWrappedText(q.prompt.assertion, mathX + 210, pcY + 90, promptMaxW - 216, aLh, aFont, C.white, "left");
      }

      drawPill(mathX, rPillY, "REASON (R)", C.gold, C.goldBg, '700 19px Consolas, monospace', 16, 38);
      const reasonCol = IS_BLACKBOARD ? C.textWarm : "#E2E8F0";
      if (rHasMat) {
        drawRichMathLine(q.prompt.reason, mathX + 210, rPillY + 19, promptMaxW - 216, 28, 17, 118, reasonCol, "600", '"Segoe UI", "Cambria Math", sans-serif');
      } else {
        const rTestFont = '600 30px "Segoe UI", "Cambria Math", sans-serif';
        const rLines = wrapLines(q.prompt.reason, promptMaxW - 216, rTestFont);
        const rFont = rLines.length <= 2 ? rTestFont : '600 26px "Segoe UI", "Cambria Math", sans-serif';
        const rLh = rLines.length <= 2 ? 38 : 33;
        drawWrappedText(q.prompt.reason, mathX + 210, aHasMat ? pcY + 255 : pcY + 228, promptMaxW - 216, rLh, rFont, reasonCol, "left");
      }
    } else {
      const promptDisp = resolvePromptDisplay(q.prompt);
      const pHi = easeOutCubic(prog(lt, 1.5, 0.65));
      if (promptDisp.single) {
        const hasMat = hasInlineMatrix(promptDisp.primary);
        drawRichMathLine(
          promptDisp.primary, mathX, pcY + pcH / 2, promptMaxW,
          hasMat ? 48 : 54, 24, pcH - 56,
          C.white, "700", '"Cambria Math", Cambria, Georgia, serif',
          q.prompt.highlight_token, pHi
        );
      } else {
        const mathLine = promptDisp.primary;
        const hasMat = hasInlineMatrix(mathLine);
        const isTall = hasTallMath(mathLine);
        const mathY = hasMat ? pcY + 114 : (isTall ? pcY + 112 : pcY + 108);
        drawRichMathLine(
          mathLine, mathX, mathY, promptMaxW,
          hasMat ? 52 : 58, 24, hasMat ? 174 : (isTall ? 144 : 104),
          C.white, "700", '"Cambria Math", Cambria, Georgia, serif',
          q.prompt.highlight_token, pHi
        );

        const qLine = promptDisp.secondary;
        const qY = hasMat ? pcY + 258 : (isTall ? pcY + 244 : pcY + 228);
        if (hasInlineMatrix(qLine) || hasRichMathFeatures(qLine)) {
          drawRichMathLine(qLine, mathX, qY, promptMaxW, hasMat ? 34 : 38, 22, 112, C.textSecondary, "600", '"Cambria Math", Cambria, Georgia, serif');
        } else {
          const qFitSingle = fitFontSize(qLine, promptMaxW, "600", hasMat ? 36 : 40, 30, '"Segoe UI", sans-serif');
          ctx.font = `600 ${qFitSingle}px "Segoe UI", sans-serif`;
          if (ctx.measureText(qLine).width <= promptMaxW) {
            drawWrappedText(qLine, mathX, qY, promptMaxW, Math.round(qFitSingle * 1.24), `600 ${qFitSingle}px "Segoe UI", sans-serif`, C.textSecondary, "left");
          } else {
            const q2Font = `600 ${hasMat ? 30 : 34}px "Segoe UI", sans-serif`;
            const qLines = wrapLines(qLine, promptMaxW, q2Font);
            const useQFont = qLines.length <= 2 ? q2Font : '600 26px "Segoe UI", sans-serif';
            const qLh = qLines.length <= 2 ? (hasMat ? 36 : 42) : 32;
            drawWrappedText(qLine, mathX, qY, promptMaxW, qLh, useQFont, C.textSecondary, "left");
          }
        }
      }
      if (hasFigure) {
        drawPromptFigure(q.prompt.figure, t, pcX + 980, pcY + 20, 500, pcH - 40, sceneAlpha * (1 - morph) * pPrompt);
      } else if (hasMiniGraph) {
        drawMiniGraph(q.prompt.mini_graph, pcX + 1000, pcY + 26, 460, 266, sceneAlpha * (1 - morph) * pPrompt);
      }
    }

    const pTimerIn = easeOutBack(prog(t, scene.think_start, 0.35));
    const pTimerOut = 1 - easeOutCubic(prog(t, scene.reveal_start, 0.30));
    const timerVis = pTimerIn * pTimerOut;
    if (timerVis > 0.01) {
      const elapsed = clamp((t - scene.think_start) / (scene.think_end - scene.think_start));
      const rem = Math.max(1, Math.ceil((scene.think_end - t) - 0.001));
      const secFrac = (t - scene.think_start) % 1.0;
      const pulse = 1 + 0.10 * Math.exp(-secFrac * 7.0);
      const tx = pcX + pcW - 126, ty = pcY + pcH / 2, r = 72;
      ctx.save();
      ctx.translate(tx, ty); ctx.scale(timerVis, timerVis);
      ctx.strokeStyle = IS_BLACKBOARD ? "rgba(255, 228, 77, 0.22)" : "rgba(251, 191, 36, 0.18)"; ctx.lineWidth = 10;
      ctx.beginPath(); ctx.arc(0, 0, r, 0, Math.PI * 2); ctx.stroke();
      ctx.strokeStyle = C.gold; ctx.lineWidth = 10; ctx.lineCap = "round";
      ctx.shadowColor = C.gold; ctx.shadowBlur = 18;
      ctx.beginPath(); ctx.arc(0, 0, r, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * (1 - elapsed)); ctx.stroke();
      ctx.shadowBlur = 0; ctx.scale(pulse, pulse);
      ctx.font = '700 62px "Bahnschrift", Consolas, monospace';
      ctx.fillStyle = C.gold; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(String(rem), 0, 2);
      ctx.restore();
    }
    ctx.restore();

    const optStartT = scene.prompt_start + 1.0;
    const isReveal = t >= scene.reveal_start;
    const pRev = easeOutExpo(prog(t, scene.reveal_start, 0.55));

    (q.options || []).forEach((opt, i) => {
      const col = i % 2, row = Math.floor(i / 2);
      const ox = 90 + col * 886, oy = 442 + row * 196, ow = 854, oh = 172;
      const pCard = easeOutBack(prog(t, optStartT + i * 0.13, 0.48));
      if (pCard <= 0.01) return;

      const isCorrect = opt.label === q.correct_option;
      let cardAlpha = 1.0, cardScale = 1.0;
      const optAccent = IS_BLACKBOARD ? [C.teal, C.gold, C.coral, C.indigo][i % 4] : C.border;
      let fill = C.panel, border = optAccent, bw = 1.6;
      let badgeBg = IS_BLACKBOARD ? "rgba(255, 255, 255, 0.08)" : "rgba(148, 163, 184, 0.14)";
      let badgeCol = IS_BLACKBOARD ? optAccent : C.white, txtCol = C.white;

      if (t >= scene.think_start && t < scene.think_end) {
        const wave = ((t - scene.think_start) * 1.35) % 4;
        const dist = Math.abs(wave - i);
        if (dist < 0.75) {
          border = IS_BLACKBOARD
            ? `rgba(255, 228, 77, ${0.30 + 0.65 * (1 - dist / 0.75)})`
            : `rgba(251, 191, 36, ${0.25 + 0.55 * (1 - dist / 0.75)})`;
          bw = 2.2;
        }
      }
      if (isReveal) {
        if (isCorrect) {
          cardScale = 1 + 0.025 * pRev;
          fill = IS_BLACKBOARD ? C.panelSolid : `rgba(16, 185, 129, ${0.18 * pRev + 0.04})`;
          border = C.emerald; bw = 3.2; badgeBg = C.emerald; badgeCol = "#042F2E";
        } else {
          cardAlpha = 1 - 0.76 * pRev; cardScale = 1 - 0.02 * pRev;
        }
      }

      ctx.save();
      ctx.globalAlpha = sceneAlpha * (1 - morph) * Math.min(1, pCard) * cardAlpha;
      ctx.translate(ox + ow / 2, oy + oh / 2 + (1 - Math.min(1, pCard)) * 28);
      ctx.scale(cardScale, cardScale);
      ctx.translate(-ow / 2, -oh / 2);

      if (isReveal && isCorrect) {
        ctx.save(); ctx.shadowColor = "rgba(52, 211, 153, 0.42)"; ctx.shadowBlur = 34 * pRev;
        drawCard(0, 0, ow, oh, 22, fill, border, bw, false); ctx.restore();
      } else {
        drawCard(0, 0, ow, oh, 22, fill, border, bw, true);
      }

      ctx.fillStyle = badgeBg;
      ctx.beginPath(); ctx.arc(64, oh / 2, 34, 0, Math.PI * 2); ctx.fill();
      ctx.font = '700 32px "Bahnschrift", "Segoe UI", sans-serif';
      ctx.fillStyle = badgeCol; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(opt.label, 64, oh / 2 + 1);

      const optMaxW = ow - 228;
      if (opt.figure || opt.svg || opt._image_url) {
        const figObj = opt.figure || { kind: opt.svg ? "svg_diagram" : "image_diagram", svg: opt.svg, _svg_url: opt._svg_url, _image_url: opt._image_url, theme: opt.theme || "dark" };
        drawPromptFigure(figObj, t, 120, 14, optMaxW, oh - 28, 1);
      } else if (hasInlineMatrix(opt.text) || hasRichMathFeatures(opt.text)) {
        drawRichMathLine(opt.text, 124, oh / 2, optMaxW, 38, 20, oh - 24, txtCol, "600", '"Cambria Math", "Segoe UI", serif');
      } else {
        const singleLineFont = '600 38px "Segoe UI", "Cambria Math", sans-serif';
        const medSingleFont = '600 32px "Segoe UI", "Cambria Math", sans-serif';
        ctx.font = singleLineFont;
        if (ctx.measureText(opt.text).width <= optMaxW) {
          ctx.fillStyle = txtCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
          ctx.fillText(opt.text, 124, oh / 2 + 1);
        } else if ((ctx.font = medSingleFont) && ctx.measureText(opt.text).width <= optMaxW) {
          ctx.fillStyle = txtCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
          ctx.fillText(opt.text, 124, oh / 2 + 1);
        } else {
          const twoLineFont = '600 29px "Segoe UI", "Cambria Math", sans-serif';
          const lines2 = wrapLines(opt.text, optMaxW, twoLineFont);
          const useFont = lines2.length <= 2 ? twoLineFont : '600 24px "Segoe UI", "Cambria Math", sans-serif';
          const lh = lines2.length <= 2 ? 36 : 30;
          drawWrappedText(opt.text, 124, oh / 2 + 1, optMaxW, lh, useFont, txtCol, "left");
        }
      }
      if (isReveal && isCorrect) drawCheckmark(ow - 62, oh / 2, 28, prog(t, scene.reveal_start + 0.05, 0.55));
      ctx.restore();
    });

    if (t >= scene.think_start && t < scene.reveal_start) {
      const elapsed = clamp((t - scene.think_start) / (scene.think_end - scene.think_start));
      ctx.save();
      ctx.font = '700 23px Consolas, monospace'; ctx.fillStyle = C.gold; ctx.textAlign = "center";
      ctx.fillText("YOUR TURN  •  LOCK YOUR ANSWER BEFORE TIME RUNS OUT", W / 2, 874);
      roundRectPath(90, 906, 1740, 16, 8); ctx.fillStyle = IS_BLACKBOARD ? "rgba(255, 228, 77, 0.18)" : "rgba(251, 191, 36, 0.16)"; ctx.fill();
      roundRectPath(90, 906, 1740 * elapsed, 16, 8); ctx.fillStyle = C.gold; ctx.fill();
      ctx.restore();
    }

    if (isReveal) {
      const pBan = easeOutExpo(prog(t, scene.reveal_start + 0.10, 0.55));
      ctx.save();
      ctx.globalAlpha = sceneAlpha * (1 - morph) * pBan;
      const by = 842 + (1 - pBan) * 32;
      drawCard(90, by, 1740, 146, 22, IS_BLACKBOARD ? C.panel : C.emeraldBg, C.emerald, 2.2, true);
      const pillW = drawPill(126, by + 24, "OFFICIAL ANSWER", "#042F2E", C.emerald, '700 19px Consolas, monospace', 16, 36);
      const hlX = 126 + pillW + 24;
      const hlSz = fitFontSize(q.reveal.headline || "", 1830 - hlX - 30, "700", 36, 24, '"Bahnschrift", "Segoe UI", sans-serif');
      ctx.font = `700 ${hlSz}px "Bahnschrift", "Segoe UI", sans-serif`;
      ctx.fillStyle = C.white; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText(q.reveal.headline, hlX, by + 42);
      const slSz = fitFontSize(q.reveal.subline || "", 1660, "500", 28, 19, '"Segoe UI", sans-serif');
      ctx.font = `500 ${slSz}px "Segoe UI", sans-serif`; ctx.fillStyle = C.textSecondary;
      ctx.fillText(q.reveal.subline || "", 126, by + 104);
      ctx.restore();
    }
    ctx.restore();
  }

  if (morph > 0.01) {
    drawSplitBoard(scene, t, sceneAlpha, morph, `✓  ${q.reveal.headline}`);
  }
  ctx.restore();
}

function drawSubjectiveOrConceptScene(scene, t) {
  const q = scene.data;
  const lt = t - scene.start;
  const enter = easeOutCubic(prog(lt, 0, 0.40));
  const exit = easeInOutQuart(prog(t, scene.end - 0.30, 0.30));
  const sceneAlpha = enter * (1 - exit);

  ctx.save();
  ctx.globalAlpha = sceneAlpha;

  const isConcept = scene.kind === "concept";
  const leftTag = q.number_label || (isConcept ? "CONCEPT" : "QUESTION");
  const marksNum = Number(q.marks || 2);
  const marksKindLabel = marksNum === 2 ? "VSA" : marksNum === 3 ? "SA" : marksNum === 4 ? "CASE STUDY" : marksNum === 5 ? "LONG ANSWER" : "STEP-BY-STEP";
  const rightTag = isConcept ? (q.topic_tag || "TEXTBOOK EXPLANATION") : (q.type_badge || `${marksNum} MARKS  •  ${marksKindLabel}`);
  const pillFont = '700 22px Consolas, monospace';
  const sideX = q.layout === "cinematic" ? 48 : 72;
  const w1 = drawPill(sideX, 24, leftTag, C.teal, C.tealGlow, pillFont, 20, 46);
  drawPill(sideX + w1 + 16, 24, rightTag, C.gold, C.goldBg, pillFont, 20, 46);

  const srcText = formatSourcePill(q.sources);
  if (srcText) {
    const srcFont = '600 22px Consolas, monospace';
    ctx.font = srcFont;
    const sw = ctx.measureText(srcText).width + 40;
    drawPill(W - sideX - sw, 24, srcText, C.muted, C.panelSoft, srcFont, 20, 46);
  } else if (q.layout === "cinematic" && q.summary_badge) {
    const sumFont = '700 20px Consolas, monospace';
    ctx.font = sumFont;
    const sw = ctx.measureText(q.summary_badge).width + 40;
    drawPill(W - sideX - sw, 24, q.summary_badge, C.emerald, C.emeraldBg, sumFont, 20, 46);
  }

  const morph = scene.skip_prompt_card
    ? 1.0
    : easeInOutQuart(prog(t, scene.proof_start - 0.10, 0.65));

  if (morph < 0.99) {
    ctx.save();
    ctx.globalAlpha = sceneAlpha * (1 - morph);
    ctx.translate(0, -36 * morph);
    const pCard = easeOutExpo(prog(lt, 0.08, 0.55));
    const promptObj = q.prompt || {};
    const hasSubFig = Boolean(promptObj.figure);
    const isHook = isConcept && Boolean(q.hook_mode);
    const subTextMaxW = hasSubFig ? (isHook ? 860 : 920) : 1540;
    const subDisp = resolvePromptDisplay({
      math_line: promptObj.math_line || q.title || "",
      question_line: promptObj.question_line || promptObj.subtitle || "",
    });
    const hasHint = Boolean(promptObj.hint_line);

    const measureHint = (maxH) => {
      if (!hasHint) return { height: 0, font: '500 28px "Segoe UI", sans-serif', lh: 36, lines: [] };
      let hSz = 28;
      let hLh = 36;
      let hFont = `500 ${hSz}px "Segoe UI", sans-serif`;
      let hLines = wrapLines(promptObj.hint_line, subTextMaxW, hFont);
      while (hSz > 18 && hLines.length * hLh > maxH) {
        hSz -= 2;
        hLh = Math.round(hSz * 1.26);
        hFont = `500 ${hSz}px "Segoe UI", sans-serif`;
        hLines = wrapLines(promptObj.hint_line, subTextMaxW, hFont);
      }
      return { height: hLines.length * hLh, font: hFont, lh: hLh, lines: hLines };
    };

    const padTop = isHook ? 96 : 52;
    const padBot = 48;
    const gap1 = subDisp.single ? 0 : 28;
    const gap2 = hasHint ? 28 : 0;
    const maxCardH = 880;
    const maxContentBudget = maxCardH - padTop - padBot - gap1 - gap2;

    let hintInfo = measureHint(120);
    const bodyBudget = Math.max(240, maxContentBudget - hintInfo.height);
    let pBox = { height: 0 }, sBox = { height: 0 };
    let pMaxH = bodyBudget, sMaxH = 0;

    if (subDisp.single) {
      pMaxH = bodyBudget;
      pBox = measureRichMathBlock(subDisp.primary, subTextMaxW, isHook ? 54 : 48, 18, pMaxH, "700", '"Cambria Math", Cambria, Georgia, serif');
    } else {
      const pHasMat = hasInlineMatrix(subDisp.primary) || hasTallMath(subDisp.primary);
      const prelimP = measureRichMathBlock(subDisp.primary, subTextMaxW, isHook ? 50 : 44, 18, Math.round(bodyBudget * 0.55), "700", '"Cambria Math", Cambria, Georgia, serif');
      pMaxH = Math.min(Math.round(bodyBudget * 0.58), Math.max(pHasMat ? 140 : 80, prelimP.height + 8));
      sMaxH = Math.max(140, bodyBudget - pMaxH);
      pBox = measureRichMathBlock(subDisp.primary, subTextMaxW, isHook ? 50 : 44, 18, pMaxH, "700", '"Cambria Math", Cambria, Georgia, serif');
      sBox = measureRichMathBlock(subDisp.secondary, subTextMaxW, 36, 17, sMaxH, "600", '"Cambria Math", Cambria, Georgia, serif');
    }

    const contentH = pBox.height + (subDisp.single ? 0 : gap1 + sBox.height) + (hasHint ? gap2 + hintInfo.height : 0);
    const cardH = Math.max(560, Math.min(maxCardH, Math.ceil(contentH + padTop + padBot)));
    const baseY = Math.max(94, Math.round((1080 - cardH) / 2)) + (1 - pCard) * 28;

    drawCard(110, baseY, 1700, cardH, 28, C.panel, isHook ? C.gold : C.border, isHook ? 2.2 : 1.8);
    ctx.fillStyle = isHook ? C.gold : C.teal;
    roundRectPath(142, baseY + 42, 8, cardH - 84, 4);
    ctx.fill();

    if (isHook) {
      drawPill(194, baseY + 34, q.hook_badge || "⚡ REAL-LIFE HOOK", C.gold, C.goldBg, '700 20px Consolas, monospace', 16, 38);
    }

    const innerTop = baseY + padTop + Math.max(0, Math.round((cardH - padTop - padBot - contentH) / 2));
    const pCy = innerTop + pBox.height / 2;
    drawRichMathLine(subDisp.primary, 194, pCy, subTextMaxW, subDisp.single ? (isHook ? 54 : 48) : (isHook ? 50 : 44), 18, pMaxH, C.white, "700", '"Cambria Math", Cambria, Georgia, serif');

    let nextTop = innerTop + pBox.height;
    if (!subDisp.single) {
      nextTop += gap1;
      const sCy = nextTop + sBox.height / 2;
      drawRichMathLine(subDisp.secondary, 194, sCy, subTextMaxW, 36, 17, sMaxH, C.textSecondary, "600", '"Cambria Math", Cambria, Georgia, serif');
      nextTop += sBox.height;
    }
    if (hasHint) {
      nextTop += gap2;
      const hCy = nextTop + hintInfo.height / 2;
      drawWrappedText(promptObj.hint_line, 194, hCy, subTextMaxW, hintInfo.lh, hintInfo.font, C.gold, "left");
    }
    if (hasSubFig) {
      const figX = isHook ? 1100 : 1150;
      const figW = isHook ? 670 : 620;
      drawPromptFigure(promptObj.figure, t, figX, baseY + 42, figW, cardH - 84, sceneAlpha * (1 - morph));
    }
    ctx.restore();
  }

  if (morph > 0.01) {
    drawSplitBoard(scene, t, sceneAlpha, morph, q.summary_badge || (isConcept ? "KEY CONCEPT" : "OFFICIAL STEPS"));
  }
  ctx.restore();
}

function drawOutro(scene, t) {
  const lt = t - scene.start;
  const dur = Math.max(0.5, scene.end - scene.start);
  const logo = scene.data.logo || null;
  if (logo) {
    const dotS = logo.dot_s ?? 0.55;
    const inS = logo.zoom_in_s ?? 1.05;
    const outS = logo.zoom_out_s ?? 1.15;
    const holdEnd = Math.max(dotS + inS, dur - outS);
    const pText = easeOutExpo(prog(lt, dotS + 0.15, 0.70)) * (1 - easeInOutQuart(prog(lt, Math.max(0, dur - outS * 0.85), outS * 0.65)));

    let sc = 0.035;
    let lAlpha = 1.0;
    if (lt < dotS) {
      sc = 0.035 + 0.015 * Math.sin(lt * 8.0);
      lAlpha = easeOutCubic(lt / Math.max(0.1, dotS));
    } else if (lt < dotS + inS) {
      const u = easeOutBack((lt - dotS) / Math.max(0.1, inS));
      sc = 0.035 + 0.965 * u;
      lAlpha = 1.0;
    } else if (lt < holdEnd) {
      sc = 1.0 + 0.015 * Math.sin((lt - dotS - inS) * 2.0);
      lAlpha = 1.0;
    } else {
      const uOut = clamp((lt - holdEnd) / Math.max(0.1, outS));
      sc = Math.max(0.0, 1.0 - easeInOutQuart(uOut));
      lAlpha = Math.max(0.0, 1.0 - Math.pow(uOut, 1.7));
    }

    const sz = logo.size || 390;
    const lx = W / 2, ly = logo.y ?? 475;
    const url = logo._asset_url || logo._image_url || logo.src || "";
    const img = MEDIA_CACHE.get(url);

    // Title above & tagline/CTA below
    ctx.save();
    ctx.globalAlpha = pText;
    if (scene.data.badge) {
      const badgeFont = '700 22px Consolas, monospace';
      ctx.font = badgeFont;
      const bw = ctx.measureText(scene.data.badge).width + 48;
      drawPill((W - bw) / 2, 108, scene.data.badge, C.gold, C.goldBg, badgeFont, 24, 46);
    }
    if (scene.data.title) {
      const titleSz = fitFontSize(scene.data.title, 1680, "700", 74, 48, '"Bahnschrift", "Segoe UI", sans-serif');
      ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
      ctx.fillStyle = C.white; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(scene.data.title, W / 2, 206);
    }
    const lines = scene.data.summary || [];
    lines.slice(0, 2).forEach((ln, idx) => {
      const lSz = fitFontSize(ln, 1520, "600", 30, 20, '"Segoe UI", sans-serif');
      ctx.font = `600 ${lSz}px "Segoe UI", sans-serif`;
      ctx.fillStyle = C.neonPalette ? C.neonPalette[idx % C.neonPalette.length] : (idx === 0 ? C.teal : "#E2E8F0");
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(ln, W / 2, 765 + idx * 54);
    });
    ctx.restore();

    // Animated logo: tiny dot -> fast zoom-in -> hold -> zoom-out & vanish
    if (lAlpha > 0.005 && sc > 0.002) {
      ctx.save();
      ctx.globalAlpha = lAlpha;
      ctx.translate(lx, ly);
      ctx.scale(sc, sc);
      ctx.shadowColor = C.gold; ctx.shadowBlur = 34;
      if (img && img.naturalWidth > 0) {
        ctx.beginPath(); ctx.arc(0, 0, sz / 2, 0, Math.PI * 2); ctx.clip();
        ctx.drawImage(img, -sz / 2, -sz / 2, sz, sz);
      } else {
        ctx.fillStyle = C.gold;
        ctx.beginPath(); ctx.arc(0, 0, sz / 2, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore();
    }
    return;
  }

  const p0 = easeOutExpo(prog(lt, 0.0, 0.65));
  const pOut = 1 - easeInOutQuart(prog(t, scene.end - 0.5, 0.5));
  const items = scene.data.summary || [];
  const topY = items.length >= 4 ? 140 : 230;

  ctx.save();
  ctx.globalAlpha = p0 * pOut;
  const badgeFont = '700 24px Consolas, monospace';
  ctx.font = badgeFont;
  const bw = ctx.measureText(scene.data.badge).width + 52;
  drawPill((W - bw) / 2, topY + (1 - p0) * 24, scene.data.badge, C.emerald, C.emeraldBg, badgeFont, 26, 50);
  const titleSz = fitFontSize(scene.data.title || "", 1720, "700", 88, 60, '"Bahnschrift", "Segoe UI", sans-serif');
  ctx.font = `700 ${titleSz}px "Bahnschrift", "Segoe UI", sans-serif`;
  ctx.fillStyle = C.white; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(scene.data.title, W / 2, topY + 128 + (1 - p0) * 28);

  const listTop = topY + 206;
  const stepY = items.length >= 5 ? 102 : 114;
  const cardH = items.length >= 5 ? 84 : 92;
  items.forEach((line, i) => {
    const pi = easeOutCubic(prog(lt, 0.30 + i * 0.20, 0.55));
    ctx.save();
    ctx.globalAlpha = pi * pOut;
    const y = listTop + i * stepY + (1 - pi) * 20;
    const lineAccent = C.neonPalette ? C.neonPalette[i % C.neonPalette.length] : (i % 2 === 0 ? C.teal : C.gold);
    drawCard(220, y, 1480, cardH, 18, C.panel, IS_BLACKBOARD ? lineAccent : C.border, 1.5, true);
    ctx.fillStyle = lineAccent;
    roundRectPath(240, y + 18, 6, cardH - 36, 3);
    ctx.fill();
    const lSz = fitFontSize(line, 1380, "600", 30, 20, '"Segoe UI", sans-serif');
    ctx.font = `600 ${lSz}px "Segoe UI", sans-serif`;
    ctx.fillStyle = C.white; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(line, 272, y + cardH / 2);
    ctx.restore();
  });
  ctx.restore();
}

function renderFrame(t) {
  ctx.save();
  ctx.scale(OUT_W / W, OUT_H / H);
  drawBackground(t);
  for (const scene of TIMELINE.scenes) {
    if (t >= scene.start - 0.15 && t <= scene.end + 0.15) {
      if (scene.kind === "intro") drawIntro(scene, t);
      else if (scene.kind === "section") drawSection(scene, t);
      else if (scene.kind === "mcq") drawMcqScene(scene, t);
      else if (scene.kind === "subjective" || scene.kind === "concept") drawSubjectiveOrConceptScene(scene, t);
      else if (scene.kind === "outro") drawOutro(scene, t);
    }
  }
  ctx.restore();
}

async function postWithRetry(url, body, maxAttempts = 6) {
  let lastErr;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const resp = await fetch(url, { method: "POST", body });
      if (resp.ok) return resp;
      const detail = await resp.text().catch(() => "");
      if (resp.status >= 400 && resp.status < 500 && resp.status !== 408 && resp.status !== 429) {
        throw new Error(`HTTP ${resp.status} for ${url}${detail ? ": " + detail : ""}`);
      }
      lastErr = new Error(`HTTP ${resp.status} for ${url}${detail ? ": " + detail : ""}`);
    } catch (err) {
      if (err && typeof err.message === "string" && /^HTTP 4\d\d/.test(err.message)) {
        throw err;
      }
      lastErr = err;
    }
    await new Promise(r => setTimeout(r, Math.min(2000, 100 * Math.pow(2, attempt - 1))));
  }
  throw lastErr;
}

async function runExport() {
  await preloadMedia();
  const total = TIMELINE.total_frames;
  const jpegQ = OUT_W <= 1280 ? 0.86 : 0.93;
  for (let i = 0; i < total; i++) {
    renderFrame(i / FPS);
    const blob = await new Promise(res => canvas.toBlob(res, "image/jpeg", jpegQ));
    if (!blob) throw new Error("Canvas toBlob returned null at frame " + i);
    await postWithRetry(`/frame?i=${i}`, blob);
  }
  await postWithRetry("/done", "");
}

window.addEventListener("load", () => {
  runExport().catch(err => {
    postWithRetry("/error", String(err), 3).catch(() => {});
  });
});
</script>
</body>
</html>
"""


def find_free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _write_pipe_bytes(pipe, data: bytes) -> None:
    pipe.write(data)
    pipe.flush()


async def render_clip_mp4(resolved: dict, master_wav: Path, output_mp4: Path, asset_files: dict[str, Path] | None = None):
    html_text = RENDERER_HTML.replace("__TIMELINE_JSON__", json.dumps(resolved, ensure_ascii=False))
    fps = resolved["fps"]
    total_frames = resolved["total_frames"]
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    is_720p = resolved["width"] <= 1280
    preset = "fast" if is_720p else "medium"
    crf = "20" if is_720p else "17"

    ffmpeg_cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y", "-hide_banner", "-loglevel", "error",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", str(fps), "-i", "-",
        "-i", str(master_wav),
        "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE), "-ac", "2",
        "-shortest", str(output_mp4),
    ]
    ff_proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    done_event = asyncio.Event()
    frame_lock = asyncio.Lock()
    state = {
        "frames": 0,
        "error": None,
        "ffmpeg_broken": None,
        "closing": False,
        "active_write": None,
        "t0": time.perf_counter(),
    }
    assets = asset_files or {}
    mime_map = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".svg": "image/svg+xml", ".gif": "image/gif",
    }

    async def handle_index(_request):
        return web.Response(text=html_text, content_type="text/html")

    async def handle_asset(request):
        aid = request.query.get("id", "")
        fpath = assets.get(aid)
        if not fpath or not fpath.exists():
            return web.Response(status=404, text="Asset not found")
        ctype = mime_map.get(fpath.suffix.lower(), "application/octet-stream")
        body = await asyncio.to_thread(fpath.read_bytes)
        return web.Response(body=body, content_type=ctype)

    async def handle_frame(request):
        data = await request.read()
        raw_idx = request.query.get("i")
        frame_idx = None
        if raw_idx is not None:
            try:
                frame_idx = int(raw_idx)
            except ValueError:
                return web.Response(status=400, text=f"Invalid frame index: {raw_idx}")

        async with frame_lock:
            if state["closing"] or state["error"] or state["ffmpeg_broken"]:
                return web.Response(status=410, text="Render stopped")
            if frame_idx is not None:
                # Idempotent guard: a retried POST after a dropped 200 OK must not double-write a frame.
                if 0 <= frame_idx < state["frames"]:
                    return web.Response(text="ok")
                if frame_idx != state["frames"]:
                    return web.Response(
                        status=409,
                        text=f"Expected frame {state['frames']}, got {frame_idx}",
                    )
            write_task = asyncio.ensure_future(asyncio.to_thread(_write_pipe_bytes, ff_proc.stdin, data))
            state["active_write"] = write_task
            try:
                await asyncio.shield(write_task)
            except (BrokenPipeError, OSError, ValueError) as err:
                state["ffmpeg_broken"] = f"{type(err).__name__}: {err}"
                done_event.set()
                return web.Response(status=410, text="FFmpeg pipe closed")
            finally:
                if write_task.done():
                    state["active_write"] = None

            state["frames"] += 1
            if state["frames"] % 300 == 0 or state["frames"] == total_frames:
                dt = time.perf_counter() - state["t0"]
                print(f"    Rendered {state['frames']}/{total_frames} frames ({state['frames']/max(0.01,dt):.1f} fps)", flush=True)
            return web.Response(text="ok")

    async def handle_done(_request):
        done_event.set()
        return web.Response(text="bye")

    async def handle_error(request):
        state["error"] = await request.text()
        done_event.set()
        return web.Response(text="noted")

    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_get("/", handle_index)
    app.router.add_get("/asset", handle_asset)
    app.router.add_post("/frame", handle_frame)
    app.router.add_post("/done", handle_done)
    app.router.add_post("/error", handle_error)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    sockets = getattr(getattr(site, "_server", None), "sockets", None)
    port = sockets[0].getsockname()[1] if sockets else find_free_port()

    browser = find_browser()
    cancelled = False
    wait_err: Exception | None = None
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            chrome_proc = subprocess.Popen([
                str(browser),
                "--headless=new",
                "--use-gl=angle",
                "--use-angle=d3d11",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                f"--user-data-dir={profile}",
                f"--window-size={resolved['width']},{resolved['height']}",
                f"http://127.0.0.1:{port}/",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 600.0
                while not done_event.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Browser render timed out after 600s")
                    if chrome_proc.poll() is not None:
                        try:
                            await asyncio.wait_for(done_event.wait(), timeout=1.5)
                        except asyncio.TimeoutError:
                            raise RuntimeError(f"Browser exited unexpectedly with code {chrome_proc.returncode}")
                        break
                    try:
                        await asyncio.wait_for(done_event.wait(), timeout=min(2.0, remaining))
                    except asyncio.TimeoutError:
                        continue
            except asyncio.CancelledError:
                cancelled = True
                raise
            except Exception as err:
                wait_err = err
            finally:
                state["closing"] = True
                if chrome_proc.poll() is None:
                    chrome_proc.terminate()
                    try:
                        await asyncio.to_thread(chrome_proc.wait, 5)
                    except Exception:
                        chrome_proc.kill()
                        await asyncio.to_thread(chrome_proc.wait, 5)
    finally:
        state["closing"] = True
        abnormal = cancelled or wait_err is not None or state["error"] is not None or state["ffmpeg_broken"] is not None
        if abnormal and ff_proc.poll() is None:
            ff_proc.terminate()
        active_write = state.get("active_write")
        if active_write is not None:
            try:
                await asyncio.wait_for(asyncio.shield(active_write), timeout=5)
            except BaseException:
                pass
        await runner.cleanup()
        if ff_proc.stdin:
            try:
                ff_proc.stdin.close()
            except Exception:
                pass
        stderr_out = ""
        if ff_proc.stderr:
            try:
                stderr_out = await asyncio.to_thread(ff_proc.stderr.read)
                stderr_out = stderr_out.decode("utf-8", errors="replace")
            except Exception:
                stderr_out = ""
        try:
            rc = await asyncio.to_thread(ff_proc.wait, 60)
        except subprocess.TimeoutExpired:
            ff_proc.kill()
            rc = await asyncio.to_thread(ff_proc.wait, 5)

        if cancelled:
            output_mp4.unlink(missing_ok=True)
        elif state["error"]:
            output_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"Browser render error: {state['error']}")
        elif wait_err is not None:
            output_mp4.unlink(missing_ok=True)
            raise wait_err
        elif state["ffmpeg_broken"]:
            output_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg pipe closed ({state['ffmpeg_broken']}): {stderr_out}")
        elif rc != 0:
            output_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg failed ({rc}): {stderr_out}")
        elif state["frames"] != total_frames:
            output_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"Frame count mismatch: got {state['frames']} expected {total_frames}")


async def generate_auditions(narration: dict, out_dir: Path, cache_dir: Path):
    auditions = narration.get("audition_voices", [])
    script = narration.get("audition_script")
    if not auditions or not script:
        return
    audition_dir = out_dir / "voice_auditions"
    audition_dir.mkdir(parents=True, exist_ok=True)
    spoken = normalize_spoken_text(script, narration.get("pronunciation_glossary"))
    for aud in auditions:
        target = audition_dir / aud["filename"]
        if target.exists() and target.stat().st_size > 10000:
            continue
        clip = await synthesize_clip(spoken, aud["voice"], aud["rate"], aud.get("pitch", "+0Hz"), cache_dir)
        m = measure_loudness(clip["path"])
        run_ffmpeg(
            "-y", "-i", clip["path"],
            "-af", (
                f"highpass=f=75,lowpass=f=16000,"
                f"loudnorm=I=-16:TP=-1.5:LRA=7:measured_I={m['input_i']}:"
                f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
                f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true"
            ),
            "-ar", SAMPLE_RATE, "-ac", 1, "-c:a", "libmp3lame", "-b:a", "192k", target,
        )


def compute_clip_signature(
    clip_spec: dict,
    narration: dict,
    width: int,
    height: int,
    fps: int,
    theme: dict | None = None,
) -> str:
    cid = clip_spec["clip_id"]
    rel_segments = {
        k: v for k, v in narration.get("segments", {}).items()
        if k == cid or k.startswith(f"{cid}.") or k == clip_spec["payload"].get("narration_key")
    }
    sig_payload = {
        "payload": clip_spec["payload"],
        "segments": rel_segments,
        "voice_profile": narration["voice_profile"],
        "glossary": narration.get("pronunciation_glossary", {}),
        "width": width, "height": height, "fps": fps, "engine_v": 10,
    }
    if theme and theme.get("preset") == "blackboard":
        sig_payload["theme"] = theme
    blob = json.dumps(sig_payload, sort_keys=True, ensure_ascii=False)
    return sha256_bytes(blob.encode("utf-8"))


async def build_project(
    scenes_path: Path,
    narration_path: Path,
    out_dir: Path | None = None,
    only_ids: list[str] | None = None,
    skip_existing: bool = False,
    draft_720p: bool = False,
    do_merge: bool = False,
    include_bookends: bool = True,
    do_auditions: bool = False,
    workers: int = 1,
    tts_workers: int = DEFAULT_TTS_WORKERS,
    tts_retry_wait: float = DEFAULT_TTS_RETRY_WAIT,
    theme_preset: str | None = None,
) -> dict:
    scenes_path = scenes_path.resolve()
    narration_path = narration_path.resolve()
    out_dir = (out_dir or scenes_path.parent).resolve()

    scenes = load_json(scenes_path)
    narration = load_json(narration_path)
    validate_narration(narration)
    verify_source_chapter(scenes, scenes_path)

    lang = narration["language"]
    width = 1280 if draft_720p else int(scenes.get("width", 1280))
    height = 720 if draft_720p else int(scenes.get("height", 720))
    fps = int(scenes.get("fps", 30))
    workers = max(1, int(workers))
    resolved_theme = resolve_project_theme(scenes.get("subject", "Mathematics"), scenes, theme_preset)

    cache_dir = out_dir / ".tts_cache"
    clips_dir = out_dir / "clips" / lang
    clips_dir.mkdir(parents=True, exist_ok=True)

    if do_auditions:
        await generate_auditions(narration, out_dir, cache_dir)

    manifest_path = out_dir / f"manifest.{lang}.json"
    prev_by_id = {}
    if manifest_path.exists():
        for c in load_json(manifest_path).get("clips", []):
            prev_by_id[c["clip_id"]] = c

    default_name = scenes.get("merged_filename") or f"{slugify(scenes.get('chapter_id', 'video'))}_{lang}.mp4"

    def write_manifest(entries: list[dict]) -> dict:
        ordered = sorted(entries, key=lambda c: c.get("order", 0))
        manifest_obj = {
            "schema_version": "2.0.0",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "subject": scenes.get("subject", "Mathematics"),
            "mode": scenes.get("mode", "pyq"),
            "chapter_id": scenes.get("chapter_id"),
            "chapter_number": scenes.get("chapter_number"),
            "chapter_title": scenes.get("chapter_title"),
            "language": lang,
            "voice": narration["voice_profile"]["voice"],
            "rate": narration["voice_profile"]["rate"],
            "scenes_file": scenes_path.name,
            "narration_file": narration_path.name,
            "default_merged_filename": default_name,
            "clip_count": len(ordered),
            "total_duration_seconds": round(sum(c["duration_seconds"] for c in ordered), 3),
            "clips": ordered,
        }
        save_json(manifest_path, manifest_obj)
        return manifest_obj

    planned = plan_clips(scenes)
    only_set = set(only_ids) if only_ids else None
    completed_by_order: dict[int, dict] = {}
    pending_specs: list[tuple[dict, Path, str]] = []

    for clip_spec in planned:
        cid = clip_spec["clip_id"]
        target_mp4 = clips_dir / clip_spec["filename"]
        sig = compute_clip_signature(clip_spec, narration, width, height, fps, theme=resolved_theme)
        prev = prev_by_id.get(cid)

        should_skip = (only_set is not None and cid not in only_set) or (
            skip_existing and prev and prev.get("content_signature") == sig and target_mp4.exists()
        )
        if should_skip:
            if prev and target_mp4.exists():
                completed_by_order[clip_spec["order"]] = prev
                print(f"[SKIP] {clip_spec['filename']} (unchanged / not selected)", flush=True)
            continue
        pending_specs.append((clip_spec, target_mp4, sig))

    # Concurrently pre-synthesize all uncached TTS segments with a shared keep-alive connector
    # before starting Chrome render workers.
    if pending_specs:
        await prewarm_tts_batch(
            pending_specs, narration, cache_dir,
            tts_workers=tts_workers, retry_wait=tts_retry_wait,
        )

    sem = asyncio.Semaphore(workers)
    manifest_lock = asyncio.Lock()

    async def process_one(clip_spec: dict, target_mp4: Path, sig: str):
        async with sem:
            cid = clip_spec["clip_id"]
            print(f"[CLIP] {clip_spec['filename']} ({clip_spec['kind']})", flush=True)
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work_tmp:
                resolved, master_wav = await build_single_clip_timeline(
                    clip_spec, scenes, narration, cache_dir, Path(work_tmp), width, height, fps,
                    theme_preset=theme_preset,
                )
                clip_assets: dict[str, Path] = {}
                collect_scene_image_assets(resolved, scenes_path.parent, asset_map=clip_assets, mutate_urls=True)
                await render_clip_mp4(resolved, master_wav, target_mp4, asset_files=clip_assets)
            entry = {
                "order": clip_spec["order"],
                "clip_id": cid,
                "kind": clip_spec["kind"],
                "title": clip_spec["title"],
                "file": target_mp4.relative_to(out_dir).as_posix(),
                "sha256": await asyncio.to_thread(sha256_file, target_mp4),
                "size_mb": round(target_mp4.stat().st_size / (1024 * 1024), 2),
                "duration_seconds": resolved["total_duration"],
                "resolution": f"{width}x{height}",
                "fps": fps,
                "audio": resolved["audio_master"],
                "marks": clip_spec.get("marks"),
                "years": clip_spec.get("years", []),
                "sources": clip_spec.get("sources", []),
                "content_signature": sig,
            }
            async with manifest_lock:
                completed_by_order[clip_spec["order"]] = entry
                write_manifest(list(completed_by_order.values()))

    if workers == 1:
        for clip_spec, target_mp4, sig in pending_specs:
            await process_one(clip_spec, target_mp4, sig)
    else:
        await asyncio.gather(*(process_one(cs, mp4, sig) for cs, mp4, sig in pending_specs))

    manifest = write_manifest(list(completed_by_order.values()))

    merged_meta = None
    if do_merge and manifest["clips"]:
        print(f"[MERGE] Combining {len(manifest['clips'])} clips -> {default_name}", flush=True)
        merged_meta = merge_from_manifest(
            manifest_path,
            output_mp4=out_dir / default_name,
            include_bookends=include_bookends,
        )

    return {"manifest": manifest, "merged": merged_meta}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenes", help="Path to visual scenes.json (optional if --chapter and --part or --mode textbook are provided)")
    parser.add_argument("--mode", choices=["pyq", "textbook"], default="pyq", help="Mode when resolving --chapter (default: pyq)")
    parser.add_argument("--chapter", help="Shorthand chapter ID (e.g., ch01..ch14, mindmap, or 1..14)")
    parser.add_argument("--part", help="Shorthand batch part (e.g., part1, part2; required for pyq mode)")
    parser.add_argument("--subject", default="Maths", help="Subject folder under Output/PYQ or Output/textbook (default: Maths)")
    parser.add_argument("--narration", help="Path to narration.<lang>.json (auto-discovered via --lang if omitted)")
    parser.add_argument("--lang", default="en", help="Language code when auto-discovering narration.<lang>.json (default: en)")
    parser.add_argument("--out-dir", help="Output directory (defaults to scenes.json parent folder)")
    parser.add_argument("--only", help="Comma-separated clip_ids to render/re-render individually")
    parser.add_argument("--skip-existing", action="store_true", help="Skip clips whose scene + narration signature is unchanged")
    parser.add_argument("--draft-720p", action="store_true", help="Force 1280x720 output regardless of scenes.json width/height")
    parser.add_argument("--workers", type=int, default=1, help="Parallel clip render workers after TTS pre-synthesis (e.g., 2 or 3)")
    parser.add_argument("--tts-workers", type=int, default=DEFAULT_TTS_WORKERS, help=f"Concurrent Edge TTS synthesis workers (default: {DEFAULT_TTS_WORKERS})")
    parser.add_argument("--tts-retry-wait", type=float, default=DEFAULT_TTS_RETRY_WAIT, help=f"Initial retry backoff in seconds for Edge TTS failures (default: {DEFAULT_TTS_RETRY_WAIT})")
    parser.add_argument("--validate-only", action="store_true", help="Validate scenes + narration + provenance without TTS or rendering")
    parser.add_argument("--merge", action="store_true", help="Automatically run merge_videos.py (appending ThankYou.mp4 bookend) after rendering clips")
    parser.add_argument("--no-bookends", action="store_true", help="Disable auto-appending Output/common/ThankYou.mp4 during --merge")
    parser.add_argument("--auditions", action="store_true", help="Synthesize voice_auditions MP3s from narration file")
    parser.add_argument(
        "--theme",
        help="Color theme preset ('blackboard' [default] for pure black background with white & fluorescent text, or 'blue' for the optional navy studio theme)",
    )
    args = parser.parse_args()

    if args.scenes:
        scenes_path = Path(args.scenes).resolve()
    elif args.mode == "textbook" and args.chapter:
        _, _, ch_dir = resolve_textbook_dir(args.chapter, subject=args.subject)
        scenes_path = (ch_dir / "scenes.json").resolve()
    elif args.chapter and args.part:
        _, _, _, batch_dir = resolve_batch_dir(args.chapter, args.part, subject=args.subject)
        scenes_path = (batch_dir / "scenes.json").resolve()
    else:
        parser.error("Provide --chapter & --part, OR --mode textbook --chapter <chXX> --subject <Subject>, OR --scenes <path>.")

    if not scenes_path.exists():
        raise FileNotFoundError(f"Scenes file not found: {scenes_path}")

    narration_path = Path(args.narration).resolve() if args.narration else (scenes_path.parent / f"narration.{args.lang}.json")
    if not narration_path.exists():
        raise FileNotFoundError(f"Narration file not found: {narration_path}")

    if args.validate_only:
        report = validate_project(scenes_path, narration_path, draft_720p=args.draft_720p, theme_preset=args.theme)
        print(json.dumps(report, indent=2))
        return

    only_ids = [s.strip() for s in args.only.split(",") if s.strip()] if args.only else None

    result = asyncio.run(build_project(
        scenes_path=scenes_path,
        narration_path=narration_path,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        only_ids=only_ids,
        skip_existing=args.skip_existing,
        draft_720p=args.draft_720p,
        do_merge=args.merge,
        include_bookends=not args.no_bookends,
        do_auditions=args.auditions,
        workers=args.workers,
        tts_workers=args.tts_workers,
        tts_retry_wait=args.tts_retry_wait,
        theme_preset=args.theme,
    ))
    print(json.dumps({
        "manifest_clips": result["manifest"]["clip_count"],
        "total_duration_seconds": result["manifest"]["total_duration_seconds"],
        "merged_video": result["merged"]["video_file"] if result["merged"] else None,
    }, indent=2))


if __name__ == "__main__":
    main()
