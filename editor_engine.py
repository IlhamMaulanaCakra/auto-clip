"""
VOD Clip Fetcher & Video Editor Export Engine:
- Phase 1: Inspect VOD metadata & fetch exact timestamp slice via yt-dlp + FFmpeg.
- Phase 2: Transcribe editable subtitles (faster-whisper) and export edited 9:16 MP4
  with cut/merged segments, multiple duplicated/split layers (independent zoom & pan),
  and user-edited subtitles.
"""

import os
import json
import uuid
import shutil
import subprocess
from typing import Callable, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT_W, OUT_H = 720, 1280
OUT_FPS = 30
_WHISPER_MODEL = None


def get_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def get_whisper():
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        from faster_whisper import WhisperModel
        _WHISPER_MODEL = WhisperModel("base", device="cpu", compute_type="int8")
    return _WHISPER_MODEL


def parse_timestamp(val) -> float:
    """Parses seconds (90.5) or 'mm:ss' or 'hh:mm:ss' into float seconds."""
    if isinstance(val, (int, float)):
        return max(0.0, float(val))
    s = str(val or "").strip()
    if not s:
        return 0.0
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        if len(parts) == 2:
            return max(0.0, parts[0] * 60 + parts[1])
        if len(parts) == 3:
            return max(0.0, parts[0] * 3600 + parts[1] * 60 + parts[2])
    return max(0.0, float(s))


def _run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _yt_dlp_run(args: list[str], timeout: int = 240) -> subprocess.CompletedProcess:
    attempts = [
        ["yt-dlp", "--no-playlist", *args],
        ["yt-dlp", "--no-playlist", "--extractor-args", "youtube:player_client=android,tv_simply,web", *args],
        ["yt-dlp", "--no-playlist", "--extractor-args", "youtube:player_client=tv,ios,mweb", *args],
    ]
    last_res = None
    for cmd in attempts:
        res = _run(cmd, timeout=timeout)
        last_res = res
        if res.returncode == 0:
            return res
        err_low = (res.stderr or "").lower()
        if "sabr" not in err_low and "page needs to be reloaded" not in err_low and "sign in" not in err_low:
            break
    return last_res


def inspect_vod(url: str) -> dict:
    res = _yt_dlp_run(["--no-warnings", "--dump-single-json", url], timeout=90)
    if res.returncode != 0:
        raise RuntimeError(f"Could not read VOD URL: {res.stderr[-350:]}")
    info = json.loads(res.stdout)
    return {
        "title": info.get("title") or "Untitled VOD",
        "duration": float(info.get("duration") or 0),
        "thumbnail": info.get("thumbnail") or "",
        "uploader": info.get("uploader") or "",
        "is_live": bool(info.get("is_live")),
    }


