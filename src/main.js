import './style.css';

const OUT_W = 720;
const OUT_H = 1280;

// ---- App State ----
const state = {
  clipFilename: '',
  clipDuration: 0,
  segments: [],          // [{ start, end }] in source video seconds
  layers: [],            // [{ id, name, slotY, slotH, zoom, panX, panY }]
  activeLayerId: 1,
  subtitles: [],         // [{ id, start, end, text }] in merged timeline seconds
  subtitleStyle: { fontSize: 42, yPct: 72, color: '#ffffff' },
  isPlaying: false,
  mergedTime: 0,
  rafId: null,
  lastTickMs: 0,
};

const srcVideo = document.getElementById('srcVideo');
const canvas = document.getElementById('editorCanvas');
const ctx = canvas.getContext('2d');

function workerBase() {
  return (document.getElementById('workerUrl').value || '/worker-api').replace(/\/+$/, '');
}

function fmtSec(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const rem = (s % 60).toFixed(1).padStart(4, '0');
  return `${String(m).padStart(2, '0')}:${rem}`;
}

function fmtDurationHMS(sec) {
  const s = Math.floor(sec || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
    : `${m}:${String(r).padStart(2, '0')}`;
}

async function apiJson(path, opts = {}) {
  const res = await fetch(`${workerBase()}${path}`, opts);
  const ct = res.headers.get('content-type') || '';
  if (!ct.includes('application/json')) {
    throw new Error('Backend worker not running. Start both UI + worker with "npm run dev:all".');
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

// ---- Worker Health Check ----
(async function checkWorker() {
  const badge = document.getElementById('workerBadge');
  const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname);
  if (!isLocal) {
    badge.textContent = '🌐 Vercel UI Ready';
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

// ---- PHASE 1: VOD INSPECT, TIMESTAMP FETCH, OR UPLOAD ----
const clipLenSlider = document.getElementById('clipLen');
const clipLenVal = document.getElementById('clipLenVal');
clipLenSlider.addEventListener('input', () => (clipLenVal.textContent = clipLenSlider.value));

function setPhase1Msg(msg, isErr = false) {
  document.getElementById('phase1Status').style.display = !isErr && msg ? 'block' : 'none';
  document.getElementById('phase1Status').textContent = !isErr ? msg : '';
  document.getElementById('phase1Err').style.display = isErr && msg ? 'block' : 'none';
  document.getElementById('phase1Err').textContent = isErr ? `⚠️ ${msg}` : '';
}

document.getElementById('inspectBtn').addEventListener('click', async () => {
  const url = document.getElementById('vodUrl').value.trim();
  if (!url) return setPhase1Msg('Paste a VOD URL first.', true);
  setPhase1Msg('Inspecting VOD metadata...');
  try {
    const info = await apiJson('/api/inspect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    document.getElementById('vodInfoCard').style.display = 'flex';
    document.getElementById('vodThumb').src = info.thumbnail || '';
    document.getElementById('vodTitle').textContent = info.title;
    document.getElementById('vodMeta').textContent = `${info.uploader ? info.uploader + ' • ' : ''}Total Duration: ${fmtDurationHMS(info.duration)}`;
    setPhase1Msg('');
  } catch (err) {
    setPhase1Msg(err.message, true);
  }
});

document.getElementById('fetchClipBtn').addEventListener('click', async () => {
  const url = document.getElementById('vodUrl').value.trim();
  if (!url) return setPhase1Msg('Paste a VOD URL first.', true);
  const start = document.getElementById('startTs').value.trim() || '00:00';
  const length = Number(clipLenSlider.value);

  const btn = document.getElementById('fetchClipBtn');
  btn.disabled = true;
  setPhase1Msg(`Downloading ${length}s clip starting at ${start}...`);
  try {
    const clip = await apiJson('/api/fetch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, start, length }),
    });
    setPhase1Msg('');
    enterEditorPhase(clip);
  } catch (err) {
    setPhase1Msg(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

document.getElementById('localUploadInput').addEventListener('change', async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  setPhase1Msg('Uploading local video into editor...');
  try {
    const fd = new FormData();
    fd.append('video', file);
    const clip = await apiJson('/api/upload', { method: 'POST', body: fd });
    setPhase1Msg('');
    enterEditorPhase(clip);
  } catch (err) {
    setPhase1Msg(err.message, true);
  }
});

document.getElementById('backPhase1Btn').addEventListener('click', () => {
  stopPlayback();
  document.getElementById('phase2').style.display = 'none';
  document.getElementById('phase1').style.display = 'block';
  document.getElementById('backPhase1Btn').style.display = 'none';
});

// ---- PHASE 2: INTERACTIVE VIDEO EDITOR ----
function enterEditorPhase(clip) {
  state.clipFilename = clip.filename;
  state.clipDuration = clip.duration || 30;
  state.segments = [{ start: 0, end: state.clipDuration }];
  // Start with WHOLE SCREEN visible (zoom 1.0 fits full width of 16:9 cleanly!)
  state.layers = [
    { id: 1, name: 'Layer 1 (Whole Screen)', slotY: 0, slotH: 100, zoom: 1.0, panX: 0, panY: 0 },
  ];
  state.activeLayerId = 1;
  state.subtitles = [];
  state.mergedTime = 0;

  document.getElementById('phase1').style.display = 'none';
  document.getElementById('phase2').style.display = 'grid';
  document.getElementById('backPhase1Btn').style.display = 'inline-block';
  document.getElementById('downloadExportBtn').style.display = 'none';
  document.getElementById('exportProgress').style.display = 'none';
  document.getElementById('editorErr').style.display = 'none';

  srcVideo.src = `${workerBase()}/clips/${clip.filename}`;
  srcVideo.load();
  srcVideo.onloadedmetadata = () => {
    if (srcVideo.duration && Number.isFinite(srcVideo.duration)) {
      state.clipDuration = Number(srcVideo.duration.toFixed(2));
      state.segments = [{ start: 0, end: state.clipDuration }];
    }
    renderSegmentsUI();
    seekMergedTime(0);
  };

  renderLayersUI();
  renderSubtitlesUI();
  renderSegmentsUI();
}

// ---- Merged Timeline Helpers ----
function totalMergedDuration() {
  return state.segments.reduce((acc, s) => acc + Math.max(0.05, s.end - s.start), 0);
}

function mergedToSource(mTime) {
  let acc = 0;
  for (let i = 0; i < state.segments.length; i++) {
    const s = state.segments[i];
    const len = Math.max(0.05, s.end - s.start);
    if (mTime <= acc + len || i === state.segments.length - 1) {
      return { segIdx: i, srcTime: Math.min(s.end, s.start + Math.max(0, mTime - acc)) };
    }
    acc += len;
  }
  return { segIdx: 0, srcTime: 0 };
}

function seekMergedTime(mTime) {
  const tot = totalMergedDuration();
  state.mergedTime = Math.max(0, Math.min(tot, mTime));
  const { srcTime } = mergedToSource(state.mergedTime);
  if (Math.abs(srcVideo.currentTime - srcTime) > 0.04) {
    srcVideo.currentTime = srcTime;
  }
  updateTimeUI();
  drawCanvasFrame();
}

function updateTimeUI() {
  const tot = totalMergedDuration() || 1;
  document.getElementById('timeReadout').textContent = `${fmtSec(state.mergedTime)} / ${fmtSec(tot)}`;
  document.getElementById('timelineScrubber').value = Math.round((state.mergedTime / tot) * 1000);
}

function stopPlayback() {
  state.isPlaying = false;
  srcVideo.pause();
  document.getElementById('playPauseBtn').textContent = '▶ Play';
  if (state.rafId) cancelAnimationFrame(state.rafId);
}

function tickPlayback(now) {
  if (!state.isPlaying) return;
  const dt = (now - state.lastTickMs) / 1000;
  state.lastTickMs = now;

  const tot = totalMergedDuration();
  state.mergedTime += dt;
  if (state.mergedTime >= tot) {
    state.mergedTime = 0;
  }

  const { segIdx, srcTime } = mergedToSource(state.mergedTime);
  // Keep video synced across cut/merge boundaries
  if (Math.abs(srcVideo.currentTime - srcTime) > 0.18) {
    srcVideo.currentTime = srcTime;
  }
  if (srcVideo.paused) srcVideo.play().catch(() => {});

  updateTimeUI();
  highlightActiveSegment(segIdx);
  drawCanvasFrame();
  state.rafId = requestAnimationFrame(tickPlayback);
}

document.getElementById('playPauseBtn').addEventListener('click', () => {
  if (state.isPlaying) {
    stopPlayback();
  } else {
    state.isPlaying = true;
    state.lastTickMs = performance.now();
    document.getElementById('playPauseBtn').textContent = '⏸ Pause';
    const { srcTime } = mergedToSource(state.mergedTime);
    srcVideo.currentTime = srcTime;
    srcVideo.play().catch(() => {});
    state.rafId = requestAnimationFrame(tickPlayback);
  }
});

document.getElementById('timelineScrubber').addEventListener('input', (e) => {
  const tot = totalMergedDuration();
  seekMergedTime((Number(e.target.value) / 1000) * tot);
});

srcVideo.addEventListener('seeked', drawCanvasFrame);

// ---- Cut / Split & Merge Segments ----
document.getElementById('splitSegBtn').addEventListener('click', () => {
  const { segIdx, srcTime } = mergedToSource(state.mergedTime);
  const seg = state.segments[segIdx];
  if (!seg) return;
  if (srcTime - seg.start < 0.25 || seg.end - srcTime < 0.25) return;
  const left = { start: seg.start, end: Number(srcTime.toFixed(2)) };
  const right = { start: Number(srcTime.toFixed(2)), end: seg.end };
  state.segments.splice(segIdx, 1, left, right);
  renderSegmentsUI();
});

document.getElementById('resetSegBtn').addEventListener('click', () => {
  state.segments = [{ start: 0, end: state.clipDuration }];
  seekMergedTime(0);
  renderSegmentsUI();
});

function highlightActiveSegment(idx) {
  document.querySelectorAll('.seg-chip').forEach((el, i) => {
    el.classList.toggle('playing', i === idx);
  });
}

function renderSegmentsUI() {
  const bar = document.getElementById('segmentsBar');
  bar.innerHTML = '';
  state.segments.forEach((seg, idx) => {
    const el = document.createElement('div');
    el.className = 'seg-chip';
    el.innerHTML = `
      <span>#${idx + 1} (${seg.start.toFixed(1)}s–${seg.end.toFixed(1)}s)</span>
      <button type="button" title="Move left">◀</button>
      <button type="button" title="Move right">▶</button>
      <button type="button" title="Duplicate segment">⧉</button>
      <button type="button" title="Delete segment">✕</button>
    `;
    const [bLeft, bRight, bDup, bDel] = el.querySelectorAll('button');
    bLeft.onclick = () => {
      if (idx > 0) {
        [state.segments[idx - 1], state.segments[idx]] = [state.segments[idx], state.segments[idx - 1]];
        renderSegmentsUI();
      }
    };
    bRight.onclick = () => {
      if (idx < state.segments.length - 1) {
        [state.segments[idx + 1], state.segments[idx]] = [state.segments[idx], state.segments[idx + 1]];
        renderSegmentsUI();
      }
    };
    bDup.onclick = () => {
      state.segments.splice(idx + 1, 0, { ...seg });
      renderSegmentsUI();
    };
    bDel.onclick = () => {
      if (state.segments.length <= 1) return;
      state.segments.splice(idx, 1);
      seekMergedTime(Math.min(state.mergedTime, totalMergedDuration()));
      renderSegmentsUI();
    };
    bar.appendChild(el);
  });
}

// ---- Layers (Split / Duplicate & Zoom / Pan) ----
document.getElementById('dupLayerBtn').addEventListener('click', () => {
  if (state.layers.length >= 3) return;
  if (state.layers.length === 1) {
    // Auto-split into Top 60% + Bottom 40% so user can immediately zoom content & facecam!
    state.layers[0].slotY = 0;
    state.layers[0].slotH = 60;
    state.layers[0].name = 'Layer 1 (Top Content)';
    state.layers.push({
      id: Date.now(),
      name: 'Layer 2 (Bottom / Facecam)',
      slotY: 60,
      slotH: 40,
      zoom: 2.2,
      panX: 45,
      panY: 35,
    });
  } else {
    state.layers.push({
      id: Date.now(),
      name: `Layer ${state.layers.length + 1}`,
      slotY: 66,
      slotH: 34,
      zoom: 1.5,
      panX: 0,
      panY: 0,
    });
  }
  state.activeLayerId = state.layers[state.layers.length - 1].id;
  renderLayersUI();
  drawCanvasFrame();
});

document.querySelectorAll('[data-preset]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const p = btn.dataset.preset;
    if (p === 'whole') {
      state.layers = [{ id: 1, name: 'Layer 1 (Whole Screen)', slotY: 0, slotH: 100, zoom: 1.0, panX: 0, panY: 0 }];
    } else if (p === 'fill') {
      state.layers = [{ id: 1, name: 'Layer 1 (Full 9:16)', slotY: 0, slotH: 100, zoom: 3.16, panX: 0, panY: 0 }];
    } else if (p === 'split6040') {
      state.layers = [
        { id: 1, name: 'Layer 1 (Top Content)', slotY: 0, slotH: 60, zoom: 1.9, panX: 0, panY: 0 },
        { id: 2, name: 'Layer 2 (Bottom Cam)', slotY: 60, slotH: 40, zoom: 2.4, panX: 55, panY: 40 },
      ];
    } else if (p === 'split5050') {
      state.layers = [
        { id: 1, name: 'Layer 1 (Top)', slotY: 0, slotH: 50, zoom: 1.7, panX: 0, panY: 0 },
        { id: 2, name: 'Layer 2 (Bottom)', slotY: 50, slotH: 50, zoom: 2.0, panX: 0, panY: 0 },
      ];
    }
    state.activeLayerId = state.layers[0].id;
    renderLayersUI();
    drawCanvasFrame();
  });
});

function renderLayersUI() {
  const list = document.getElementById('layersList');
  list.innerHTML = '';
  state.layers.forEach((layer, idx) => {
    const card = document.createElement('div');
    card.className = `layer-card ${layer.id === state.activeLayerId ? 'active' : ''}`;
    card.innerHTML = `
      <div class="layer-top">
        <span>${layer.name}</span>
        ${state.layers.length > 1 ? '<button type="button" class="btn-small danger del-l">Remove</button>' : ''}
      </div>
      <div class="sliders-grid">
        <label>Zoom: <b>${layer.zoom.toFixed(2)}x</b>
          <input type="range" min="0.8" max="4.0" step="0.05" value="${layer.zoom}" data-k="zoom" />
        </label>
        <label>Slot Height: <b>${layer.slotH}%</b>
          <input type="range" min="15" max="100" step="1" value="${layer.slotH}" data-k="slotH" />
        </label>
        <label>Pan X: <b>${layer.panX}%</b>
          <input type="range" min="-100" max="100" step="1" value="${layer.panX}" data-k="panX" />
        </label>
        <label>Pan Y: <b>${layer.panY}%</b>
          <input type="range" min="-100" max="100" step="1" value="${layer.panY}" data-k="panY" />
        </label>
        <label style="grid-column:span 2;">Vertical Top Position: <b>${layer.slotY}%</b>
          <input type="range" min="0" max="85" step="1" value="${layer.slotY}" data-k="slotY" />
        </label>
      </div>
    `;
    card.addEventListener('mousedown', () => {
      state.activeLayerId = layer.id;
      document.querySelectorAll('.layer-card').forEach((c) => c.classList.remove('active'));
      card.classList.add('active');
    });
    card.querySelectorAll('input[data-k]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const k = inp.dataset.k;
        layer[k] = Number(inp.value);
        inp.previousElementSibling.textContent = k === 'zoom' ? `${layer[k].toFixed(2)}x` : `${layer[k]}%`;
        drawCanvasFrame();
      });
    });
    const delBtn = card.querySelector('.del-l');
    if (delBtn) {
      delBtn.onclick = (ev) => {
        ev.stopPropagation();
        state.layers.splice(idx, 1);
        if (state.layers.length === 1) {
          state.layers[0].slotY = 0;
          state.layers[0].slotH = 100;
        }
        state.activeLayerId = state.layers[0].id;
        renderLayersUI();
        drawCanvasFrame();
      };
    }
    list.appendChild(card);
  });
}

// Click-and-drag directly on canvas to pan the layer under the pointer!
let dragInfo = null;
canvas.addEventListener('pointerdown', (e) => {
  const rect = canvas.getBoundingClientRect();
  const yPct = ((e.clientY - rect.top) / rect.height) * 100;
  let target = state.layers[0];
  for (const l of state.layers) {
    if (yPct >= l.slotY && yPct <= l.slotY + l.slotH) target = l;
  }
  state.activeLayerId = target.id;
  dragInfo = { layer: target, startX: e.clientX, startY: e.clientY, origX: target.panX, origY: target.panY };
  canvas.setPointerCapture(e.pointerId);
});
canvas.addEventListener('pointermove', (e) => {
  if (!dragInfo) return;
  const dx = e.clientX - dragInfo.startX;
  const dy = e.clientY - dragInfo.startY;
  dragInfo.layer.panX = Math.max(-100, Math.min(100, Math.round(dragInfo.origX + dx * 0.6)));
  dragInfo.layer.panY = Math.max(-100, Math.min(100, Math.round(dragInfo.origY + dy * 0.6)));
  drawCanvasFrame();
});
canvas.addEventListener('pointerup', () => {
  if (dragInfo) {
    dragInfo = null;
    renderLayersUI();
  }
});

// ---- Subtitles (Auto-Generate + Inline Edit) ----
document.getElementById('subFontSize').addEventListener('input', (e) => {
  state.subtitleStyle.fontSize = Number(e.target.value);
  drawCanvasFrame();
});
document.getElementById('subYPct').addEventListener('input', (e) => {
  state.subtitleStyle.yPct = Number(e.target.value);
  drawCanvasFrame();
});
document.getElementById('subColor').addEventListener('change', (e) => {
  state.subtitleStyle.color = e.target.value;
  drawCanvasFrame();
});

document.getElementById('genSubsBtn').addEventListener('click', async () => {
  const btn = document.getElementById('genSubsBtn');
  btn.disabled = true;
  btn.textContent = '⏳ Transcribing...';
  try {
    const res = await apiJson('/api/transcribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename: state.clipFilename }),
    });
    state.subtitles = res.subtitles || [];
    renderSubtitlesUI();
    drawCanvasFrame();
  } catch (err) {
    showEditorErr(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '✨ Auto-Generate';
  }
});

document.getElementById('addSubBtn').addEventListener('click', () => {
  const st = Number(state.mergedTime.toFixed(1));
  state.subtitles.push({
    id: Date.now(),
    start: st,
    end: Number((st + 2.5).toFixed(1)),
    text: 'New subtitle line',
  });
  renderSubtitlesUI();
  drawCanvasFrame();
});

function renderSubtitlesUI() {
  const list = document.getElementById('subsList');
  if (!state.subtitles.length) {
    list.innerHTML = '<div class="muted" style="font-size:0.82rem;padding:8px 0;">Click <b>Auto-Generate</b> (Whisper) or <b>+ Add Line</b> to add editable subtitles.</div>';
    return;
  }
  list.innerHTML = '';
  state.subtitles.forEach((sub, idx) => {
    const row = document.createElement('div');
    row.className = 'sub-row';
    row.innerHTML = `
      <input type="number" step="0.1" value="${sub.start}" title="Start (s)" />
      <input type="number" step="0.1" value="${sub.end}" title="End (s)" />
      <input type="text" value="${sub.text.replace(/"/g, '&quot;')}" />
      <button type="button" class="btn-small danger">✕</button>
    `;
    const [inS, inE, inT, bDel] = row.children;
    inS.oninput = () => { sub.start = Number(inS.value); drawCanvasFrame(); };
    inE.oninput = () => { sub.end = Number(inE.value); drawCanvasFrame(); };
    inT.oninput = () => { sub.text = inT.value; drawCanvasFrame(); };
    bDel.onclick = () => { state.subtitles.splice(idx, 1); renderSubtitlesUI(); drawCanvasFrame(); };
    list.appendChild(row);
  });
}

// ---- Live 9:16 Canvas Renderer (Matches Backend editor_engine.py Pixel-for-Pixel!) ----
function drawCanvasFrame() {
  ctx.fillStyle = '#000000';
  ctx.fillRect(0, 0, OUT_W, OUT_H);

  const vw = srcVideo.videoWidth || 1280;
  const vh = srcVideo.videoHeight || 720;

  if (srcVideo.readyState >= 2) {
    for (const layer of state.layers) {
      const slotY = Math.round(OUT_H * (layer.slotY / 100));
      const slotH = Math.max(32, Math.round(OUT_H * (layer.slotH / 100)));
      const baseScale = OUT_W / vw;
      const drawW = vw * baseScale * layer.zoom;
      const drawH = vh * baseScale * layer.zoom;

      const maxShiftX = Math.max(0, (drawW - OUT_W) / 2) + OUT_W * 0.25;
      const maxShiftY = Math.max(0, (drawH - slotH) / 2) + slotH * 0.25;
      const dx = (OUT_W - drawW) / 2 + (layer.panX / 100) * maxShiftX;
      const dy = (slotH - drawH) / 2 + (layer.panY / 100) * maxShiftY;

      ctx.save();
      ctx.beginPath();
      ctx.rect(0, slotY, OUT_W, slotH);
      ctx.clip();
      ctx.drawImage(srcVideo, dx, slotY + dy, drawW, drawH);
      ctx.restore();
    }

    // Divider lines between stacked layers
    if (state.layers.length > 1) {
      ctx.fillStyle = '#ffffff';
      for (let i = 1; i < state.layers.length; i++) {
        const sy = Math.round(OUT_H * (state.layers[i].slotY / 100));
        if (sy > 2 && sy < OUT_H - 2) ctx.fillRect(0, sy - 2, OUT_W, 4);
      }
    }
  }

  // Draw active subtitle
  const activeSub = state.subtitles.find((s) => state.mergedTime >= s.start && state.mergedTime <= s.end);
  if (activeSub && activeSub.text.trim()) {
    const fs = state.subtitleStyle.fontSize;
    ctx.save();
    ctx.font = `900 ${fs}px "Segoe UI", Arial, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 10;
    ctx.strokeStyle = '#000000';
    ctx.fillStyle = state.subtitleStyle.color;

    const words = activeSub.text.trim().split(/\s+/);
    const lines = [];
    let cur = '';
    for (const w of words) {
      const cand = `${cur} ${w}`.trim();
      if (ctx.measureText(cand).width <= OUT_W - 56) cur = cand;
      else { if (cur) lines.push(cur); cur = w; }
    }
    if (cur) lines.push(cur);

    const yCenter = Math.round(OUT_H * (state.subtitleStyle.yPct / 100));
    const lineH = fs * 1.25;
    const startY = yCenter - ((lines.length - 1) * lineH) / 2;
    lines.slice(0, 3).forEach((line, idx) => {
      const y = startY + idx * lineH;
      ctx.strokeText(line, OUT_W / 2, y);
      ctx.fillText(line, OUT_W / 2, y);
    });
    ctx.restore();
  }
}

function showEditorErr(msg) {
  const el = document.getElementById('editorErr');
  el.style.display = msg ? 'block' : 'none';
  el.textContent = msg ? `⚠️ ${msg}` : '';
}

// ---- Export Final 9:16 MP4 ----
document.getElementById('exportBtn').addEventListener('click', async () => {
  stopPlayback();
  showEditorErr('');
  const btn = document.getElementById('exportBtn');
  const pBox = document.getElementById('exportProgress');
  const dlBtn = document.getElementById('downloadExportBtn');

  btn.disabled = true;
  dlBtn.style.display = 'none';
  pBox.style.display = 'block';
  document.getElementById('exportMsg').textContent = 'Starting export...';
  document.getElementById('exportPct').textContent = '2%';
  document.getElementById('exportFill').style.width = '2%';

  try {
    const startRes = await apiJson('/api/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: state.clipFilename,
        segments: state.segments,
        layers: state.layers,
        subtitles: state.subtitles,
        subtitleStyle: state.subtitleStyle,
      }),
    });

    await new Promise((resolve, reject) => {
      const timer = setInterval(async () => {
        try {
          const job = await apiJson(`/api/job/${startRes.job_id}`);
          document.getElementById('exportMsg').textContent = job.message || 'Exporting...';
          document.getElementById('exportPct').textContent = `${job.progress || 0}%`;
          document.getElementById('exportFill').style.width = `${job.progress || 0}%`;

          if (job.status === 'done') {
            clearInterval(timer);
            const url = `${workerBase()}/outputs/${job.result.filename}`;
            dlBtn.href = `${url}?download=1`;
            dlBtn.download = job.result.filename;
            dlBtn.style.display = 'block';
            resolve();
          } else if (job.status === 'error') {
            clearInterval(timer);
            reject(new Error(job.message));
          }
        } catch (err) {
          clearInterval(timer);
          reject(err);
        }
      }, 800);
    });
  } catch (err) {
    showEditorErr(err.message);
  } finally {
    btn.disabled = false;
  }
});
