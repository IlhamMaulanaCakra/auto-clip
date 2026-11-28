"""
Core 1-Click YouTube Shorts Auto-Clipper Engine:
- URL (YouTube / Twitch / etc.) or local video ingestion via yt-dlp + FFmpeg
- Highlight detection via YouTube "Most Replayed" heatmap, audio hype spikes, or Gemini AI
- Streamer facecam auto-detection (split-screen 9:16) OR audio-reactive PNGtuber avatar
- Word-level karaoke subtitles via faster-whisper
- Auto-edits: silence jump-cuts, zoom punches, SFX, and meme visual overlays (GTA Wasted, etc.)
"""

import os
import json
import math
import time
import uuid
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Optional

import cv2
import numpy as np
from scipy.io import wavfile
from PIL import Image, ImageDraw, ImageFont

from assets_gen import ensure_all_assets, _load_font

SAMPLE_RATE = 44100
OUT_W, OUT_H = 720, 1280  # Crisp 9:16 YouTube Shorts HD resolution
OUT_FPS = 30

_WHISPER_CACHE = {}


def get_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError(f"FFmpeg binary not found: {exc}")


def get_whisper_model(model_size: str = "base"):
    if model_size in _WHISPER_CACHE:
        return _WHISPER_CACHE[model_size]
    from faster_whisper import WhisperModel
    # Try cpu int8 by default for maximum Windows reliability (no external cuBLAS DLL issues)
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    _WHISPER_CACHE[model_size] = model
    return model


@dataclass
class EditCue:
    time: float          # Timestamp in FINAL edited timeline (seconds)
    duration: float = 1.1
    sfx: Optional[str] = None
    meme: Optional[str] = None
    zoom: float = 1.0
    effect: Optional[str] = None  # e.g., "wasted", "flash"


@dataclass
class ClipConfig:
    url: str = ""
    local_video_path: str = ""
    clip_duration: int = 32               # Target Short length (15 - 58s)
    start_override: Optional[float] = None
    face_mode: str = "auto"               # "auto", "avatar", "cam_tl", "cam_tr", "cam_bl", "cam_br", "none"
    gameplay_fit: str = "crop"            # "crop" (full action) or "blur" (padded blur)
    custom_avatar_path: str = ""
    edit_intensity: str = "balanced"      # "chill", "balanced", "chaotic"
    jump_cuts: bool = True
    whisper_model: str = "base"
    gemini_api_key: str = ""


