# ✂️ ClipForge — Local Video Editor & Auto-Subtitle Clipper

A 100% local-import web video editor for creating vertical **9:16 Shorts** with automatic highlight & subtitle generation that you can freely edit afterward (zero YouTube/URL scraping dependencies).

## Features
- **Local Video Import Only:** Drag & drop any `.mp4`, `.mkv`, `.mov`, or `.webm` file directly from your PC.
- **Auto-Clip + Editable Subtitles:** Optionally auto-selects the most active highlight window on import and generates editable subtitles via local `faster-whisper` (edit text, timing, font size, vertical position, color, add/delete lines).
- **Whole Screen → Duplicate / Split & Zoom Layers:** Starts with the full 16:9 video visible; duplicate/split into multiple layers with independent **Zoom**, **Pan X/Y** (sliders or drag directly on canvas), and **Vertical Slot Height**.
- **Timeline Cut & Merge:** Scrub, play, **Cut / Split at Playhead**, delete, duplicate, or reorder segments — auto-merged cleanly on export.
- **MP4 Export:** Renders your exact edits via FFmpeg (`H.264 + AAC`).

## Run Locally (`npm`)
```bash
npm install
npm run dev:all    # Starts UI (http://localhost:5173) + Python backend (5050)
```

Build & test:
```bash
npm run build
npm test
```
