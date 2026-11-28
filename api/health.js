export default function handler(req, res) {
  res.status(200).json({
    ok: true,
    runtime: 'vercel-serverless',
    service: 'yt-chat-spike-clipper',
  });
}