def _run_cmd(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def extract_wav(video_path: str, wav_path: str, sr: int = SAMPLE_RATE):
    ffmpeg = get_ffmpeg()
    cmd = [
        ffmpeg, "-y", "-i", video_path,
        "-vn", "-ac", "1", "-ar", str(sr),
        "-f", "wav", wav_path,
    ]
    res = _run_cmd(cmd)
    if res.returncode != 0 or not os.path.exists(wav_path):
        raise RuntimeError(f"Audio extraction failed: {res.stderr[-400:]}")


def find_audio_highlight_window(wav_path: str, target_dur: float) -> tuple[float, float]:
    sr, data = wavfile.read(wav_path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    samples = data.astype(np.float32) / 32768.0
    total_dur = len(samples) / sr
    if total_dur <= target_dur + 2.0:
        return 0.0, total_dur

    hop_s = 0.5
    hop = int(sr * hop_s)
    n_bins = max(1, len(samples) // hop)
    rms = np.array([
        np.sqrt(np.mean(samples[i * hop:(i + 1) * hop] ** 2) + 1e-9)
        for i in range(n_bins)
    ])
    # Favor windows with both high average energy AND sudden excitement spikes
    diff = np.abs(np.diff(rms, prepend=rms[0]))
    score = rms + 1.4 * diff

    win_bins = max(1, int(target_dur / hop_s))
    if len(score) <= win_bins:
        return 0.0, min(total_dur, target_dur)

    conv = np.convolve(score, np.ones(win_bins), mode="valid")
    # Slightly discount the very first 3s and very last 5s (intros/outros)
    for idx in range(len(conv)):
        t_sec = idx * hop_s
        if t_sec < 3.0 or (total_dur - (t_sec + target_dur)) < 4.0:
            conv[idx] *= 0.82

    best_idx = int(np.argmax(conv))
    start = best_idx * hop_s
    end = min(total_dur, start + target_dur)
    return start, end


def download_or_prepare_source(
    cfg: ClipConfig,
    work_dir: str,
    progress: Callable[[str, int], None],
) -> tuple[str, str, float]:
    """
    Returns (clip_source_mp4, title, offset_in_original_sec).
    Smartly downloads only the highlight section for long VODs/streams!
    """
    ffmpeg = get_ffmpeg()
    ffmpeg_dir = os.path.dirname(ffmpeg)

    if cfg.local_video_path and os.path.exists(cfg.local_video_path):
        progress("Analyzing local video audio for best hype moment...", 14)
        cap = cv2.VideoCapture(cfg.local_video_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        total_dur = frames / fps if frames > 0 else 60.0
        cap.release()

        title = os.path.splitext(os.path.basename(cfg.local_video_path))[0]
        if cfg.start_override is not None:
            s = max(0.0, cfg.start_override)
            e = min(total_dur, s + cfg.clip_duration + 8.0)
        elif total_dur > cfg.clip_duration + 12:
            full_wav = os.path.join(work_dir, "scan_audio.wav")
            extract_wav(cfg.local_video_path, full_wav, sr=16000)
            hs, _ = find_audio_highlight_window(full_wav, cfg.clip_duration)
            s = max(0.0, hs - 3.0)
            e = min(total_dur, s + cfg.clip_duration + 8.0)
        else:
            return cfg.local_video_path, title, 0.0

        trimmed = os.path.join(work_dir, "source_slice.mp4")
        cmd = [
            ffmpeg, "-y", "-ss", f"{s:.2f}", "-to", f"{e:.2f}",
            "-i", cfg.local_video_path,
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            trimmed,
        ]
        _run_cmd(cmd)
        return (trimmed if os.path.exists(trimmed) else cfg.local_video_path), title, s

    if not cfg.url.strip():
        raise ValueError("Please provide a video/stream URL or upload a local video file.")

    url = cfg.url.strip()
    progress("Inspecting video/stream metadata & heatmap...", 8)
    meta_cmd = ["yt-dlp", "--no-playlist", "--dump-single-json", url]
    meta_res = _run_cmd(meta_cmd, timeout=90)
    if meta_res.returncode != 0:
        raise RuntimeError(f"yt-dlp could not read URL: {meta_res.stderr[-350:]}")

    info = json.loads(meta_res.stdout)
    title = info.get("title") or "Stream Clip"
    duration = float(info.get("duration") or 0)
    is_live = bool(info.get("is_live"))
    heatmap = info.get("heatmap") or []

    out_slice = os.path.join(work_dir, "source_slice.mp4")

    # Live stream: capture a live rolling window directly!
    if is_live:
        progress(f"Capturing {cfg.clip_duration}s live stream buffer...", 18)
        cmd = [
            "yt-dlp", "--no-playlist",
            "--ffmpeg-location", ffmpeg,
            "-f", "best[height<=720]/best",
            "--downloader", "ffmpeg",
            "--downloader-args", f"ffmpeg_i:-t {cfg.clip_duration + 4}",
            "-o", out_slice,
            url,
        ]
        res = _run_cmd(cmd, timeout=cfg.clip_duration + 90)
        if not os.path.exists(out_slice):
            raise RuntimeError(f"Live stream capture failed: {res.stderr[-350:]}")
        return out_slice, title, 0.0

    # Determine target slice for VODs
    slice_start = None
    if cfg.start_override is not None:
        slice_start = max(0.0, cfg.start_override)
    elif duration > (cfg.clip_duration + 25):
        if heatmap:
            # Pick YouTube "Most Replayed" #1 peak!
            best_pt = max(heatmap, key=lambda h: float(h.get("value", 0)))
            peak_mid = 0.5 * (float(best_pt.get("start_time", 0)) + float(best_pt.get("end_time", 0)))
            slice_start = max(0.0, min(duration - cfg.clip_duration, peak_mid - cfg.clip_duration * 0.35))
            progress(f"Found Most Replayed hype peak at {int(peak_mid // 60)}:{int(peak_mid % 60):02d}!", 16)
        elif duration > 210:
            # Long VOD without heatmap: fast audio-only scan first if under 45 mins, else sample exciting middle
            if duration <= 2700:
                progress("Scanning VOD audio track for loudest hype/reaction moment...", 15)
                scan_audio = os.path.join(work_dir, "vod_audio.m4a")
                acmd = [
                    "yt-dlp", "--no-playlist", "--ffmpeg-location", ffmpeg,
                    "-f", "worstaudio/bestaudio", "-o", scan_audio, url,
                ]
                ares = _run_cmd(acmd, timeout=180)
                if ares.returncode == 0 and os.path.exists(scan_audio):
                    scan_wav = os.path.join(work_dir, "vod_scan.wav")
                    extract_wav(scan_audio, scan_wav, sr=16000)
                    hs, _ = find_audio_highlight_window(scan_wav, cfg.clip_duration)
                    slice_start = max(0.0, hs - 3.0)
            if slice_start is None:
                slice_start = max(0.0, duration * 0.25)

    dl_cmd = [
        "yt-dlp", "--no-playlist",
        "--ffmpeg-location", ffmpeg,
        "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
        "--merge-output-format", "mp4",
    ]
    offset = 0.0
    if slice_start is not None and duration > 0:
        dl_s = max(0.0, slice_start - 3.0)
        dl_e = min(duration, slice_start + cfg.clip_duration + 9.0)
        offset = dl_s
        progress(f"Downloading highlight section ({int(dl_s // 60)}:{int(dl_s % 60):02d} - {int(dl_e // 60)}:{int(dl_e % 60):02d})...", 22)
        dl_cmd += ["--download-sections", f"*{dl_s:.1f}-{dl_e:.1f}", "--force-keyframes-at-cuts"]
    else:
        progress("Downloading video...", 20)

    dl_cmd += ["-o", out_slice, url]
    dl_res = _run_cmd(dl_cmd, timeout=300)
    # yt-dlp sometimes appends format extensions if merge differed
    if not os.path.exists(out_slice):
        candidates = [
            os.path.join(work_dir, f) for f in os.listdir(work_dir)
            if f.startswith("source_slice") and f.endswith((".mp4", ".mkv", ".webm"))
        ]
        if candidates:
            out_slice = candidates[0]
        else:
            raise RuntimeError(f"Video download failed: {dl_res.stderr[-400:]}")

    return out_slice, title, offset


def transcribe_clip_words(wav_path: str, model_size: str = "base") -> list[dict]:
    model = get_whisper_model(model_size)
    segments, _ = model.transcribe(
        wav_path,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=350),
    )
    words = []
    for seg in segments:
        if seg.words:
            for w in seg.words:
                txt = (w.word or "").strip()
                if txt:
                    words.append({
                        "word": txt,
                        "start": float(w.start),
                        "end": max(float(w.start) + 0.08, float(w.end)),
                    })
    return words


def build_keep_intervals(
    words: list[dict],
    clip_start: float,
    clip_end: float,
    jump_cuts: bool,
) -> list[tuple[float, float]]:
    """
    Builds source time intervals [s, e] to keep.
    When jump_cuts=True, trims dead air > 0.80s between spoken words for snappy Shorts pacing!
    """
    if not jump_cuts or len(words) < 4:
        return [(clip_start, clip_end)]

    in_range = [w for w in words if w["end"] > clip_start and w["start"] < clip_end]
    if len(in_range) < 4:
        return [(clip_start, clip_end)]

    pad = 0.22
    min_gap_to_cut = 0.82
    intervals = []

    # Keep small lead-in before first spoken word (up to 0.8s)
    cur_s = max(clip_start, min(clip_start + 0.8, in_range[0]["start"] - pad))
    cur_e = min(clip_end, in_range[0]["end"] + pad)

    for w in in_range[1:]:
        ws = max(clip_start, w["start"] - pad)
        we = min(clip_end, w["end"] + pad)
        if ws - cur_e > min_gap_to_cut:
            intervals.append((cur_s, cur_e))
            cur_s, cur_e = ws, we
        else:
            cur_e = max(cur_e, we)

    # Keep up to 1.0s reaction tail after last word
    cur_e = min(clip_end, max(cur_e, cur_e + 0.45))
    intervals.append((cur_s, cur_e))
    return intervals


def remap_time(src_t: float, intervals: list[tuple[float, float]]) -> Optional[float]:
    acc = 0.0
    for s, e in intervals:
        if src_t < s:
            return acc
        if s <= src_t <= e:
            return acc + (src_t - s)
        acc += (e - s)
    return acc


def plan_edits_with_gemini_or_local(
    remapped_words: list[dict],
    final_audio: np.ndarray,
    intensity: str,
    gemini_api_key: str = "",
) -> list[EditCue]:
    total_dur = len(final_audio) / SAMPLE_RATE
    if intensity == "chill":
        min_spacing, max_cues = 7.5, 4
    elif intensity == "chaotic":
        min_spacing, max_cues = 2.6, 12
    else:
        min_spacing, max_cues = 4.5, 7

    cues: list[EditCue] = []

    # Optional Gemini AI Edit Director
    if gemini_api_key.strip() and remapped_words:
        try:
            import google.generativeai as genai
            genai.configure(api_key=gemini_api_key.strip())
            transcript_lines = " ".join(
                f"[{w['start']:.1f}s]{w['word']}" for w in remapped_words[:180]
            )
            prompt = (
                "You are a viral YouTube Shorts gaming editor. Given word timestamps, return a JSON array of "
                f"up to {max_cues} punchy edit cues spaced at least {min_spacing}s apart within 0..{total_dur:.1f}s.\n"
                "Allowed sfx: ['vine_boom','whoosh','wasted_hit','level_up','record_scratch','pop']\n"
                "Allowed meme: ['wasted','mission_passed','bro_what','shock_stamp','live_reaction', null]\n"
                "Allowed effect: ['wasted','flash', null]\n"
                "Each item: {\"time\": float, \"sfx\": str, \"meme\": str|null, \"zoom\": 1.15, \"effect\": str|null}\n"
                f"Transcript:\n{transcript_lines}\nReturn ONLY raw JSON array."
            )
            model = genai.GenerativeModel("gemini-2.5-flash")
            resp = model.generate_content(prompt)
            txt = resp.text.strip()
            if "```" in txt:
                txt = txt.split("```")[1].lstrip("json").strip()
            parsed = json.loads(txt)
            for item in parsed:
                t = float(item.get("time", 0))
                if 0.2 <= t <= total_dur - 0.4:
                    cues.append(EditCue(
                        time=t,
                        duration=1.35 if item.get("meme") in ("wasted", "mission_passed") else 1.0,
                        sfx=item.get("sfx"),
                        meme=item.get("meme"),
                        zoom=float(item.get("zoom") or 1.15),
                        effect=item.get("effect"),
                    ))
        except Exception:
            cues = []

    # Local Keyword + Audio Spike Meme/SFX Planner
    if not cues:
        fail_kw = {"wasted", "dead", "died", "rip", "killed", "busted", "crashed", "lose", "lost"}
        win_kw = {"clutch", "win", "won", "easy", "gg", "insane", "crazy", "goat", "boom"}
        shock_kw = {"what", "wtf", "bro", "bruh", "wait", "way", "omg", "god", "ayo", "hell", "stop", "nah"}

        last_t = -99.0
        for idx, w in enumerate(remapped_words):
            clean = "".join(ch for ch in w["word"].lower() if ch.isalnum())
            t = w["start"]
            if t - last_t < min_spacing or t > total_dur - 0.5:
                continue

            # Check two-word phrase like "no way" or "let's go"
            prev_clean = ""
            if idx > 0:
                prev_clean = "".join(ch for ch in remapped_words[idx - 1]["word"].lower() if ch.isalnum())
            pair = f"{prev_clean} {clean}".strip()

            if clean in fail_kw:
                cues.append(EditCue(time=t, duration=1.55, sfx="wasted_hit", meme="wasted", zoom=1.14, effect="wasted"))
                last_t = t
            elif pair in ("lets go", "let go") or clean in win_kw:
                cues.append(EditCue(time=t, duration=1.45, sfx="level_up", meme="mission_passed", zoom=1.16, effect="flash"))
                last_t = t
            elif pair == "no way" or clean in shock_kw:
                meme_pick = "bro_what" if (len(cues) % 2 == 0) else "shock_stamp"
                sfx_pick = "vine_boom" if (len(cues) % 3 != 2) else "record_scratch"
                cues.append(EditCue(time=t, duration=1.05, sfx=sfx_pick, meme=meme_pick, zoom=1.18, effect="flash"))
                last_t = t

            if len(cues) >= max_cues:
                break

        # Top up with audio hype peaks so even non-English / pure reaction clips get punchy edits!
        hop = int(SAMPLE_RATE * 0.25)
        n_bins = len(final_audio) // hop
        if n_bins > 4 and len(cues) < max(2, max_cues // 2):
            rms = [float(np.sqrt(np.mean(final_audio[i * hop:(i + 1) * hop] ** 2))) for i in range(n_bins)]
            ranked = np.argsort(rms)[::-1]
            fallback_memes = ["live_reaction", "shock_stamp", None, "bro_what"]
            fallback_sfx = ["vine_boom", "whoosh", "pop", "vine_boom"]
            for b_idx in ranked:
                t = b_idx * 0.25
                if t < 0.5 or t > total_dur - 1.0:
                    continue
                if all(abs(t - c.time) >= min_spacing for c in cues):
                    k = len(cues)
                    cues.append(EditCue(
                        time=t,
                        duration=1.1,
                        sfx=fallback_sfx[k % len(fallback_sfx)],
                        meme=fallback_memes[k % len(fallback_memes)],
                        zoom=1.16,
                        effect="flash" if k == 0 else None,
                    ))
                    if len(cues) >= max(3, max_cues // 2):
                        break

    cues.sort(key=lambda c: c.time)
    return cues[:max_cues]


def detect_facecam_region(
    video_path: str,
    clip_start: float,
    clip_end: float,
    face_mode: str,
) -> Optional[tuple[int, int, int, int, str]]:
    """
    Returns (x1, y1, x2, y2, corner_name) in source frame pixels if facecam mode is used,
    or None if reactive avatar / full-screen mode should be used.
    """
    if face_mode in ("avatar", "none"):
        return None

    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)

    # Manual corner selection
    cam_w = int(w * 0.28)
    cam_h = int(cam_w * (460 / 720))
    cam_h = min(h // 2, max(120, cam_h))
    manual_map = {
        "cam_tl": (0, 0, cam_w, cam_h, "tl"),
        "cam_tr": (w - cam_w, 0, w, cam_h, "tr"),
        "cam_bl": (0, h - cam_h, cam_w, h, "bl"),
        "cam_br": (w - cam_w, h - cam_h, w, h, "br"),
    }
    if face_mode in manual_map:
        cap.release()
        return manual_map[face_mode]

    # Auto-detect corner facecam on landscape videos
    if w <= h:
        cap.release()
        return None

    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    detector = cv2.CascadeClassifier(cascade_path)

    corner_hits = {"tl": [], "tr": [], "bl": [], "br": []}
    n_samples = 10
    for i in range(n_samples):
        t = clip_start + (clip_end - clip_start) * (i + 0.5) / n_samples
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = detector.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(36, 36))
        for (fx, fy, fw, fh) in faces:
            # Streamer corner facecams have relatively small faces (< 22% frame width) near edges
            if fw > w * 0.24:
                continue
            cx, cy = fx + fw * 0.5, fy + fh * 0.5
            is_left = cx < w * 0.34
            is_right = cx > w * 0.66
            is_top = cy < h * 0.42
            is_bot = cy > h * 0.52
            if is_left and is_top:
                corner_hits["tl"].append((cx, cy, fw, fh))
            elif is_right and is_top:
                corner_hits["tr"].append((cx, cy, fw, fh))
            elif is_left and is_bot:
                corner_hits["bl"].append((cx, cy, fw, fh))
            elif is_right and is_bot:
                corner_hits["br"].append((cx, cy, fw, fh))

    cap.release()
    best_corner = max(corner_hits.keys(), key=lambda k: len(corner_hits[k]))
    hits = corner_hits[best_corner]
    if len(hits) < 3:
        return None

    med_cx = float(np.median([p[0] for p in hits]))
    med_cy = float(np.median([p[1] for p in hits]))
    med_fw = float(np.median([p[2] for p in hits]))

    box_w = int(np.clip(med_fw * 3.2, w * 0.20, w * 0.36))
    box_h = int(box_w * (460 / 720))
    x1 = int(np.clip(med_cx - box_w * 0.5, 0, w - box_w))
    y1 = int(np.clip(med_cy - box_h * 0.45, 0, h - box_h))
    return (x1, y1, x1 + box_w, y1 + box_h, best_corner)


def build_subtitle_chunks(remapped_words: list[dict], max_words: int = 3) -> list[dict]:
    chunks = []
    cur = []
    for w in remapped_words:
        cur.append(w)
        ends_sentence = w["word"].endswith((".", "!", "?", ","))
        if len(cur) >= max_words or (ends_sentence and len(cur) >= 2):
            chunks.append({
                "start": cur[0]["start"],
                "end": cur[-1]["end"] + 0.12,
                "words": cur,
            })
            cur = []
    if cur:
        chunks.append({
            "start": cur[0]["start"],
            "end": cur[-1]["end"] + 0.15,
            "words": cur,
        })
    # Prevent chunk overlap
    for i in range(len(chunks) - 1):
        chunks[i]["end"] = min(chunks[i]["end"], chunks[i + 1]["start"])
    return chunks


def render_caption_rgba(words_list: list[str], active_idx: int) -> np.ndarray:
    """
    Renders a punchy Shorts/Hormozi-style karaoke subtitle bar (BGRA numpy array)
    with active word highlighted in a bright pill + thick black outline.
    """
    cw, ch = OUT_W, 210
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    display_words = [w.upper() for w in words_list]
    joined_len = sum(len(w) for w in display_words)
    font_size = 56 if joined_len <= 14 else (46 if joined_len <= 20 else 38)
    font = _load_font(font_size, bold=True)

    space_w = 18
    boxes = [d.textbbox((0, 0), w, font=font) for w in display_words]
    widths = [b[2] - b[0] for b in boxes]
    heights = [b[3] - b[1] for b in boxes]
    total_w = sum(widths) + space_w * max(0, len(display_words) - 1)

    # Wrap to 2 lines if wider than safe margin
    lines = []
    if total_w > cw - 70 and len(display_words) >= 2:
        mid = (len(display_words) + 1) // 2
        lines.append(list(range(0, mid)))
        lines.append(list(range(mid, len(display_words))))
    else:
        lines.append(list(range(len(display_words))))

    line_h = max(heights, default=50) + 22
    start_y = (ch - line_h * len(lines)) // 2

    for l_idx, idxs in enumerate(lines):
        lw = sum(widths[i] for i in idxs) + space_w * max(0, len(idxs) - 1)
        cur_x = (cw - lw) // 2
        cur_y = start_y + l_idx * line_h
        for i in idxs:
            w_txt = display_words[i]
            ww, wh = widths[i], heights[i]
            is_active = (i == active_idx)
            if is_active:
                pad_x, pad_y = 12, 6
                d.rounded_rectangle(
                    (cur_x - pad_x, cur_y - pad_y + 4, cur_x + ww + pad_x, cur_y + wh + pad_y + 10),
                    radius=14,
                    fill=(250, 204, 21, 245),
                    outline=(0, 0, 0, 255),
                    width=4,
                )
                d.text(
                    (cur_x, cur_y),
                    w_txt,
                    font=font,
                    fill=(15, 23, 42, 255),
                    stroke_width=3,
                    stroke_fill=(255, 255, 255, 255),
                )
            else:
                d.text(
                    (cur_x, cur_y),
                    w_txt,
                    font=font,
                    fill=(255, 255, 255, 255),
                    stroke_width=6,
                    stroke_fill=(0, 0, 0, 255),
                )
            cur_x += ww + space_w

    rgba = np.array(img, dtype=np.uint8)
    # Convert RGBA -> BGRA for fast OpenCV blending
    return rgba[:, :, [2, 1, 0, 3]]


def alpha_Composite_bgra(canvas_bgr: np.ndarray, overlay_bgra: np.ndarray, x: int, y: int):
    oh, ow = overlay_bgra.shape[:2]
    ch, cw = canvas_bgr.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(cw, x + ow), min(ch, y + oh)
    if x1 >= x2 or y1 >= y2:
        return
    sub_ov = overlay_bgra[y1 - y:y2 - y, x1 - x:x2 - x]
    alpha = sub_ov[:, :, 3:4].astype(np.float32) / 255.0
    roi = canvas_bgr[y1:y2, x1:x2].astype(np.float32)
    blended = roi * (1.0 - alpha) + sub_ov[:, :, :3].astype(np.float32) * alpha
    canvas_bgr[y1:y2, x1:x2] = blended.astype(np.uint8)


def crop_fill_aspect(frame: np.ndarray, target_w: int, target_h: int, zoom: float = 1.0, center_bias_x: float = 0.5) -> np.ndarray:
    fh, fw = frame.shape[:2]
    target_aspect = target_w / target_h
    src_aspect = fw / fh

    if src_aspect > target_aspect:
        crop_h = fh
        crop_w = int(fh * target_aspect)
    else:
        crop_w = fw
        crop_h = int(fw / target_aspect)

    crop_w = max(64, int(crop_w / zoom))
    crop_h = max(64, int(crop_h / zoom))

    cx = int(fw * center_bias_x)
    cy = fh // 2
    x1 = int(np.clip(cx - crop_w // 2, 0, fw - crop_w))
    y1 = int(np.clip(cy - crop_h // 2, 0, fh - crop_h))
    cropped = frame[y1:y1 + crop_h, x1:x1 + crop_w]
    return cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LINEAR)


def render_blur_fit(frame: np.ndarray, target_w: int, target_h: int, zoom: float = 1.0) -> np.ndarray:
    bg = crop_fill_aspect(frame, target_w, target_h, zoom=1.15)
    bg = cv2.GaussianBlur(bg, (35, 35), 0)
    bg = (bg.astype(np.float32) * 0.55).astype(np.uint8)

    fh, fw = frame.shape[:2]
    scale = (target_w / fw) * zoom
    nw = int(fw * scale)
    nh = int(fh * scale)
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)

    # Place gameplay slightly above vertical center so avatar & captions have room below
    cx = (nw - target_w) // 2
    cropped_fg = resized[:, max(0, cx):max(0, cx) + target_w]
    if cropped_fg.shape[1] < target_w:
        cropped_fg = cv2.resize(cropped_fg, (target_w, nh))

    y_pos = max(0, (target_h - nh) // 2 - 90)
    h_fit = min(nh, target_h - y_pos)
    bg[y_pos:y_pos + h_fit, :target_w] = cropped_fg[:h_fit, :target_w]
    return bg


def load_png_bgra(path: str, max_w: Optional[int] = None) -> np.ndarray:
    pil_img = Image.open(path).convert("RGBA")
    if max_w and pil_img.width != max_w:
        ratio = max_w / pil_img.width
        pil_img = pil_img.resize((max_w, int(pil_img.height * ratio)), Image.Resampling.LANCZOS)
    arr = np.array(pil_img, dtype=np.uint8)
    return arr[:, :, [2, 1, 0, 3]]


def make_circular_custom_avatar(path: str, talking: bool, size: int = 230) -> np.ndarray:
    src = Image.open(path).convert("RGBA")
    # Center square crop
    m = min(src.width, src.height)
    sx = (src.width - m) // 2
    sy = (src.height - m) // 2
    inner = size - 24
    src = src.crop((sx, sy, sx + m, sy + m)).resize((inner, inner), Image.Resampling.LANCZOS)

    mask = Image.new("L", (inner, inner), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, inner, inner), fill=255)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    ring_color = (57, 255, 20, 255) if talking else (99, 102, 241, 230)
    ring_w = 8 if talking else 5
    d.ellipse((4, 4, size - 4, size - 4), fill=(15, 23, 42, 220), outline=ring_color, width=ring_w)
    out.paste(src, (12, 12), mask)
    arr = np.array(out, dtype=np.uint8)
    return arr[:, :, [2, 1, 0, 3]]


def mix_audio_with_sfx(
    raw_wav_path: str,
    intervals: list[tuple[float, float]],
    cues: list[EditCue],
    sfx_dir: str,
    out_wav_path: str,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Slices source audio according to keep_intervals, mixes SFX cues, saves out_wav_path,
    and returns (final_voice_mono_float, per_frame_rms_envelope).
    """
    sr, data = wavfile.read(raw_wav_path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    voice_full = data.astype(np.float32) / 32768.0

    pieces = []
    fade = int(0.012 * sr)  # 12ms micro-crossfade to avoid jump-cut clicks
    for s, e in intervals:
        i1 = max(0, int(s * sr))
        i2 = min(len(voice_full), int(e * sr))
        seg = voice_full[i1:i2].copy()
        if len(seg) > fade * 2:
            seg[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            seg[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        pieces.append(seg)

    voice = np.concatenate(pieces) if pieces else np.zeros(sr, dtype=np.float32)
    mixed = voice.copy()

    # Mix SFX
    for cue in cues:
        if not cue.sfx:
            continue
        sfx_file = os.path.join(sfx_dir, f"{cue.sfx}.wav")
        if not os.path.exists(sfx_file):
            continue
        ssr, sdata = wavfile.read(sfx_file)
        if sdata.ndim > 1:
            sdata = sdata.mean(axis=1)
        sfx_f = sdata.astype(np.float32) / 32768.0 * 0.52
        pos = int(cue.time * sr)
        if 0 <= pos < len(mixed):
            end_pos = min(len(mixed), pos + len(sfx_f))
            mixed[pos:end_pos] += sfx_f[:end_pos - pos]

    # Soft limiter
    mixed = np.tanh(mixed * 1.15) * 0.92
    pcm = np.clip(mixed * 32767, -32768, 32767).astype(np.int16)
    wavfile.write(out_wav_path, sr, pcm)

    # Frame-by-frame voice RMS envelope at OUT_FPS (for reactive PNGtuber mouth/bounce!)
    total_frames = max(1, int(round((len(voice) / sr) * OUT_FPS)))
    spf = max(1, int(sr / OUT_FPS))
    env = np.zeros(total_frames, dtype=np.float32)
    for f_idx in range(total_frames):
        a = f_idx * spf
        b = min(len(voice), a + spf)
        if b > a:
            env[f_idx] = float(np.sqrt(np.mean(voice[a:b] ** 2)))
    p90 = float(np.percentile(env, 90)) if len(env) else 0.05
    if p90 > 1e-5:
        env = np.clip(env / p90, 0.0, 1.5)
    return voice, env


def generate_short(
    cfg: ClipConfig,
    base_dir: str,
    output_dir: str,
    progress_cb: Optional[Callable[[str, int], None]] = None,
) -> dict:
    def report(msg: str, pct: int):
        if progress_cb:
            progress_cb(msg, pct)

    t0 = time.time()
    assets = ensure_all_assets(base_dir)
    job_id = uuid.uuid4().hex[:8]
    work_dir = os.path.join(base_dir, "temp", job_id)
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    try:
        # 1. Ingest video / stream slice
        src_video, title, src_offset = download_or_prepare_source(cfg, work_dir, report)

        # 2. Extract 44.1kHz WAV for highlight refinement, Whisper, & SFX mixing
        report("Extracting audio & running local Whisper speech-to-text...", 34)
        src_wav = os.path.join(work_dir, "slice_audio.wav")
        extract_wav(src_video, src_wav, sr=SAMPLE_RATE)

        words = transcribe_clip_words(src_wav, model_size=cfg.whisper_model)

        # Determine exact [clip_start, clip_end] inside src_video (capped <= 58s for YT Shorts)
        cap_probe = cv2.VideoCapture(src_video)
        src_fps = cap_probe.get(cv2.CAP_PROP_FPS) or 30.0
        src_frames = cap_probe.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        slice_dur = src_frames / src_fps if src_frames > 0 else float(cfg.clip_duration)
        cap_probe.release()

        target_len = min(58.0, max(12.0, float(cfg.clip_duration)))
        if slice_dur > target_len + 2.0:
            clip_s, clip_e = find_audio_highlight_window(src_wav, target_len)
            # Snap start cleanly to nearest spoken word within +/- 2.0s
            near_words = [w for w in words if abs(w["start"] - clip_s) <= 2.2]
            if near_words:
                clip_s = max(0.0, near_words[0]["start"] - 0.18)
                clip_e = min(slice_dur, clip_s + target_len)
        else:
            clip_s, clip_e = 0.0, min(58.5, slice_dur)

        # 3. Build jump-cut intervals & remap word timestamps
        report("Planning silence jump-cuts, zoom punches, SFX & meme overlays...", 52)
        intervals = build_keep_intervals(words, clip_s, clip_e, jump_cuts=cfg.jump_cuts)

        remapped_words = []
        for w in words:
            if w["end"] <= clip_s or w["start"] >= clip_e:
                continue
            # Check if word falls inside a kept interval
            kept = any(w["end"] > s and w["start"] < e for s, e in intervals)
            if not kept:
                continue
            rs = remap_time(max(clip_s, w["start"]), intervals)
            re = remap_time(min(clip_e, w["end"]), intervals)
            if re > rs + 0.03:
                remapped_words.append({"word": w["word"], "start": rs, "end": re})

        # Preliminary voice array to plan audio-peak edits
        sr_tmp, raw_pcm = wavfile.read(src_wav)
        raw_f = (raw_pcm.mean(axis=1) if raw_pcm.ndim > 1 else raw_pcm).astype(np.float32) / 32768.0
        prelim_voice = np.concatenate([
            raw_f[max(0, int(s * sr_tmp)):min(len(raw_f), int(e * sr_tmp))]
            for s, e in intervals
        ]) if intervals else np.zeros(SAMPLE_RATE, dtype=np.float32)

        cues = plan_edits_with_gemini_or_local(
            remapped_words=remapped_words,
            final_audio=prelim_voice,
            intensity=cfg.edit_intensity,
            gemini_api_key=cfg.gemini_api_key,
        )

        # 4. Mix voice + SFX audio & compute reactive avatar voice envelope
        mixed_wav = os.path.join(work_dir, "final_mixed.wav")
        _, voice_env = mix_audio_with_sfx(src_wav, intervals, cues, assets["sfx_dir"], mixed_wav)
        total_out_frames = len(voice_env)
        final_dur = total_out_frames / OUT_FPS

        # 5. Detect streamer facecam or prepare reactive PNGtuber avatar
        report("Setting up 9:16 layout, streamer cam/avatar & karaoke captions...", 64)
        facecam_box = detect_facecam_region(src_video, clip_s, clip_e, cfg.face_mode)

        avatar_idle_bgra = None
        avatar_talk_bgra = None
        use_avatar = (facecam_box is None and cfg.face_mode != "none")
        if use_avatar:
            if cfg.custom_avatar_path and os.path.exists(cfg.custom_avatar_path):
                avatar_idle_bgra = make_circular_custom_avatar(cfg.custom_avatar_path, talking=False, size=230)
                avatar_talk_bgra = make_circular_custom_avatar(cfg.custom_avatar_path, talking=True, size=230)
            else:
                avatar_idle_bgra = load_png_bgra(assets["avatar_idle"], max_w=235)
                avatar_talk_bgra = load_png_bgra(assets["avatar_talk"], max_w=235)

        # Preload meme overlays
        meme_imgs = {}
        for m_name in ("wasted", "mission_passed", "bro_what", "shock_stamp", "live_reaction"):
            mp = os.path.join(assets["meme_dir"], f"{m_name}.png")
            if os.path.exists(mp):
                target_mw = OUT_W if m_name in ("wasted", "mission_passed") else 360
                meme_imgs[m_name] = load_png_bgra(mp, max_w=target_mw)

        # Pre-render subtitle chunks (fast lookup by frame!)
        sub_chunks = build_subtitle_chunks(remapped_words, max_words=3)
        caption_cache: dict[tuple[int, int], np.ndarray] = {}
        for c_idx, ch in enumerate(sub_chunks):
            w_strs = [w["word"] for w in ch["words"]]
            for a_idx in range(len(w_strs)):
                caption_cache[(c_idx, a_idx)] = render_caption_rgba(w_strs, a_idx)

        # Map each output frame index -> source timestamp
        out_to_src_time = np.zeros(total_out_frames, dtype=np.float64)
        cur_frame = 0
        for s, e in intervals:
            seg_len = e - s
            n_f = int(round(seg_len * OUT_FPS))
            for k in range(n_f):
                if cur_frame < total_out_frames:
                    out_to_src_time[cur_frame] = s + (k / OUT_FPS)
                    cur_frame += 1
        while cur_frame < total_out_frames:
            out_to_src_time[cur_frame] = intervals[-1][1]
            cur_frame += 1

        # 6. Render 9:16 video piped directly into FFmpeg H.264 encoder
        safe_slug = "".join(c if c.isalnum() else "_" for c in title)[:32].strip("_") or "short"
        out_filename = f"{safe_slug}_{job_id}.mp4"
        out_mp4 = os.path.join(output_dir, out_filename)

        ffmpeg = get_ffmpeg()
        enc_cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-pix_fmt", "bgr24",
            "-s", f"{OUT_W}x{OUT_H}",
            "-r", str(OUT_FPS),
            "-i", "-",
            "-i", mixed_wav,
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            out_mp4,
        ]

        report("Rendering 9:16 YouTube Short (subtitles, avatar/cam & meme edits)...", 74)
        ff_err_path = os.path.join(work_dir, "ffmpeg_encode.log")
        ff_err_file = open(ff_err_path, "wb")
        proc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=ff_err_file)

        cap = cv2.VideoCapture(src_video)
        src_vid_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        last_read_idx = -1
        cached_src_frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        sub_ptr = 0
        for f_idx in range(total_out_frames):
            out_t = f_idx / OUT_FPS
            src_t = out_to_src_time[f_idx]
            target_src_idx = int(src_t * src_vid_fps)

            if target_src_idx != last_read_idx:
                if target_src_idx < last_read_idx or (target_src_idx - last_read_idx) > 12:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, target_src_idx)
                    ok, frm = cap.read()
                    if ok and frm is not None:
                        cached_src_frame = frm
                else:
                    while last_read_idx < target_src_idx:
                        ok, frm = cap.read()
                        last_read_idx += 1
                        if ok and frm is not None:
                            cached_src_frame = frm
                last_read_idx = target_src_idx

            frame = cached_src_frame

            # Determine active edit cues at out_t
            active_zoom = 1.0
            active_meme = None
            active_effect = None
            meme_age = 0.0
            for cue in cues:
                if cue.time <= out_t <= cue.time + cue.duration:
                    dt = out_t - cue.time
                    # Smooth punch-in zoom curve
                    active_zoom = max(active_zoom, cue.zoom - 0.04 * (dt / max(0.1, cue.duration)))
                    if cue.meme:
                        active_meme = cue.meme
                        meme_age = dt
                    if cue.effect:
                        active_effect = cue.effect

            # Compose 9:16 canvas
            if facecam_box is not None:
                # Split-Screen: Top Gameplay (720x820) + Bottom Streamer Cam (720x460)
                canvas = np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8)
                x1, y1, x2, y2, corner = facecam_box
                # Shift gameplay crop slightly away from corner cam so cam isn't duplicated
                bias_x = 0.58 if corner in ("tl", "bl") else 0.42
                top_game = crop_fill_aspect(frame, OUT_W, 820, zoom=active_zoom, center_bias_x=bias_x)
                cam_crop = frame[y1:y2, x1:x2]
                bot_cam = cv2.resize(cam_crop, (OUT_W, 460), interpolation=cv2.INTER_LINEAR)
                canvas[:820, :] = top_game
                canvas[820:, :] = bot_cam
                # Neon divider bar
                cv2.rectangle(canvas, (0, 816), (OUT_W, 824), (250, 204, 21), -1)
            else:
                # Full 9:16 Gameplay + Reactive PNGtuber Avatar
                if cfg.gameplay_fit == "blur":
                    canvas = render_blur_fit(frame, OUT_W, OUT_H, zoom=active_zoom)
                else:
                    canvas = crop_fill_aspect(frame, OUT_W, OUT_H, zoom=active_zoom)

            # Special visual effects (GTA WASTED grayscale/red tint or impact flash)
            if active_effect == "wasted":
                gray = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY)
                tinted = cv2.merge([
                    (gray * 0.45).astype(np.uint8),
                    (gray * 0.45).astype(np.uint8),
                    np.clip(gray * 0.72 + 25, 0, 255).astype(np.uint8),
                ])
                canvas = tinted
            elif active_effect == "flash" and meme_age < 0.09:
                canvas = np.clip(canvas.astype(np.int16) + 55, 0, 255).astype(np.uint8)

            # Draw Reactive Streamer Avatar (bounces + swaps mouth on voice RMS!)
            if use_avatar and avatar_idle_bgra is not None:
                lvl = float(voice_env[f_idx])
                is_talking = lvl > 0.28
                av_img = avatar_talk_bgra if is_talking else avatar_idle_bgra
                bounce_y = int(min(18.0, lvl * 16.0) * abs(math.sin(out_t * 18.0))) if is_talking else 0
                ax = OUT_W - av_img.shape[1] - 18
                ay = OUT_H - av_img.shape[0] - 42 - bounce_y
                alpha_Composite_bgra(canvas, av_img, ax, ay)

            # Draw Meme Visual Overlay
            if active_meme and active_meme in meme_imgs:
                m_bgra = meme_imgs[active_meme]
                if active_meme in ("wasted", "mission_passed"):
                    mx = 0
                    my = (OUT_H - m_bgra.shape[0]) // 2 - 90
                else:
                    # Pop-in animation on top-left / upper area
                    mx = (OUT_W - m_bgra.shape[1]) // 2
                    my = 115
                alpha_Composite_bgra(canvas, m_bgra, mx, my)

            # Draw Pop-In Word-by-Word Subtitles
            while sub_ptr < len(sub_chunks) and sub_chunks[sub_ptr]["end"] < out_t:
                sub_ptr += 1
            if sub_ptr < len(sub_chunks):
                ch = sub_chunks[sub_ptr]
                if ch["start"] <= out_t <= ch["end"]:
                    active_w_idx = 0
                    word_age = 0.1
                    for wi, wobj in enumerate(ch["words"]):
                        if out_t >= wobj["start"]:
                            active_w_idx = wi
                            word_age = out_t - wobj["start"]
                    cap_bgra = caption_cache.get((sub_ptr, active_w_idx))
                    if cap_bgra is not None:
                        # Place captions right at eye-level (above split seam or lower-middle)
                        sub_y = 665 if facecam_box is not None else 835
                        if word_age < 0.07:
                            sub_y -= 6  # Snappy pop-up micro-bounce on each word!
                        alpha_Composite_bgra(canvas, cap_bgra, 0, sub_y)

            proc.stdin.write(canvas.tobytes())

            if f_idx % 60 == 0:
                pct = 74 + int(23 * (f_idx / max(1, total_out_frames)))
                report(f"Encoding Short ({int(100 * f_idx / max(1, total_out_frames))}%)...", pct)

        cap.release()
        proc.stdin.close()
        proc.wait()
        ff_err_file.close()

        if proc.returncode != 0 or not os.path.exists(out_mp4):
            err_txt = ""
            if os.path.exists(ff_err_path):
                with open(ff_err_path, "r", encoding="utf-8", errors="replace") as ef:
                    err_txt = ef.read()[-400:]
            raise RuntimeError(f"FFmpeg encoding failed: {err_txt}")

        report("Done! Your YouTube Short is ready.", 100)
        return {
            "filename": out_filename,
            "output_path": out_mp4,
            "title": title,
            "duration": round(final_dur, 1),
            "source_start": round(src_offset + clip_s, 1),
            "layout_used": f"Split-Screen Facecam ({facecam_box[4].upper()})" if facecam_box else (
                "Reactive Avatar Overlay" if use_avatar else "Full Gameplay"
            ),
            "words_count": len(remapped_words),
            "edits_applied": len(cues),
            "jump_cuts_count": max(0, len(intervals) - 1),
            "elapsed_sec": round(time.time() - t0, 1),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
