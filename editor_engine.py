"""
Local Video Import + Auto-Clip (Best Moment + Subtitles) + 9:16 Video Editor Engine.
Zero URL/YouTube dependencies — 100% offline local video processing via FFmpeg & Whisper.
"""

import os
import uuid
import shutil
import subprocess
from typing import Callable, Optional

import cv2
import numpy as np
from scipy.io import wavfile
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


def probe_video(path: str) -> dict:
    cap = cv2.VideoCapture(path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    dur = frames / fps if frames > 0 and fps > 0 else 0.0
    return {"width": w, "height": h, "fps": fps, "duration": round(dur, 2)}


def normalize_imported_video(raw_path: str, final_path: str) -> dict:
    """Ensures any imported video (.mkv/.mov/.webm/.mp4) plays & seeks smoothly in the browser."""
    ext = os.path.splitext(raw_path)[1].lower()
    if ext == ".mp4":
        shutil.move(raw_path, final_path)
        return probe_video(final_path)

    ffmpeg = get_ffmpeg()
    res = _run([
        ffmpeg, "-y", "-i", raw_path,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        final_path,
    ], timeout=300)
    if res.returncode == 0 and os.path.exists(final_path):
        try:
            os.remove(raw_path)
        except OSError:
            pass
    else:
        shutil.move(raw_path, final_path)
    return probe_video(final_path)


def find_best_audio_window(clip_path: str, target_len: float, work_dir: str) -> tuple[float, float]:
    """Finds the most active/loudest window of target_len seconds in an imported video."""
    meta = probe_video(clip_path)
    total_dur = meta["duration"] or target_len
    if total_dur <= target_len + 1.5:
        return 0.0, round(total_dur, 2)

    os.makedirs(work_dir, exist_ok=True)
    wav_path = os.path.join(work_dir, f"scan_{uuid.uuid4().hex[:6]}.wav")
    ffmpeg = get_ffmpeg()
    res = _run([ffmpeg, "-y", "-i", clip_path, "-vn", "-ac", "1", "-ar", "16000", wav_path], timeout=120)
    if res.returncode != 0 or not os.path.exists(wav_path):
        return 0.0, round(min(total_dur, target_len), 2)

    try:
        sr, data = wavfile.read(wav_path)
        if data.ndim > 1:
            data = data.mean(axis=1)
        samples = data.astype(np.float32) / 32768.0
        hop_s = 0.5
        hop = int(sr * hop_s)
        n_bins = max(1, len(samples) // hop)
        rms = np.array([
            np.sqrt(np.mean(samples[i * hop:(i + 1) * hop] ** 2) + 1e-9)
            for i in range(n_bins)
        ])
        score = rms + 1.2 * np.abs(np.diff(rms, prepend=rms[0]))
        win_bins = max(1, int(target_len / hop_s))
        if len(score) <= win_bins:
            return 0.0, round(min(total_dur, target_len), 2)
        conv = np.convolve(score, np.ones(win_bins), mode="valid")
        best_idx = int(np.argmax(conv))
        start = round(best_idx * hop_s, 2)
        end = round(min(total_dur, start + target_len), 2)
        return start, end
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def transcribe_range(clip_path: str, start_sec: float, end_sec: float, work_dir: str) -> list[dict]:
    """Transcribes [start_sec, end_sec] and returns subtitles timed relative to 0s of that clip."""
    os.makedirs(work_dir, exist_ok=True)
    ffmpeg = get_ffmpeg()
    wav_path = os.path.join(work_dir, f"sub_{uuid.uuid4().hex[:6]}.wav")
    cmd = [
        ffmpeg, "-y",
        "-ss", f"{max(0.0, start_sec):.2f}",
        "-to", f"{max(start_sec + 0.5, end_sec):.2f}",
        "-i", clip_path,
        "-vn", "-ac", "1", "-ar", "16000", wav_path,
    ]
    _run(cmd, timeout=120)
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


def auto_clip_video(clip_path: str, target_len: float, work_dir: str) -> dict:
    """
    Auto-clipper: picks the best short segment (if video > target_len)
    and auto-generates editable subtitles for it.
    """
    start_sec, end_sec = find_best_audio_window(clip_path, target_len, work_dir)
    subs = transcribe_range(clip_path, start_sec, end_sec, work_dir)
    return {
        "segment": {"start": start_sec, "end": end_sec},
        "subtitles": subs,
    }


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
    return rgba[:, :, [2, 1, 0, 3]]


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
    slot_y = int(round(OUT_H * (float(layer.get("slotY", 0)) / 100.0)))
    slot_h = max(32, int(round(OUT_H * (float(layer.get("slotH", 100)) / 100.0))))
    slot_y = max(0, min(OUT_H - 1, slot_y))
    slot_h = min(OUT_H - slot_y, slot_h)

    zoom = max(0.5, min(5.0, float(layer.get("zoom", 1.0))))
    pan_x = float(layer.get("panX", 0.0)) / 100.0
    pan_y = float(layer.get("panY", 0.0)) / 100.0

    fh, fw = frame.shape[:2]
    base_scale = OUT_W / fw
    draw_w = max(16, int(round(fw * base_scale * zoom)))
    draw_h = max(16, int(round(fh * base_scale * zoom)))

    resized = cv2.resize(frame, (draw_w, draw_h), interpolation=cv2.INTER_LINEAR)
    slot_buf = np.zeros((slot_h, OUT_W, 3), dtype=np.uint8)

    max_shift_x = max(0.0, (draw_w - OUT_W) / 2.0) + OUT_W * 0.25
    max_shift_y = max(0.0, (draw_h - slot_h) / 2.0) + slot_h * 0.25
    dx = int(round((OUT_W - draw_w) / 2.0 + pan_x * max_shift_x))
    dy = int(round((slot_h - draw_h) / 2.0 + pan_y * max_shift_y))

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
        sub_y_pct = float(sub_style.get("yPct", 72))
        sub_color = sub_style.get("color", "#ffffff")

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

                if len(layers) > 1:
                    for layer in layers[1:]:
                        sy = int(round(OUT_H * (float(layer.get("slotY", 0)) / 100.0)))
                        if 2 < sy < OUT_H - 2:
                            cv2.rectangle(canvas, (0, sy - 2), (OUT_W, sy + 2), (255, 255, 255), -1)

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