def probe_video(path: str) -> dict:
    cap = cv2.VideoCapture(path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    dur = frames / fps if frames > 0 and fps > 0 else 0.0
    return {"width": w, "height": h, "fps": fps, "duration": round(dur, 2)}


def fetch_vod_slice(url: str, start_sec: float, length_sec: float, clips_dir: str) -> dict:
    os.makedirs(clips_dir, exist_ok=True)
    ffmpeg = get_ffmpeg()
    clip_id = uuid.uuid4().hex[:8]
    raw_out = os.path.join(clips_dir, f"raw_{clip_id}.mp4")
    final_out = os.path.join(clips_dir, f"clip_{clip_id}.mp4")

    start_sec = max(0.0, float(start_sec))
    length_sec = max(3.0, min(180.0, float(length_sec)))
    end_sec = start_sec + length_sec

    args = [
        "--ffmpeg-location", ffmpeg,
        "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
        "--merge-output-format", "mp4",
        "--download-sections", f"*{start_sec:.2f}-{end_sec:.2f}",
        "--force-keyframes-at-cuts",
        "-o", raw_out,
        url,
    ]
    res = _yt_dlp_run(args, timeout=240)
    src_found = raw_out if os.path.exists(raw_out) else None
    if not src_found:
        for fn in os.listdir(clips_dir):
            if fn.startswith(f"raw_{clip_id}") and fn.endswith((".mp4", ".mkv", ".webm")):
                src_found = os.path.join(clips_dir, fn)
                break
    if not src_found:
        raise RuntimeError(f"Failed to download clip slice: {res.stderr[-350:]}")

    # Normalize to clean browser-playable H.264/AAC MP4 with faststart for smooth seeking in the web editor
    norm_cmd = [
        ffmpeg, "-y", "-i", src_found,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        final_out,
    ]
    nres = _run(norm_cmd, timeout=240)
    if nres.returncode != 0 or not os.path.exists(final_out):
        shutil.move(src_found, final_out)
    else:
        try:
            os.remove(src_found)
        except OSError:
            pass

    meta = probe_video(final_out)
    return {
        "clip_id": clip_id,
        "filename": os.path.basename(final_out),
        "start_sec": start_sec,
        **meta,
    }


def transcribe_clip(clip_path: str, work_dir: str) -> list[dict]:
    os.makedirs(work_dir, exist_ok=True)
    ffmpeg = get_ffmpeg()
    wav_path = os.path.join(work_dir, f"sub_{uuid.uuid4().hex[:6]}.wav")
    _run([ffmpeg, "-y", "-i", clip_path, "-vn", "-ac", "1", "-ar", "16000", wav_path], timeout=120)
    if not os.path.exists(wav_path):
        return []
    try:
        model = get_whisper()
        segments, _ = model.transcribe(wav_path, vad_filter=True)
        out = []
        for idx, seg in enumerate(segments):
            txt = (seg.text or "").strip()
            if txt:
                out.append({
                    "id": idx + 1,
                    "start": round(float(seg.start), 2),
                    "end": round(float(seg.end), 2),
                    "text": txt,
                })
        return out
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for fp in (
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\impact.ttf",
    ):
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _render_subtitle_rgba(text: str, font_size: int = 42, color_hex: str = "#ffffff") -> np.ndarray:
    cw, ch = OUT_W, 220
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _load_font(max(22, min(72, int(font_size))))

    color_hex = (color_hex or "#ffffff").lstrip("#")
    if len(color_hex) == 6:
        r, g, b = int(color_hex[0:2], 16), int(color_hex[2:4], 16), int(color_hex[4:6], 16)
    else:
        r, g, b = 255, 255, 255

    words = text.split()
    lines = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if d.textbbox((0, 0), cand, font=font)[2] <= cw - 56:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:3]

    line_h = int(font_size * 1.28)
    start_y = (ch - line_h * len(lines)) // 2
    for i, line in enumerate(lines):
        bbox = d.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = (cw - tw) // 2
        y = start_y + i * line_h
        d.text((x, y), line, font=font, fill=(r, g, b, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))

    rgba = np.array(img, dtype=np.uint8)
    return rgba[:, :, [2, 1, 0, 3]]  # BGRA


def _blend_bgra(canvas: np.ndarray, bgra: np.ndarray, y: int):
    oh, ow = bgra.shape[:2]
    y1, y2 = max(0, y), min(canvas.shape[0], y + oh)
    if y1 >= y2:
        return
    sub = bgra[y1 - y:y2 - y, :ow]
    alpha = sub[:, :, 3:4].astype(np.float32) / 255.0
    roi = canvas[y1:y2, :ow].astype(np.float32)
    canvas[y1:y2, :ow] = (roi * (1.0 - alpha) + sub[:, :, :3].astype(np.float32) * alpha).astype(np.uint8)


