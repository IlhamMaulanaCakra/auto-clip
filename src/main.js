import './style.css';

const durInput = document.getElementById('durationInput');
const durVal = document.getElementById('durVal');
durInput.addEventListener('input', () => (durVal.textContent = durInput.value));

const badge = document.getElementById('statusBadge');

(async function checkWorker() {
  const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname);
  if (!isLocal) {
    badge.textContent = '🌐 Vercel UI Ready (Connect Worker URL)';
    return;
  }
  try {
    const res = await fetch('/worker-api/api/health');
    const ct = res.headers.get('content-type') || '';
    if (res.ok && ct.includes('application/json')) {
      const data = await res.json();
      if (data.ok && data.runtime === 'python-worker') {
        badge.textContent = '● Worker Connected';
        badge.classList.add('ok');
        return;
      }
    }
  } catch (_) {}
  badge.textContent = '○ Start worker: npm run dev:all';
})();

function setProgress(msg, pct) {
  document.getElementById('progressBox').style.display = 'block';
  document.getElementById('progressMsg').textContent = msg;
  document.getElementById('progressPct').textContent = `${pct}%`;
  document.getElementById('progressFill').style.width = `${pct}%`;
}

document.getElementById('clipForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = document.getElementById('submitBtn');
  const errBox = document.getElementById('errBox');
  errBox.style.display = 'none';
  btn.disabled = true;

  const base = (document.getElementById('workerUrl').value || '/worker-api').replace(/\/+$/, '');
  const url = document.getElementById('urlInput').value.trim();
  const cam_corner = document.getElementById('camCorner').value;
  const duration = Number(durInput.value);

  try {
    setProgress('Sending YouTube stream to chat-spike clipper...', 5);
    const res = await fetch(`${base}/api/clip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, cam_corner, duration }),
    });

    const ct = res.headers.get('content-type') || '';
    if (!ct.includes('application/json')) {
      throw new Error('Worker not running. Run "npm run dev:all" locally or enter your hosted Python worker URL.');
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Failed to start clipping job.');

    await new Promise((resolve, reject) => {
      const timer = setInterval(async () => {
        try {
          const jRes = await fetch(`${base}/api/job/${data.job_id}`);
          const job = await jRes.json();
          setProgress(job.message || 'Working...', job.progress || 10);

          if (job.status === 'done') {
            clearInterval(timer);
            const r = job.result;
            const vidUrl = `${base}/outputs/${r.filename}`;
            const vid = document.getElementById('videoEl');
            document.getElementById('placeholder').style.display = 'none';
            vid.style.display = 'block';
            vid.src = vidUrl;
            vid.play().catch(() => {});

            const dl = document.getElementById('downloadBtn');
            dl.style.display = 'block';
            dl.href = `${vidUrl}?download=1`;
            dl.download = r.filename;

            const chips = document.getElementById('metaChips');
            chips.style.display = 'flex';
            chips.innerHTML = `
              <span class="chip">🔥 Spike @ ${r.spike_time}${r.msgs_per_sec ? ` (${r.msgs_per_sec} msg/s)` : ''}</span>
              <span class="chip">⏱️ ${r.duration}s</span>
              <span class="chip">👤 Cam: ${r.cam_corner}</span>
              <span class="chip">💬 ${r.subtitles_count} subs</span>
            `;
            resolve();
          } else if (job.status === 'error') {
            clearInterval(timer);
            reject(new Error(job.message));
          }
        } catch (err) {
          clearInterval(timer);
          reject(err);
        }
      }, 900);
    });
  } catch (err) {
    errBox.style.display = 'block';
    errBox.textContent = `⚠️ ${err.message}`;
  } finally {
    btn.disabled = false;
  }
});
