import os
import uuid
import threading
from flask import Flask, request, jsonify, send_from_directory
from editor_engine import (
    normalize_imported_video,
    auto_clip_video,
    transcribe_range,
    export_edited_short,
    probe_video,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CLIPS_DIR = os.path.join(BASE_DIR, "clips")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
TEMP_DIR = os.path.join(BASE_DIR, "temp")

for d in (CLIPS_DIR, OUTPUT_DIR, TEMP_DIR):
    os.makedirs(d, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = None  # Allow large local video files

JOBS: dict[str, dict] = {}


@app.before_request
def handle_preflight():
    if request.method == "OPTIONS":
        resp = app.make_response(("", 204))
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp


@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/api/health")
def health():
    return jsonify({"ok": True, "runtime": "python-worker"})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "No video file selected."}), 400
    clip_id = uuid.uuid4().hex[:8]
    ext = os.path.splitext(f.filename)[1] or ".mp4"
    raw_path = os.path.join(TEMP_DIR, f"raw_{clip_id}{ext}")
    final_name = f"clip_{clip_id}.mp4"
    final_path = os.path.join(CLIPS_DIR, final_name)
    f.save(raw_path)
    meta = normalize_imported_video(raw_path, final_path)
    return jsonify({"clip_id": clip_id, "filename": final_name, **meta})


@app.route("/api/autoclip", methods=["POST"])
def api_autoclip():
    data = request.get_json(silent=True) or {}
    filename = os.path.basename(data.get("filename") or "")
    clip_path = os.path.join(CLIPS_DIR, filename)
    if not filename or not os.path.exists(clip_path):
        return jsonify({"error": "Imported video not found."}), 404
    target_len = float(data.get("length", 30))
    try:
        res = auto_clip_video(clip_path, target_len, TEMP_DIR)
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/transcribe", methods=["POST"])
def api_transcribe():
    data = request.get_json(silent=True) or {}
    filename = os.path.basename(data.get("filename") or "")
    clip_path = os.path.join(CLIPS_DIR, filename)
    if not filename or not os.path.exists(clip_path):
        return jsonify({"error": "Imported video not found."}), 404
    meta = probe_video(clip_path)
    start_sec = float(data.get("start", 0))
    end_sec = float(data.get("end", meta["duration"] or 30))
    try:
        subs = transcribe_range(clip_path, start_sec, end_sec, TEMP_DIR)
        return jsonify({"subtitles": subs})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


def _export_worker(job_id: str, clip_path: str, project: dict):
    def on_progress(msg: str, pct: int):
        JOBS[job_id]["message"] = msg
        JOBS[job_id]["progress"] = pct

    try:
        JOBS[job_id]["status"] = "running"
        result = export_edited_short(clip_path, project, BASE_DIR, OUTPUT_DIR, progress_cb=on_progress)
        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["progress"] = 100
        JOBS[job_id]["message"] = "Export ready!"
        JOBS[job_id]["result"] = result
    except Exception as exc:
        JOBS[job_id]["status"] = "error"
        JOBS[job_id]["message"] = str(exc)


@app.route("/api/export", methods=["POST"])
def api_export():
    data = request.get_json(silent=True) or {}
    filename = os.path.basename(data.get("filename") or "")
    clip_path = os.path.join(CLIPS_DIR, filename)
    if not filename or not os.path.exists(clip_path):
        return jsonify({"error": "Imported video not found."}), 404

    job_id = uuid.uuid4().hex[:8]
    JOBS[job_id] = {"id": job_id, "status": "queued", "progress": 2, "message": "Starting export..."}
    threading.Thread(target=_export_worker, args=(job_id, clip_path, data), daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/job/<job_id>")
def api_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/clips/<path:filename>")
def serve_clip(filename: str):
    return send_from_directory(CLIPS_DIR, filename)


@app.route("/outputs/<path:filename>")
def serve_output(filename: str):
    dl = request.args.get("download") == "1"
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=dl)


if __name__ == "__main__":
    print("Local Video Clip Editor backend running at http://127.0.0.1:5050")
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
