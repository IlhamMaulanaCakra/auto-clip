import os
import uuid
import threading
from flask import Flask, request, jsonify, send_from_directory
from editor_engine import (
    inspect_vod,
    fetch_vod_slice,
    transcribe_clip,
    export_edited_short,
    parse_timestamp,
    probe_video,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CLIPS_DIR = os.path.join(BASE_DIR, "clips")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
TEMP_DIR = os.path.join(BASE_DIR, "temp")

for d in (CLIPS_DIR, OUTPUT_DIR, TEMP_DIR):
    os.makedirs(d, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024

JOBS: dict[str, dict] = {}


@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/api/health")
def health():
    return jsonify({"ok": True, "runtime": "python-worker"})


@app.route("/api/inspect", methods=["POST"])
def api_inspect():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Please enter a VOD URL."}), 400
    try:
        return jsonify(inspect_vod(url))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/fetch", methods=["POST"])
def api_fetch():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Missing VOD URL."}), 400
    try:
        start_sec = parse_timestamp(data.get("start", 0))
        length_sec = float(data.get("length", 30))
        clip = fetch_vod_slice(url, start_sec, length_sec, CLIPS_DIR)
        return jsonify(clip)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/upload", methods=["POST"])
def api_upload():
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "No video file uploaded."}), 400
    clip_id = uuid.uuid4().hex[:8]
    ext = os.path.splitext(f.filename)[1] or ".mp4"
    filename = f"clip_{clip_id}{ext}"
    path = os.path.join(CLIPS_DIR, filename)
    f.save(path)
    meta = probe_video(path)
    return jsonify({"clip_id": clip_id, "filename": filename, **meta})


@app.route("/api/transcribe", methods=["POST"])
def api_transcribe():
    data = request.get_json(silent=True) or {}
    filename = os.path.basename(data.get("filename") or "")
    clip_path = os.path.join(CLIPS_DIR, filename)
    if not filename or not os.path.exists(clip_path):
        return jsonify({"error": "Clip file not found."}), 404
    try:
        subs = transcribe_clip(clip_path, TEMP_DIR)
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
        return jsonify({"error": "Clip file not found."}), 404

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
    print("VOD Clip Editor backend running at http://127.0.0.1:5050")
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
