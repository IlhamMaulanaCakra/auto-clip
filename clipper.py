"""
Simple YouTube Stream Auto-Clipper:
1. Fetches YouTube Live Chat Replay via yt-dlp and detects the highest chat-pace spike (msgs/sec).
2. Downloads ONLY the short clip window around that spike.
3. Crops 9:16 split-screen: main stream content on top + streamer face/avatar corner on bottom.
4. Generates and burns clean subtitles via local faster-whisper.
"""

import os
import json
import uuid
import shutil
import subprocess
from collections import Counter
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


def parse_live_chat_spike(chat_json_path: str, bin_sec: int = 5) -> Optional[dict]:
    """
    Parses yt-dlp YouTube .live_chat.json (NDJSON) and finds the 5-second window
    with the highest chat velocity (messages per second).
    """
    counts = Counter()
    total_msgs = 0

    with open(chat_json_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            action = obj.get("replayChatItemAction") or {}
            offset_ms = action.get("videoOffsetTimeMsec")
            if offset_ms is None:
                continue
            try:
                sec = float(offset_ms) / 1000.0
            except (TypeError, ValueError):
                continue
            if sec < 0:
                continue
            bucket = int(sec // bin_sec)
            counts[bucket] += 1
            total_msgs += 1

    if not counts:
        return None

    best_bucket, best_count = counts.most_common(1)[0]
    peak_sec = best_bucket * bin_sec + (bin_sec / 2.0)
    return {
        "peak_sec": peak_sec,
        "msgs_in_window": best_count,
        "msgs_per_sec": round(best_count / bin_sec, 1),
        "total_messages": total_msgs,
        "source": "live_chat",
    }


def _yt_dlp_run(args: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    """
    Runs yt-dlp with automatic fallback across YouTube player clients when
    YouTube enforces SABR streaming or returns 'The page needs to be reloaded'.
    """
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


def find_youtube_chat_spike(url: str, work_dir: str, progress: Callable[[str, int], None]) -> dict:
    """
    Fetches YouTube metadata + live chat replay to find the highest chat-pace moment.
    Falls back to YouTube Most Replayed heatmap if the video has no live chat replay.
    """
    progress("Checking YouTube stream info & live chat replay...", 10)
    meta_res = _yt_dlp_run(["--no-warnings", "--dump-single-json", url], timeout=90)
    if meta_res.returncode != 0:
        raise RuntimeError(f"Could not read YouTube URL: {meta_res.stderr[-300:]}")

    info = json.loads(meta_res.stdout)
    title = info.get("title") or "YouTube Stream"
    duration = float(info.get("duration") or 0)
    is_live = bool(info.get("is_live"))
    heatmap = info.get("heatmap") or []

    if is_live:
        return {
            "title": title,
            "duration": duration,
            "is_live": True,
            "peak_sec": 0.0,
            "msgs_per_sec": 0.0,
            "source": "live_stream",
        }

    # Try downloading YouTube Live Chat Replay
    progress("Downloading YouTube live chat replay to detect chat spikes...", 20)
    chat_tmpl = os.path.join(work_dir, "chat")
    _yt_dlp_run(
        [
            "--skip-download",
            "--write-subs", "--sub-langs", "live_chat",
            "-o", chat_tmpl, url,
        ],
        timeout=120,
    )

    chat_files = [
        os.path.join(work_dir, fn)
        for fn in os.listdir(work_dir)
        if fn.endswith(".live_chat.json")
    ]
    if chat_files:
        spike = parse_live_chat_spike(chat_files[0], bin_sec=5)
        if spike:
            spike["title"] = title
            spike["duration"] = duration
            spike["is_live"] = False
            return spike

    # Fallback: YouTube Most Replayed heatmap if live chat wasn't saved
    if heatmap:
        best_pt = max(heatmap, key=lambda h: float(h.get("value", 0)))
        peak = 0.5 * (float(best_pt.get("start_time", 0)) + float(best_pt.get("end_time", 0)))
        return {
            "title": title,
            "duration": duration,
            "is_live": False,
            "peak_sec": peak,
            "msgs_per_sec": 0.0,
            "source": "heatmap_fallback",
        }

    return {
        "title": title,
        "duration": duration,
        "is_live": False,
        "peak_sec": min(10.0, duration * 0.25) if duration else 0.0,
        "msgs_per_sec": 0.0,
        "source": "start_fallback",
    }


def download_clip_slice(url: str, start_sec: float, duration_sec: float, is_live: bool, work_dir: str) -> str:
    ffmpeg = get_ffmpeg()
    out_mp4 = os.path.join(work_dir, "clip_src.mp4")

    if is_live:
        args = [
            "--ffmpeg-location", ffmpeg,
            "-f", "best[height<=720]/best",
            "--downloader", "ffmpeg",
            "--downloader-args", f"ffmpeg_i:-t {int(duration_sec)}",
            "-o", out_mp4, url,
        ]
    else:
        end_sec = start_sec + duration_sec
        args = [
            "--ffmpeg-location", ffmpeg,
            "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
            "--merge-output-format", "mp4",
            "--download-sections", f"*{start_sec:.1f}-{end_sec:.1f}",
            "--force-keyframes-at-cuts",
            "-o", out_mp4, url,
        ]

    res = _yt_dlp_run(args, timeout=240)
    if not os.path.exists(out_mp4):
        cands = [
            os.path.join(work_dir, f)
            for f in os.listdir(work_dir)
            if f.startswith("clip_src") and f.endswith((".mp4", ".mkv", ".webm"))
        ]
        if cands:
            return cands[0]
        raise RuntimeError(f"Failed to download YouTube clip: {res.stderr[-350:]}")
    return out_mp4


def detect_face_or_avatar_box(video_path: str, cam_corner: str) -> tuple[int, int, int, int, str]:
    """
    Returns (x1, y1, x2, y2, corner_code) for the streamer's face or avatar box.
    """
    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)

    box_w = int(w * 0.28)
    box_h = min(h // 2, max(120, int(box_w * (460 / 720))))

    corners = {
        "tl": (0, 0, box_w, box_h, "tl"),
        "tr": (w - box_w, 0, w, box_h, "tr"),
        "bl": (0, h - box_h, box_w, h, "bl"),
        "br": (w - box_w, h - box_h, w, h, "br"),
    }
    if cam_corner in corners:
        cap.release()
        return corners[cam_corner]

    # Auto-detect streamer face corner via OpenCV Haar cascade
    detector = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 90)
    hits = {"tl": [], "tr": [], "bl": [], "br": []}

    for i in range(8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * total_frames / 8))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        for (fx, fy, fw, fh) in detector.detectMultiScale(gray, 1.15, 5, minSize=(36, 36)):
            if fw > w * 0.25:
                continue
            cx, cy = fx + fw / 2, fy + fh / 2
            if cx < w * 0.36 and cy < h * 0.45:
                hits["tl"].append((cx, cy, fw))
            elif cx > w * 0.64 and cy < h * 0.45:
                hits["tr"].append((cx, cy, fw))
            elif cx < w * 0.36 and cy > h * 0.52:
                hits["bl"].append((cx, cy, fw))
            elif cx > w * 0.64 and cy > h * 0.52:
                hits["br"].append((cx, cy, fw))

    cap.release()
    best = max(hits, key=lambda k: len(hits[k]))
    if len(hits[best]) >= 2:
        med_cx = float(np.median([p[0] for p in hits[best]]))
        med_cy = float(np.median([p[1] for p in hits[best]]))
        med_fw = float(np.median([p[2] for p in hits[best]]))
        bw = int(np.clip(med_fw * 3.2, w * 0.22, w * 0.35))
        bh = int(bw * (460 / 720))
        x1 = int(np.clip(med_cx - bw / 2, 0, w - bw))
        y1 = int(np.clip(med_cy - bh * 0.45, 0, h - bh))
        return (x1, y1, x1 + bw, y1 + bh, best)

    # Default to bottom-right (most common VTuber avatar / streamer cam position)
    return corners["br"]


def transcribe_subtitles(video_path: str, work_dir: str) -> list[dict]:
    ffmpeg = get_ffmpeg()
    wav_path = os.path.join(work_dir, "audio.wav")
    _run([ffmpeg, "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", wav_path])
    if not os.path.exists(wav_path):
        return []

    model = get_whisper()
    segments, _ = model.transcribe(wav_path, vad_filter=True)
    subs = []
    for seg in segments:
        txt = (seg.text or "").strip()
        if txt:
            subs.append({"start": float(seg.start), "end": float(seg.end), "text": txt})
    return subs


def render_subtitle_bar(text: str) -> np.ndarray:
    cw, ch = OUT_W, 170
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _load_font(40)

    # Wrap cleanly to max 2 lines
    words = text.split()
    lines = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if d.textbbox((0, 0), cand, font=font)[2] <= cw - 60:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    line_h = 54
    start_y = (ch - line_h * len(lines)) // 2
    for i, line in enumerate(lines):
        bbox = d.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = (cw - tw) // 2
        y = start_y + i * line_h
        d.text((x, y), line, font=font, fill=(255, 255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))

    rgba = np.array(img, dtype=np.uint8)
    return rgba[:, :, [2, 1, 0, 3]]  # BGRA


def blend_overlay(canvas: np.ndarray, bgra: np.ndarray, y: int):
    oh, ow = bgra.shape[:2]
    y1, y2 = max(0, y), min(canvas.shape[0], y + oh)
    sub = bgra[y1 - y:y2 - y, :ow]
    alpha = sub[:, :, 3:4].astype(np.float32) / 255.0
    roi = canvas[y1:y2, :ow].astype(np.float32)
    canvas[y1:y2, :ow] = (roi * (1.0 - alpha) + sub[:, :, :3].astype(np.float32) * alpha).astype(np.uint8)


def crop_center(frame: np.ndarray, tw: int, th: int, bias_x: float = 0.5) -> np.ndarray:
    fh, fw = frame.shape[:2]
    target_ratio = tw / th
    if fw / fh > target_ratio:
        ch, cw = fh, int(fh * target_ratio)
    else:
        cw, ch = fw, int(fw / target_ratio)
    x1 = int(np.clip(fw * bias_x - cw / 2, 0, fw - cw))
    y1 = (fh - ch) // 2
    return cv2.resize(frame[y1:y1 + ch, x1:x1 + cw], (tw, th), interpolation=cv2.INTER_LINEAR)


def clip_youtube_chat_spike(
    url: str,
    clip_duration: int = 30,
    cam_corner: str = "auto",
    base_dir: str = ".",
    output_dir: str = "outputs",
    progress_cb: Optional[Callable[[str, int], None]] = None,
) -> dict:
    def report(msg: str, pct: int):
        if progress_cb:
            progress_cb(msg, pct)

    if "youtube.com" not in url and "youtu.be" not in url:
        raise ValueError("Please enter a valid YouTube stream or video URL.")

    job_id = uuid.uuid4().hex[:8]
    work_dir = os.path.join(base_dir, "temp", job_id)
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    try:
        # 1. Detect highest chat-pace spike
        spike = find_youtube_chat_spike(url, work_dir, report)
        clip_len = max(10, min(58, int(clip_duration)))
        start_sec = max(0.0, spike["peak_sec"] - min(10.0, clip_len * 0.35))
        if spike["duration"] > 0:
            start_sec = min(start_sec, max(0.0, spike["duration"] - clip_len))

        ts_label = f"{int(spike['peak_sec'] // 60)}:{int(spike['peak_sec'] % 60):02d}"
        if spike["source"] == "live_chat":
            report(f"Chat spike found at {ts_label} ({spike['msgs_per_sec']} msgs/sec)! Downloading clip...", 35)
        else:
            report(f"Downloading {clip_len}s clip around {ts_label}...", 35)

        # 2. Download short slice around the spike
        src_mp4 = download_clip_slice(url, start_sec, clip_len, spike["is_live"], work_dir)

        # 3. Transcribe clean subtitles
        report("Generating subtitles (local Whisper)...", 55)
        subs = transcribe_subtitles(src_mp4, work_dir)
        sub_overlays = [render_subtitle_bar(s["text"]) for s in subs]

        # 4. Detect streamer face/avatar box
        report("Cropping 9:16 layout (content + streamer face/avatar)...", 70)
        x1, y1, x2, y2, corner_used = detect_face_or_avatar_box(src_mp4, cam_corner)

        # 5. Render 9:16 Short via FFmpeg
        safe_name = "".join(c if c.isalnum() else "_" for c in spike["title"])[:28].strip("_") or "yt_short"
        out_filename = f"{safe_name}_{job_id}.mp4"
        out_path = os.path.join(output_dir, out_filename)

        ffmpeg = get_ffmpeg()
        ff_log = os.path.join(work_dir, "ffmpeg.log")
        enc_cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{OUT_W}x{OUT_H}", "-r", str(OUT_FPS), "-i", "-",
            "-i", src_mp4,
            "-map", "0:v:0", "-map", "1:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-shortest", "-movflags", "+faststart",
            out_path,
        ]

        cap = cv2.VideoCapture(src_mp4)
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        src_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or (clip_len * src_fps))
        actual_dur = min(float(clip_len), src_frames / max(1.0, src_fps))
        total_out = max(1, int(actual_dur * OUT_FPS))

        bias_x = 0.56 if corner_used in ("tl", "bl") else 0.44
        with open(ff_log, "wb") as log_f:
            proc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
            last_idx = -1
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)

            for i in range(total_out):
                t = i / OUT_FPS
                want_idx = int(t * src_fps)
                while last_idx < want_idx:
                    ok, frm = cap.read()
                    last_idx += 1
                    if ok and frm is not None:
                        frame = frm
                    else:
                        break

                canvas = np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8)
                canvas[:820, :] = crop_center(frame, OUT_W, 820, bias_x=bias_x)
                canvas[820:, :] = cv2.resize(frame[y1:y2, x1:x2], (OUT_W, 460), interpolation=cv2.INTER_LINEAR)
                cv2.rectangle(canvas, (0, 818), (OUT_W, 822), (255, 255, 255), -1)

                # Burn active subtitle cleanly
                for idx, s in enumerate(subs):
                    if s["start"] <= t <= s["end"]:
                        blend_overlay(canvas, sub_overlays[idx], 680)
                        break

                proc.stdin.write(canvas.tobytes())
                if i % 60 == 0:
                    report(f"Encoding Short ({int(100 * i / total_out)}%)...", 72 + int(25 * i / total_out))

            cap.release()
            proc.stdin.close()
            proc.wait()

        if proc.returncode != 0 or not os.path.exists(out_path):
            err = open(ff_log, "r", encoding="utf-8", errors="replace").read()[-350:]
            raise RuntimeError(f"FFmpeg encode error: {err}")

        report("Done! Your YouTube Short is ready.", 100)
        return {
            "filename": out_filename,
            "title": spike["title"],
            "duration": round(actual_dur, 1),
            "spike_time": ts_label,
            "msgs_per_sec": spike["msgs_per_sec"],
            "detection_source": spike["source"],
            "cam_corner": corner_used.upper(),
            "subtitles_count": len(subs),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
