# ✂️ VOD Clip Editor — Timestamp Fetcher & 9:16 Shorts Editor

A 2-phase web video editor for turning any VOD link into a vertical 9:16 Short:

### Phase 1 — Fetch Exact Timestamp Slice
- Paste a YouTube / Twitch / VOD URL → inspect title & total duration.
- Enter the **Start Timestamp** (`mm:ss` or `hh:mm:ss`) and **Clip Length**, then pull only that portion into the editor (or upload a local video directly).

### Phase 2 — Interactive 9:16 Video Editor
- **Whole Screen + Duplicate / Split Layers:** Starts showing the whole 16:9 frame; duplicate/split into multiple independent layers (e.g. top content + bottom facecam/avatar) with per-layer **Zoom**, **Pan X/Y** (sliders or click-and-drag on canvas), and **Vertical Slot Height**.
- **Timeline Cut & Merge:** Scrub & play, **Cut / Split at Playhead**, remove unwanted parts, duplicate or reorder segments—remaining segments merge cleanly on export.
- **Auto-Generate & Edit Subtitles:** One-click local `faster-whisper` transcription with full inline editing (start/end time, text, add/delete lines, font size, vertical position, color).
- **1-Click MP4 Export:** Renders your exact canvas layers, cut/merged segments, and edited subtitles via FFmpeg.

## Run Locally (`npm`)
```bash
npm install
npm run dev:all    # Starts UI (http://localhost:5173) + Python editor worker (5050)
```

Run build & automated tests:
```bash
npm run build
npm test
```
