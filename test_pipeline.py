"""
Smoke-test script: synthesizes a short 6-second 16:9 test gameplay clip with spoken-like audio
and runs generate_short() end-to-end to verify FFmpeg, OpenCV, assets, Whisper, and MP4 output.
"""

import os
import cv2
import subprocess
import numpy as np
from scipy.io import wavfile

from assets_gen import ensure_all_assets
from clipper import ClipConfig, generate_short, get_ffmpeg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def make_synthetic_input(out_mp4: str):
    ffmpeg = get_ffmpeg()
    tmp_wav = os.path.join(BASE_DIR, "temp_test_in.wav")
    sr = 44100
    dur = 6.0
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    # Bursting voice-like harmonic pulses so reactive avatar bounces & audio peaks fire
    bursts = ((np.sin(2 * np.pi * 1.4 * t) > 0.1)).astype(np.float32)
    sig = (0.4 * np.sin(2 * np.pi * 210 * t) + 0.25 * np.sin(2 * np.pi * 420 * t)) * bursts
    wavfile.write(tmp_wav, sr, (sig * 24000).astype(np.int16))

    w, h, fps = 1280, 720, 30
    cmd = [
        ffmpeg, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-i", tmp_wav,
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", out_mp4,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for i in range(int(dur * fps)):
        frm = np.zeros((h, w, 3), dtype=np.uint8)
        frm[:, :] = (40, 28, 18)
        cx = int(200 + (w - 400) * (i / (dur * fps)))
        cv2.circle(frm, (cx, h // 2), 90, (0, 180, 255), -1)
        cv2.putText(frm, f"GTA STREAM TEST FRAME {i}", (360, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
        proc.stdin.write(frm.tobytes())
    proc.stdin.close()
    proc.wait()
    if os.path.exists(tmp_wav):
        os.remove(tmp_wav)


if __name__ == "__main__":
    ensure_all_assets(BASE_DIR)
    sample_in = os.path.join(BASE_DIR, "uploads", "smoke_test_source.mp4")
    os.makedirs(os.path.dirname(sample_in), exist_ok=True)
    make_synthetic_input(sample_in)

    cfg = ClipConfig(
        local_video_path=sample_in,
        clip_duration=15,
        face_mode="avatar",
        edit_intensity="balanced",
        whisper_model="tiny",
    )
    res = generate_short(
        cfg,
        BASE_DIR,
        os.path.join(BASE_DIR, "outputs"),
        progress_cb=lambda m, p: print(f"[{p}%] {m}"),
    )
    print("SMOKE TEST PASSED:", res)
    if os.path.exists(sample_in):
        os.remove(sample_in)
    if os.path.exists(res["output_path"]):
        os.remove(res["output_path"])
