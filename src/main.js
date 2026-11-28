import './style.css';
import { renderShortInBrowser } from './browserStudio.js';

let activeMode = 'browser';
let useDemoClip = true;

const durSlider = document.getElementById('clipDuration');
const durLabel = document.getElementById('durLabel');
durSlider.addEventListener('input', () => (durLabel.textContent = durSlider.value));

const avatarFileInput = document.getElementById('avatarFile');
const avatarPreview = document.getElementById('avatarPreview');
avatarFileInput.addEventListener('change', (e) => {
  if (e.target.files?.[0]) {
    avatarPreview.src = URL.createObjectURL(e.target.files[0]);
  }
});

const browserVideoFile = document.getElementById('browserVideoFile');
const demoBtn = document.getElementById('demoBtn');
browserVideoFile.addEventListener('change', () => {
  if (browserVideoFile.files?.[0]) {
    useDemoClip = false;
    demoBtn.textContent = '✨ Switch Back to Demo Clip';
  }
});
demoBtn.addEventListener('click', () => {
  useDemoClip = true;
  browserVideoFile.value = '';
  demoBtn.textContent = '✅ Demo Sample Clip Selected';
});

// Mode switching
document.querySelectorAll('.tab-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    activeMode = btn.dataset.mode;
    document.getElementById('browserInputs').style.display = activeMode === 'browser' ? 'block' : 'none';
    document.getElementById('workerInputs').style.display = activeMode === 'worker' ? 'block' : 'none';
  });
});

// Detect if local Python worker is alive (only on localhost dev)
(async function probeWorker() {
  const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname);
  if (!isLocal) return;
  try {
    const res = await fetch('/worker-api/api/health');
    const ct = res.headers.get('content-type') || '';
    if (res.ok && ct.includes('application/json')) {
      const data = await res.json();
      if (data.ok && data.runtime === 'python-worker') {
        document.getElementById('enginePill').textContent = '⚡ Local Python Worker + Browser Studio Connected';
      }
    }
  } catch (_) {}
})();

function setProgress(msg, pct) {
  const wrap = document.getElementById('progressWrap');
  wrap.style.display = 'block';
  document.getElementById('statusMsg').textContent = msg;
  document.getElementById('statusPct').textContent = `${pct}%`;
  document.getElementById('progressFill').style.width = `${pct}%`;
}

function showResult(videoUrl, stats, downloadName) {
  const liveCanvas = document.getElementById('liveCanvas');
  const vid = document.getElementById('previewVideo');
  const ph = document.getElementById('placeholder');
  const dl = document.getElementById('downloadBtn');
  const badges = document.getElementById('statsBadges');

  liveCanvas.style.display = 'none';
  ph.style.display = 'none';
  vid.style.display = 'block';
  vid.src = videoUrl;
  vid.play().catch(() => {});

  dl.style.display = 'block';
  dl.href = videoUrl;
  dl.download = downloadName;

  badges.style.display = 'flex';
  badges.innerHTML = `
    <span class="stat-chip">⏱️ ${stats.duration}s</span>
    <span class="stat-chip">🖼️ ${stats.layoutUsed}</span>
    <span class="stat-chip">💬 ${stats.wordsCount} words</span>
    <span class="stat-chip">💥 ${stats.editsApplied} SFX/Memes</span>
  `;
}

document.getElementById('clipForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = document.getElementById('submitBtn');
  const errBox = document.getElementById('errorBox');
  errBox.style.display = 'none';
  btn.disabled = true;

  try {
    if (activeMode === 'browser') {
      const liveCanvas = document.getElementById('liveCanvas');
      document.getElementById('placeholder').style.display = 'none';
      document.getElementById('previewVideo').style.display = 'none';
      liveCanvas.style.display = 'block';

      const result = await renderShortInBrowser({
        videoFile: browserVideoFile.files?.[0] || null,
        useDemo: useDemoClip || !browserVideoFile.files?.[0],
        avatarFile: avatarFileInput.files?.[0] || null,
        faceMode: document.getElementById('faceMode').value,
        gameplayFit: document.getElementById('gameplayFit').value,
        durationSec: Number(durSlider.value),
        editIntensity: document.getElementById('editIntensity').value,
        captionScript: document.getElementById('captionScript').value,
        canvas: liveCanvas,
        onProgress: setProgress,
      });

      showResult(result.blobUrl, result, 'autoclip_short.webm');
    } else {
      const base = (document.getElementById('workerUrlInput').value || '/worker-api').replace(/\/+$/, '');
      const url = document.getElementById('urlInput').value.trim();
      if (!url) throw new Error('Please paste a YouTube, Twitch, or Stream URL first.');

      const fd = new FormData();
      fd.set('url', url);
      fd.set('clip_duration', durSlider.value);
      fd.set('face_mode', document.getElementById('faceMode').value);
      fd.set('gameplay_fit', document.getElementById('gameplayFit').value);
      fd.set('edit_intensity', document.getElementById('editIntensity').value);
      fd.set('jump_cuts', document.getElementById('jumpCuts').checked ? 'true' : 'false');
      if (avatarFileInput.files?.[0]) fd.set('avatar_file', avatarFileInput.files[0]);

      setProgress('Sending URL to Python yt-dlp / Whisper worker...', 5);
      const res = await fetch(`${base}/api/clip`, { method: 'POST', body: fd });
      const ct = res.headers.get('content-type') || '';
      if (!ct.includes('application/json')) {
        throw new Error(
          'Python worker not reachable at that URL. Run "npm run dev:all" locally or host app.py and paste its URL.'
        );
      }
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Worker request failed. Start local worker via "npm run dev:all".');

      await new Promise((resolve, reject) => {
        const timer = setInterval(async () => {
          try {
            const jRes = await fetch(`${base}/api/job/${data.job_id}`);
            const job = await jRes.json();
            setProgress(job.message || 'Processing...', job.progress || 10);
            if (job.status === 'done') {
              clearInterval(timer);
              showResult(
                `${base}/outputs/${job.result.filename}`,
                {
                  duration: job.result.duration,
                  layoutUsed: job.result.layout_used,
                  wordsCount: job.result.words_count,
                  editsApplied: job.result.edits_applied,
                },
                job.result.filename
              );
              resolve();
            } else if (job.status === 'error') {
              clearInterval(timer);
              reject(new Error(job.message));
            }
          } catch (pollErr) {
            clearInterval(timer);
            reject(pollErr);
          }
        }, 900);
      });
    }
  } catch (err) {
    errBox.style.display = 'block';
    errBox.textContent = `⚠️ ${err.message}`;
  } finally {
    btn.disabled = false;
  }
});
