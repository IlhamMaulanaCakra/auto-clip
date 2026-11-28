/**
 * 100% Client-Side 9:16 YouTube Short Renderer (works directly on Vercel!).
 * Renders gameplay (or demo GTA scene), corner facecam OR reactive bouncing avatar,
 * pop-in karaoke subtitles, zoom punches, GTA WASTED/MISSION PASSED meme overlays,
 * and mixed SFX via Web Audio API + Canvas MediaRecorder.
 */

const W = 720;
const H = 1280;

function loadImg(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

async function loadAudioBuffer(ctx, url) {
  const res = await fetch(url);
  const arr = await res.arrayBuffer();
  return ctx.decodeAudioData(arr);
}

function buildTimedWords(scriptText, durationSec) {
  const raw = (scriptText || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!raw.length) return [];
  const step = Math.max(0.24, (durationSec - 0.6) / raw.length);
  return raw.map((word, idx) => ({
    word,
    start: 0.3 + idx * step,
    end: 0.3 + (idx + 1) * step,
  }));
}

function planCuesFromWords(words, intensity, durationSec) {
  const minSpace = intensity === 'chill' ? 4.5 : intensity === 'chaotic' ? 1.8 : 2.8;
  const failKw = new Set(['wasted', 'dead', 'died', 'rip', 'killed', 'crashed']);
  const winKw = new Set(['clutch', 'win', 'won', 'passed', 'mission', 'gg', 'insane']);
  const shockKw = new Set(['what', 'wtf', 'bro', 'bruh', 'wait', 'way', 'no', 'omg']);

  const cues = [];
  let lastT = -99;

  for (const w of words) {
    const clean = w.word.toLowerCase().replace(/[^a-z0-9]/g, '');
    if (w.start - lastT < minSpace || w.start > durationSec - 0.6) continue;
    if (failKw.has(clean)) {
      cues.push({ time: w.start, dur: 1.5, sfx: 'wasted_hit', meme: 'wasted', zoom: 1.15, effect: 'wasted' });
      lastT = w.start;
    } else if (winKw.has(clean)) {
      cues.push({ time: w.start, dur: 1.4, sfx: 'level_up', meme: 'mission_passed', zoom: 1.16, effect: 'flash' });
      lastT = w.start;
    } else if (shockKw.has(clean)) {
      cues.push({
        time: w.start,
        dur: 1.05,
        sfx: cues.length % 2 === 0 ? 'vine_boom' : 'record_scratch',
        meme: cues.length % 2 === 0 ? 'bro_what' : 'shock_stamp',
        zoom: 1.18,
        effect: 'flash',
      });
      lastT = w.start;
    }
  }

  if (cues.length === 0 && durationSec > 3) {
    cues.push({ time: durationSec * 0.35, dur: 1.1, sfx: 'vine_boom', meme: 'live_reaction', zoom: 1.16, effect: 'flash' });
  }
  return cues;
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function drawDemoGtaFrame(ctx, t, outW, outH) {
  // Stylized neon Vice-City highway demo scene so user can test with 1 click!
  const sky = ctx.createLinearGradient(0, 0, 0, outH * 0.55);
  sky.addColorStop(0, '#1e1b4b');
  sky.addColorStop(0.55, '#be185d');
  sky.addColorStop(1, '#f97316');
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, outW, outH);

  // Retro sunset sun
  ctx.fillStyle = '#fde047';
  ctx.beginPath();
  ctx.arc(outW * 0.5, outH * 0.38, 120, 0, Math.PI * 2);
  ctx.fill();

  // Road perspective
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, outH * 0.45, outW, outH * 0.55);

  ctx.strokeStyle = '#38bdf8';
  ctx.lineWidth = 4;
  for (let i = 0; i < 8; i++) {
    const y = outH * 0.46 + ((i * 85 + t * 240) % (outH * 0.54));
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(outW, y);
    ctx.stroke();
  }

  // Drifting sports car silhouette
  const carX = outW * 0.5 + Math.sin(t * 2.6) * 140;
  const carY = outH * 0.67;
  ctx.save();
  ctx.translate(carX, carY);
  ctx.rotate(Math.cos(t * 2.6) * 0.14);
  ctx.fillStyle = '#ec4899';
  drawRoundedRect(ctx, -95, -40, 190, 82, 18);
  ctx.fill();
  ctx.fillStyle = '#38bdf8';
  drawRoundedRect(ctx, -62, -26, 124, 34, 10);
  ctx.fill();
  // Tail lights
  ctx.fillStyle = '#ef4444';
  ctx.fillRect(-85, 22, 34, 12);
  ctx.fillRect(51, 22, 34, 12);
  ctx.restore();

  // HUD Wanted Stars
  ctx.fillStyle = '#facc15';
  ctx.font = 'bold 34px Impact, Arial Black, sans-serif';
  ctx.fillText('★ ★ ★ ★ ☆   VICE DRIFT', 34, 62);
}