def _draw_layer_into_slot(canvas: np.ndarray, frame: np.ndarray, layer: dict):
    """
    Renders one video layer into its vertical slot on the 720x1280 canvas.
    Matches the exact math of the HTML5 Canvas live preview in src/main.js!
    - slotY: 0..100 (% of canvas height)
    - slotH: 10..100 (% of canvas height)
    - zoom: 1.0..4.0 (1.0 fits full width of 16:9 video cleanly; >1.0 zooms in to fill vertical!)
    - panX: -100..100 (% shift horizontally)
    - panY: -100..100 (% shift vertically)
    """
    slot_y = int(round(OUT_H * (float(layer.get("slotY", 0)) / 100.0)))
    slot_h = max(32, int(round(OUT_H * (float(layer.get("slotH", 100)) / 100.0))))
    slot_y = max(0, min(OUT_H - 1, slot_y))
    slot_h = min(OUT_H - slot_y, slot_h)

    zoom = max(0.5, min(5.0, float(layer.get("zoom", 1.0))))
    pan_x = float(layer.get("panX", 0.0)) / 100.0
    pan_y = float(layer.get("panY", 0.0)) / 100.0

    fh, fw = frame.shape[:2]
    # Base scale fits full width (16:9 whole screen visible at zoom=1.0)
    base_scale = OUT_W / fw
    draw_w = max(16, int(round(fw * base_scale * zoom)))
    draw_h = max(16, int(round(fh * base_scale * zoom)))

    resized = cv2.resize(frame, (draw_w, draw_h), interpolation=cv2.INTER_LINEAR)

    # Create slot buffer
    slot_buf = np.zeros((slot_h, OUT_W, 3), dtype=np.uint8)

    # Center + pan offset
    max_shift_x = max(0.0, (draw_w - OUT_W) / 2.0) + OUT_W * 0.25
    max_shift_y = max(0.0, (draw_h - slot_h) / 2.0) + slot_h * 0.25
    dx = int(round((OUT_W - draw_w) / 2.0 + pan_x * max_shift_x))
    dy = int(round((slot_h - draw_h) / 2.0 + pan_y * max_shift_y))

    # Clip to slot bounds
    dst_x1 = max(0, dx)
    dst_y1 = max(0, dy)
    dst_x2 = min(OUT_W, dx + draw_w)
    dst_y2 = min(slot_h, dy + draw_h)

    if dst_x2 > dst_x1 and dst_y2 > dst_y1:
        src_x1 = dst_x1 - dx
        src_y1 = dst_y1 - dy
        src_x2 = src_x1 + (dst_x2 - dst_x1)
        src_y2 = src_y1 + (dst_y2 - dst_y1)
        slot_buf[dst_y1:dst_y2, dst_x1:dst_x2] = resized[src_y1:src_y2, src_x1:src_x2]

    canvas[slot_y:slot_y + slot_h, :OUT_W] = slot_buf


