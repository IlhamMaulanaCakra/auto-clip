import os
import uuid
import threading
from flask import Flask, request, jsonify, send_from_directory
from clipper import clip_youtube_chat_spike

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

app = Flask(__name__)
JOBS: dict[str, dict] = {}


@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


def _run_job(job_id: str, url: str, duration: int, cam_corner: str):
    def on_progress(msg: str, pct: int):
        JOBS[job_id]["message"] = msg
        JOBS[job_id]["progress"] = pct

    try:
        JOBS[job_id]["status"] = "running"
        result = clip_youtube_chat_spike(
            url=url,
            clip_duration=duration,
            cam_corner=cam_corner,
            base_dir=BASE_DIR,
            output_dir=OUTPUT_DIR,
            progress_cb=on_progress,
        )
        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["progress"] = 100
        JOBS[job_id]["message"] = "Short ready!"
        JOBS[job_id]["result"] = result
    except Exception as exc:
        JOBS[job_id]["status"] = "error"
        JOBS[job_id]["message"] = str(exc)


@app.route("/api/health")
def health():
    return jsonify({"ok": True, "runtime": "python-worker"})


@app.route("/api/clip", methods=["POST"])
def start_clip():
    data = request.get_json(silent=True) or request.form
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Please paste a YouTube stream URL."}), 400

    duration = int(data.get("duration") or 30)
    cam_corner = (data.get("cam_corner") or "auto").strip().lower()

    job_id = uuid.uuid4().hex[:8]
    JOBS[job_id] = {"id": job_id, "status": "queued", "progress": 2, "message": "Starting..."}
    threading.Thread(target=_run_job, args=(job_id, url, duration, cam_corner), daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/job/<job_id>")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/outputs/<path:filename>")
def serve_output(filename: str):
    dl = request.args.get("download") == "1"
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=dl)


if __name__ == "__main__":
    print("YouTube Chat-Spike Clipper worker running at http://127.0.0.1:5050")
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