function drawKaraokeCaption(ctx, words, curTime, yCenter) {
  // Group into 3-word chunks
  let activeChunk = null;
  let activeWordIdx = 0;
  for (let i = 0; i < words.length; i += 3) {
    const chunk = words.slice(i, i + 3);
    if (curTime >= chunk[0].start && curTime <= chunk[chunk.length - 1].end + 0.15) {
      activeChunk = chunk;
      for (let j = 0; j < chunk.length; j++) {
        if (curTime >= chunk[j].start) activeWordIdx = j;
      }
      break;
    }
  }
  if (!activeChunk) return;

  ctx.save();
  ctx.font = '900 50px Impact, "Arial Black", sans-serif';
  ctx.textBaseline = 'middle';
  const labels = activeChunk.map((w) => w.word.toUpperCase());
  const gap = 18;
  const widths = labels.map((l) => ctx.measureText(l).width);
  const totalW = widths.reduce((a, b) => a + b, 0) + gap * (labels.length - 1);

  let x = (W - totalW) / 2;
  for (let i = 0; i < labels.length; i++) {
    const label = labels[i];
    const ww = widths[i];
    if (i === activeWordIdx) {
      ctx.fillStyle = '#facc15';
      ctx.strokeStyle = '#000000';
      ctx.lineWidth = 5;
      drawRoundedRect(ctx, x - 12, yCenter - 34, ww + 24, 68, 14);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = '#0f172a';
      ctx.fillText(label, x, yCenter + 2);
    } else {
      ctx.lineWidth = 10;
      ctx.strokeStyle = '#000000';
      ctx.strokeText(label, x, yCenter + 2);
      ctx.fillStyle = '#ffffff';
      ctx.fillText(label, x, yCenter + 2);
    }
    x += ww + gap;
  }
  ctx.restore();
}