def export_edited_short(
    clip_path: str,
    project: dict,
    base_dir: str,
    output_dir: str,
    progress_cb: Optional[Callable[[str, int], None]] = None,
) -> dict:
    def report(msg: str, pct: int):
        if progress_cb:
            progress_cb(msg, pct)

    os.makedirs(output_dir, exist_ok=True)
    job_id = uuid.uuid4().hex[:8]
    work_dir = os.path.join(base_dir, "temp", f"exp_{job_id}")
    os.makedirs(work_dir, exist_ok=True)
    ffmpeg = get_ffmpeg()

    try:
        meta = probe_video(clip_path)
        src_dur = meta["duration"] or 10.0

        segments = project.get("segments") or [{"start": 0.0, "end": src_dur}]
        clean_segs = []
        for s in segments:
            st = max(0.0, min(src_dur, float(s.get("start", 0))))
            en = max(st + 0.1, min(src_dur, float(s.get("end", src_dur))))
            if en > st + 0.05:
                clean_segs.append((st, en))
        if not clean_segs:
            clean_segs = [(0.0, src_dur)]

        layers = project.get("layers") or [{"slotY": 0, "slotH": 100, "zoom": 1.0, "panX": 0, "panY": 0}]
        subtitles = project.get("subtitles") or []
        sub_style = project.get("subtitleStyle") or {}
        sub_font_size = int(sub_style.get("fontSize", 42))
        sub_y_pct = float(sub_style.get("yPct", 75))
        sub_color = sub_style.get("color", "#ffffff")

        # 1. Cut & merge audio track cleanly using FFmpeg filter_complex
        report("Cutting & merging audio segments...", 15)
        merged_wav = os.path.join(work_dir, "merged_audio.wav")
        a_filters = []
        a_inputs = []
        for idx, (st, en) in enumerate(clean_segs):
            a_filters.append(f"[0:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS[a{idx}]")
            a_inputs.append(f"[a{idx}]")
        filter_str = ";".join(a_filters) + f";{''.join(a_inputs)}concat=n={len(clean_segs)}:v=0:a=1[aout]"
        ares = _run([
            ffmpeg, "-y", "-i", clip_path,
            "-filter_complex", filter_str, "-map", "[aout]",
            "-ac", "2", "-ar", "44100", merged_wav,
        ], timeout=180)
        has_audio = (ares.returncode == 0 and os.path.exists(merged_wav))

        # 2. Pre-render edited subtitle overlays
        report("Preparing edited subtitles & video layers...", 28)
        sub_cache = []
        for s in subtitles:
            txt = (s.get("text") or "").strip()
            if txt:
                sub_cache.append({
                    "start": float(s.get("start", 0)),
                    "end": float(s.get("end", 0)),
                    "bgra": _render_subtitle_rgba(txt, sub_font_size, sub_color),
                })

        # Map output frame -> source timestamp across merged segments
        frame_times = []
        for st, en in clean_segs:
            n_f = max(1, int(round((en - st) * OUT_FPS)))
            for k in range(n_f):
                frame_times.append(st + k / OUT_FPS)

        total_out = len(frame_times)
        final_dur = total_out / OUT_FPS

        out_filename = f"edited_short_{job_id}.mp4"
        out_path = os.path.join(output_dir, out_filename)
        ff_log = os.path.join(work_dir, "ffmpeg_export.log")

        enc_cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{OUT_W}x{OUT_H}", "-r", str(OUT_FPS), "-i", "-",
        ]
        if has_audio:
            enc_cmd += ["-i", merged_wav, "-map", "0:v:0", "-map", "1:a:0"]
        else:
            enc_cmd += ["-map", "0:v:0"]

        enc_cmd += [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
            out_path,
        ]

        cap = cv2.VideoCapture(clip_path)
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        last_idx = -1
        cached_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        sub_y_px = int(round(OUT_H * (sub_y_pct / 100.0))) - 110

        report("Rendering final 9:16 video...", 35)
        with open(ff_log, "wb") as lf:
            proc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=lf)
            for f_idx, src_t in enumerate(frame_times):
                out_t = f_idx / OUT_FPS
                want_idx = int(src_t * src_fps)

                if want_idx != last_idx:
                    if want_idx < last_idx or (want_idx - last_idx) > 12:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, want_idx)
                        ok, frm = cap.read()
                        if ok and frm is not None:
                            cached_frame = frm
                    else:
                        while last_idx < want_idx:
                            ok, frm = cap.read()
                            last_idx += 1
                            if ok and frm is not None:
                                cached_frame = frm
                    last_idx = want_idx

                canvas = np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8)
                for layer in layers:
                    _draw_layer_into_slot(canvas, cached_frame, layer)

                # Draw divider lines between stacked layers if > 1 layer
                if len(layers) > 1:
                    for layer in layers[1:]:
                        sy = int(round(OUT_H * (float(layer.get("slotY", 0)) / 100.0)))
                        if 2 < sy < OUT_H - 2:
                            cv2.rectangle(canvas, (0, sy - 2), (OUT_W, sy + 2), (255, 255, 255), -1)

                # Subtitles use source timestamp OR merged timeline timestamp (match merged out_t!)
                for sc in sub_cache:
                    if sc["start"] <= out_t <= sc["end"]:
                        _blend_bgra(canvas, sc["bgra"], sub_y_px)
                        break

                proc.stdin.write(canvas.tobytes())
                if f_idx % 45 == 0:
                    report(f"Exporting MP4 ({int(100 * f_idx / max(1, total_out))}%)...", 35 + int(62 * f_idx / max(1, total_out)))

            cap.release()
            proc.stdin.close()
            proc.wait()

        if proc.returncode != 0 or not os.path.exists(out_path):
            err = open(ff_log, "r", encoding="utf-8", errors="replace").read()[-400:]
            raise RuntimeError(f"FFmpeg export failed: {err}")

        report("Export complete!", 100)
        return {
            "filename": out_filename,
            "duration": round(final_dur, 1),
            "segments_merged": len(clean_segs),
            "layers_count": len(layers),
            "subtitles_count": len(sub_cache),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
