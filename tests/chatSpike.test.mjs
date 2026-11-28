import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import healthHandler from '../api/health.js';

const ROOT = path.resolve(import.meta.dirname, '..');

test('vercel.json targets dist output cleanly', () => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'vercel.json'), 'utf8'));
  assert.equal(cfg.outputDirectory, 'dist');
  assert.equal(cfg.buildCommand, 'npm run build');
});

test('Vercel /api/health returns 200 OK', () => {
  let code = 0;
  let body = null;
  healthHandler({}, {
    status(c) { code = c; return this; },
    json(b) { body = b; return this; },
  });
  assert.equal(code, 200);
  assert.equal(body.ok, true);
});

test('production dist/index.html builds cleanly', () => {
  const distIndex = path.join(ROOT, 'dist', 'index.html');
  assert.ok(fs.existsSync(distIndex), 'Run npm run build first');
  const html = fs.readFileSync(distIndex, 'utf8');
  assert.match(html, /YouTube Chat-Spike/);
});

test('Python live-chat spike detector finds highest messages-per-second window', () => {
  const tmpChat = path.join(os.tmpdir(), `chat_test_${Date.now()}.live_chat.json`);
  const lines = [
    // Low chat activity around 10s (2 messages)
    JSON.stringify({ replayChatItemAction: { videoOffsetTimeMsec: '10000' } }),
    JSON.stringify({ replayChatItemAction: { videoOffsetTimeMsec: '12000' } }),
    // High-pace chat spike around 60s-64s (12 messages in 5s = 2.4 msg/s)
    ...Array.from({ length: 12 }, (_, i) =>
      JSON.stringify({ replayChatItemAction: { videoOffsetTimeMsec: String(60000 + i * 300) } })
    ),
    // Normal activity at 120s
    JSON.stringify({ replayChatItemAction: { videoOffsetTimeMsec: '120000' } }),
  ];
  fs.writeFileSync(tmpChat, lines.join('\n'), 'utf8');

  try {
    const out = execFileSync(
      'python',
      ['-c', `import json, clipper; print(json.dumps(clipper.parse_live_chat_spike(r"${tmpChat}", 5)))`],
      { cwd: ROOT, encoding: 'utf8' }
    ).trim();
    const res = JSON.parse(out);
    assert.equal(res.source, 'live_chat');
    assert.equal(res.msgs_in_window, 12);
    assert.equal(res.msgs_per_sec, 2.4);
    assert.ok(res.peak_sec >= 60 && res.peak_sec <= 65, `Unexpected peak_sec: ${res.peak_sec}`);
  } finally {
    fs.unlinkSync(tmpChat);
  }
});