export async function renderShortInBrowser({
  videoFile,
  useDemo,
  avatarFile,
  faceMode,
  gameplayFit,
  durationSec,
  editIntensity,
  captionScript,
  canvas,
  onProgress,
}) {
  onProgress('Loading built-in avatars, memes & SFX...', 10);

  const [avIdle, avTalk, wastedImg, passedImg, broImg, shockImg, liveImg] = await Promise.all([
    loadImg(avatarFile ? URL.createObjectURL(avatarFile) : '/assets/avatars/avatar_idle.png'),
    loadImg(avatarFile ? URL.createObjectURL(avatarFile) : '/assets/avatars/avatar_talk.png'),
    loadImg('/assets/memes/wasted.png'),
    loadImg('/assets/memes/mission_passed.png'),
    loadImg('/assets/memes/bro_what.png'),
    loadImg('/assets/memes/shock_stamp.png'),
    loadImg('/assets/memes/live_reaction.png'),
  ]);

  const memeMap = {
    wasted: wastedImg,
    mission_passed: passedImg,
    bro_what: broImg,
    shock_stamp: shockImg,
    live_reaction: liveImg,
  };

  const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  const dest = audioCtx.createMediaStreamDestination();
  const analyser = audioCtx.createAnalyser();
  analyser.fftSize = 256;

  const sfxNames = ['vine_boom', 'whoosh', 'wasted_hit', 'level_up', 'record_scratch', 'pop'];
  const sfxBuffers = {};
  await Promise.all(
    sfxNames.map(async (name) => {
      try {
        sfxBuffers[name] = await loadAudioBuffer(audioCtx, `/assets/sfx/${name}.wav`);
      } catch (_) {}
    })
  );

  let videoEl = null;
  let actualDuration = durationSec;

  if (!useDemo && videoFile) {
    videoEl = document.createElement('video');
    videoEl.src = URL.createObjectURL(videoFile);
    videoEl.crossOrigin = 'anonymous';
    videoEl.muted = false;
    videoEl.playsInline = true;
    await new Promise((resolve, reject) => {
      videoEl.onloadedmetadata = resolve;
      videoEl.onerror = () => reject(new Error('Could not decode uploaded video file.'));
    });
    actualDuration = Math.min(durationSec, videoEl.duration || durationSec);
    const srcNode = audioCtx.createMediaElementSource(videoEl);
    srcNode.connect(analyser);
    srcNode.connect(dest);
    srcNode.connect(audioCtx.destination);
  }

  const words = buildTimedWords(captionScript, actualDuration);
  const cues = planCuesFromWords(words, editIntensity, actualDuration);
  const firedCues = new Set();

  const ctx = canvas.getContext('2d');
  const canvasStream = canvas.captureStream(30);
  const combinedStream = new MediaStream([
    ...canvasStream.getVideoTracks(),
    ...dest.stream.getAudioTracks(),
  ]);

  const mimeType = MediaRecorder.isTypeSupported('video/webm;codecs=vp9,opus')
    ? 'video/webm;codecs=vp9,opus'
    : 'video/webm';
  const recorder = new MediaRecorder(combinedStream, { mimeType, videoBitsPerSecond: 3_500_000 });
  const chunks = [];
  recorder.ondataavailable = (ev) => {
    if (ev.data && ev.data.size > 0) chunks.push(ev.data);
  };

  onProgress('Recording 9:16 Short with live SFX, captions & avatar...', 20);
  if (audioCtx.state === 'suspended') await audioCtx.resume();
  recorder.start(200);
  if (videoEl) {
    videoEl.currentTime = 0;
    await videoEl.play();
  }

  const startMs = performance.now();
  const freqData = new Uint8Array(analyser.frequencyBinCount);
  const isSplitCam = !useDemo && videoEl && ['cam_tl', 'cam_tr', 'cam_bl', 'cam_br'].includes(faceMode);
  const useAvatar = faceMode !== 'none' && !isSplitCam;

  await new Promise((resolve) => {
    function step() {
      const t = (performance.now() - startMs) / 1000;
      if (t >= actualDuration) {
        if (videoEl) videoEl.pause();
        recorder.stop();
        resolve();
        return;
      }

      const pct = Math.min(98, Math.round(20 + (t / actualDuration) * 78));
      onProgress(`Rendering Short (${t.toFixed(1)}s / ${actualDuration.toFixed(1)}s)...`, pct);

      // Fire SFX cues once
      let activeZoom = 1.0;
      let activeMeme = null;
      let activeEffect = null;
      for (let i = 0; i < cues.length; i++) {
        const c = cues[i];
        if (t >= c.time && !firedCues.has(i)) {
          firedCues.add(i);
          if (c.sfx && sfxBuffers[c.sfx]) {
            const s = audioCtx.createBufferSource();
            s.buffer = sfxBuffers[c.sfx];
            const g = audioCtx.createGain();
            g.gain.value = 0.65;
            s.connect(g);
            g.connect(dest);
            g.connect(audioCtx.destination);
            s.start();
          }
        }
        if (t >= c.time && t <= c.time + c.dur) {
          activeZoom = Math.max(activeZoom, c.zoom);
          activeMeme = c.meme;
          activeEffect = c.effect;
        }
      }

      // Draw background / gameplay
      ctx.save();
      ctx.fillStyle = '#000';
      ctx.fillRect(0, 0, W, H);

      if (useDemo || !videoEl) {
        ctx.save();
        ctx.translate(W / 2, H / 2);
        ctx.scale(activeZoom, activeZoom);
        ctx.translate(-W / 2, -H / 2);
        drawDemoGtaFrame(ctx, t, W, H);
        ctx.restore();
      } else if (isSplitCam) {
        const vw = videoEl.videoWidth || 1280;
        const vh = videoEl.videoHeight || 720;
        // Top 820px gameplay
        const cropW = Math.min(vw, (vh * (W / 820)) / activeZoom);
        const cropH = vh / activeZoom;
        ctx.drawImage(videoEl, (vw - cropW) / 2, (vh - cropH) / 2, cropW, cropH, 0, 0, W, 820);
        // Bottom 460px facecam corner
        const cw = vw * 0.28;
        const ch = Math.min(vh * 0.45, cw * (460 / 720));
        const cx = faceMode.endsWith('l') ? 0 : vw - cw;
        const cy = faceMode.startsWith('cam_t') ? 0 : vh - ch;
        ctx.drawImage(videoEl, cx, cy, cw, ch, 0, 820, W, 460);
        ctx.fillStyle = '#facc15';
        ctx.fillRect(0, 816, W, 8);
      } else {
        const vw = videoEl.videoWidth || 1280;
        const vh = videoEl.videoHeight || 720;
        if (gameplayFit === 'blur') {
          ctx.filter = 'blur(22px) brightness(0.55)';
          ctx.drawImage(videoEl, 0, 0, vw, vh, 0, 0, W, H);
          ctx.filter = 'none';
          const fitH = (W / vw) * vh * activeZoom;
          const fitW = W * activeZoom;
          ctx.drawImage(videoEl, 0, 0, vw, vh, (W - fitW) / 2, (H - fitH) / 2 - 80, fitW, fitH);
        } else {
          const targetAspect = W / H;
          const srcAspect = vw / vh;
          let sw = vw, sh = vh;
          if (srcAspect > targetAspect) sw = vh * targetAspect;
          else sh = vw / targetAspect;
          sw /= activeZoom;
          sh /= activeZoom;
          ctx.drawImage(videoEl, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, W, H);
        }
      }

      // Effects
      if (activeEffect === 'wasted') {
        ctx.fillStyle = 'rgba(120, 10, 10, 0.38)';
        ctx.fillRect(0, 0, W, H);
      } else if (activeEffect === 'flash') {
        ctx.fillStyle = 'rgba(255, 255, 255, 0.14)';
        ctx.fillRect(0, 0, W, H);
      }

      // Reactive PNGtuber Avatar
      if (useAvatar) {
        let lvl = 0;
        if (!useDemo && videoEl) {
          analyser.getByteFrequencyData(freqData);
          const avg = freqData.reduce((a, b) => a + b, 0) / freqData.length;
          lvl = avg / 90;
        } else {
          // Demo voice pulse synced to words
          lvl = words.some((w) => t >= w.start && t <= w.end) ? 0.85 : 0.05;
        }
        const talking = lvl > 0.25;
        const bounce = talking ? Math.abs(Math.sin(t * 18)) * 18 : 0;
        const av = talking ? avTalk : avIdle;
        const avSize = 235;
        ctx.drawImage(av, W - avSize - 18, H - avSize - 42 - bounce, avSize, avSize);
      }

      // Meme Overlay
      if (activeMeme && memeMap[activeMeme]) {
        const mImg = memeMap[activeMeme];
        if (activeMeme === 'wasted' || activeMeme === 'mission_passed') {
          const mh = (W / mImg.width) * mImg.height;
          ctx.drawImage(mImg, 0, (H - mh) / 2 - 90, W, mh);
        } else {
          const mw = 370;
          const mh = (mw / mImg.width) * mImg.height;
          ctx.drawImage(mImg, (W - mw) / 2, 115, mw, mh);
        }
      }

      // Karaoke Subtitles
      drawKaraokeCaption(ctx, words, t, isSplitCam ? 745 : 920);
      ctx.restore();

      requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  });

  await new Promise((res) => (recorder.onstop = res));
  await audioCtx.close();

  const blob = new Blob(chunks, { type: mimeType });
  onProgress('Done! Your 9:16 Short is ready.', 100);
  return {
    blobUrl: URL.createObjectURL(blob),
    duration: Number(actualDuration.toFixed(1)),
    layoutUsed: isSplitCam ? `Split-Screen (${faceMode.toUpperCase()})` : useAvatar ? 'Reactive Avatar' : 'Full Gameplay',
    wordsCount: words.length,
    editsApplied: cues.length,
  };
}
