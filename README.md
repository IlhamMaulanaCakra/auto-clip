# ⚡ AutoClip Shorts — 1-Click YouTube Shorts Auto-Clipper (Vercel Ready)

Turn any **gameplay clip, stream recording, or YouTube/Twitch VOD link** into a vertical **9:16 YouTube Short** with streamer facecam/reactive avatar, karaoke captions, SFX, and meme edits.

## Local Quick Start (`npm`)

```bash
npm install
npm run dev        # Frontend + Browser Studio at http://localhost:5173
npm run build      # Production build (dist/)
npm test           # Run local smoke tests
```

To also enable direct **YouTube / Twitch / Kick URL** auto-clipping locally (with `yt-dlp` + `faster-whisper` + `FFmpeg`):
```bash
npm run dev:all    # Runs Vite UI (5173) + Python Worker (5050) together
```

## Deploy to Vercel
1. Import `https://github.com/IlhamMaulanaCakra/auto-clip` in [Vercel](https://vercel.com/new).
2. Vercel auto-detects `vercel.json` (`npm run build` → `dist/`, plus `/api/health`).
3. **Browser Studio Mode** works 100% client-side on Vercel out of the box (upload any video or use the built-in GTA Demo Clip, with reactive avatar/facecam, karaoke subtitles, Vine Boom / GTA WASTED / Mission Passed SFX & meme overlays, and downloadable 9:16 video export).
4. Optional: Host `app.py` (Python `yt-dlp` + `faster-whisper` worker) on Railway/Render/VPS and paste its URL in the **Stream / YouTube Link** tab to clip live links from your Vercel site.
