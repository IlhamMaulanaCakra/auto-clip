import os
import time
import uuid
import threading
from flask import Flask, render_template, request, jsonify, send_from_directory

from assets_gen import ensure_all_assets
from clipper import ClipConfig, generate_short

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)
ensure_all_assets(BASE_DIR)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024  # 1 GB max local upload


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@app.route("/api/health")
def health():
    return jsonify({"ok": True, "runtime": "python-worker", "yt_dlp": True, "whisper": True})

JOBS: dict[str, dict] = {}


def parse_timestamp(val: str):
    val = (val or "").strip()
    if not val:
        return None
    if ":" in val:
        parts = [float(p) for p in val.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return float(val)


def _worker(job_id: str, cfg: ClipConfig):
    def on_progress(msg: str, pct: int):
        JOBS[job_id]["message"] = msg
        JOBS[job_id]["progress"] = pct

    try:
        JOBS[job_id]["status"] = "running"
        result = generate_short(cfg, BASE_DIR, OUTPUT_DIR, progress_cb=on_progress)
        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["progress"] = 100
        JOBS[job_id]["message"] = "Short ready!"
        JOBS[job_id]["result"] = result
    except Exception as exc:
        JOBS[job_id]["status"] = "error"
        JOBS[job_id]["message"] = str(exc)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/assets/<path:subpath>")
def serve_assets(subpath: str):
    return send_from_directory(os.path.join(BASE_DIR, "assets"), subpath)


@app.route("/outputs/<path:filename>")
def serve_output(filename: str):
    as_dl = request.args.get("download") == "1"
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=as_dl)


@app.route("/api/clips")
def list_clips():
    files = []
    for f in os.listdir(OUTPUT_DIR):
        if f.endswith(".mp4"):
            fp = os.path.join(OUTPUT_DIR, f)
            files.append({
                "filename": f,
                "url": f"/outputs/{f}",
                "mtime": os.path.getmtime(fp),
                "size_mb": round(os.path.getsize(fp) / (1024 * 1024), 2),
            })
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return jsonify(files[:12])


@app.route("/api/clip", methods=["POST"])
def start_clip():
    url = request.form.get("url", "").strip()
    local_vid_path = ""
    custom_avatar_path = ""

    if "video_file" in request.files:
        vf = request.files["video_file"]
        if vf and vf.filename:
            ext = os.path.splitext(vf.filename)[1] or ".mp4"
            local_vid_path = os.path.join(UPLOAD_DIR, f"vid_{uuid.uuid4().hex[:8]}{ext}")
            vf.save(local_vid_path)

    if "avatar_file" in request.files:
        af = request.files["avatar_file"]
        if af and af.filename:
            ext = os.path.splitext(af.filename)[1] or ".png"
            custom_avatar_path = os.path.join(UPLOAD_DIR, f"av_{uuid.uuid4().hex[:8]}{ext}")
            af.save(custom_avatar_path)

    if not url and not local_vid_path:
        return jsonify({"error": "Paste a YouTube/Twitch/video link or upload a video file first."}), 400

    try:
        start_override = parse_timestamp(request.form.get("start_time", ""))
    except ValueError:
        return jsonify({"error": "Invalid start time format. Use seconds (e.g. 95) or mm:ss (e.g. 01:35)."}), 400

    cfg = ClipConfig(
        url=url,
        local_video_path=local_vid_path,
        clip_duration=int(request.form.get("clip_duration", 32)),
        start_override=start_override,
        face_mode=request.form.get("face_mode", "auto"),
        gameplay_fit=request.form.get("gameplay_fit", "crop"),
        custom_avatar_path=custom_avatar_path,
        edit_intensity=request.form.get("edit_intensity", "balanced"),
        jump_cuts=(request.form.get("jump_cuts", "true").lower() == "true"),
        whisper_model=request.form.get("whisper_model", "base"),
        gemini_api_key=request.form.get("gemini_api_key", "").strip(),
    )

    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {
        "id": job_id,
        "status": "queued",
        "progress": 2,
        "message": "Starting auto-clipper pipeline...",
        "created_at": time.time(),
    }

    t = threading.Thread(target=_worker, args=(job_id, cfg), daemon=True)
    t.start()
    return jsonify({"job_id": job_id})


@app.route("/api/job/<job_id>")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


if __name__ == "__main__":
    print("Short Auto-Clipper running at http://127.0.0.1:5050")
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
