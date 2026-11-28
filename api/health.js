export default function handler(req, res) {
  res.status(200).json({
    ok: true,
    runtime: 'vercel-serverless',
    service: 'auto-clip-shorts',
    browserStudioReady: true,
    note: 'Browser Studio runs 100% client-side on Vercel. Connect an optional Python worker URL for direct YouTube/Twitch yt-dlp downloads.',
  });
}
