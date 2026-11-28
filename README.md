# ⚡ AutoClip Shorts — 1-Click Stream & Video Auto-Clipper

Turn any **YouTube / Twitch / Kick / Stream VOD link** (or local video recording) into a vertical **9:16 YouTube Short** in one click.

## Features
- **1-Click URL & Stream Ingestion (`yt-dlp` + `FFmpeg`):**
  - Automatically checks YouTube **"Most Replayed" heatmaps** or scans audio hype spikes so even long 2-hour gaming streams download & clip only the best ~30s moment.
  - Supports live stream buffer capture and local `.mp4`/`.mkv` uploads.
- **Streamer Facecam OR Reactive PNGtuber Avatar:**
  - **Auto Facecam Crop:** Uses OpenCV face detection to spot corner streamer cams (`TL`, `TR`, `BL`, `BR`) and builds a clean **Split-Screen 9:16 layout** (gameplay on top, zoomed streamer cam on bottom).
  - **Reactive Avatar Mode:** Overlays a built-in gaming PNGtuber avatar (or your own uploaded custom `.png`/`.jpg` avatar) that bounces and glows dynamically in sync with voice volume.
- **Word-by-Word Karaoke Subtitles (`faster-whisper`):**
  - Runs 100% locally offline (no paid API required) and renders bold Shorts-style pop-in captions with active-word highlight pills.
- **Auto Meme & SFX Edits:**
  - **Silence Jump-Cuts:** Automatically trims dead air pauses (`>0.8s`) to keep pacing snappy.
  - **Dynamic Zooms, SFX & Meme Overlays:** Automatically triggers Vine Boom, Whoosh, GTA-style **WASTED** (with grayscale/red tint) & **MISSION PASSED**, and reaction stamps (`BRO WHAT?!`, `NO WAY !!`, `LIVE REACTION`) from spoken keywords and audio peaks—with optional **Gemini API** support for AI-directed meme cues.

## Quick Start
Double-click `run.bat` or run:
```powershell
python app.py
```
Then open **http://127.0.0.1:5050** in your browser.
