# ⚡ YouTube Chat-Spike Auto-Clipper

A simple, focused YouTube-only stream auto-clipper:
1. **High-Pace Chat Spike Detection:** Downloads YouTube Live Chat Replay via `yt-dlp` and finds the 5-second window with the highest messages-per-second spike.
2. **Short Capture:** Downloads only the short clip window (`15s`–`55s`) around that spike.
3. **9:16 Split-Screen Crop:** Main stream content on top + cropped streamer face or avatar corner on bottom (`Auto-Detect` or manual corner).
4. **Clean Subtitles:** Local `faster-whisper` speech-to-text burned cleanly onto the clip.

## Run Locally (`npm`)
```bash
npm install
npm run dev:all    # Starts UI (http://localhost:5173) + Python clipper worker (5050)
```

Run tests & production build:
```bash
npm run build
npm test
```

## Deploy UI to Vercel
Import `https://github.com/IlhamMaulanaCakra/auto-clip` on [Vercel](https://vercel.com/new) (`vercel.json` is pre-configured).  
Host `app.py` (Python `yt-dlp` + `faster-whisper` + `FFmpeg` worker) on Railway, Render, or a VPS, then paste its URL into **Worker Server URL** in the UI.
