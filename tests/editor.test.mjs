import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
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

test('production dist/index.html is local-import only (no YouTube link dependency)', () => {
  const distIndex = path.join(ROOT, 'dist', 'index.html');
  assert.ok(fs.existsSync(distIndex), 'Run npm run build first');
  const html = fs.readFileSync(distIndex, 'utf8');
  assert.match(html, /ClipForge/);
  assert.doesNotMatch(html, /youtube\.com/i);
});

test('Python editor_engine finds best window and exports cut/merged layers + edited subtitles', () => {
  const pyCode = `
import os, json, subprocess, tempfile
import editor_engine as ee

with tempfile.TemporaryDirectory() as td:
    src = os.path.join(td, "sample.mp4")
    ff = ee.get_ffmpeg()
    subprocess.run([
        ff, "-y",
        "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", src
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    s, e = ee.find_best_audio_window(src, 2.0, td)
    assert e > s

    project = {
        "segments": [{"start": 0.0, "end": 1.0}, {"start": 1.5, "end": 2.5}],
        "layers": [
            {"slotY": 0, "slotH": 60, "zoom": 1.8, "panX": 0, "panY": 0},
            {"slotY": 60, "slotH": 40, "zoom": 2.2, "panX": 40, "panY": 30},
        ],
        "subtitles": [{"start": 0.1, "end": 1.8, "text": "Edited subtitle works!"}],
        "subtitleStyle": {"fontSize": 42, "yPct": 72, "color": "#facc15"},
    }
    res = ee.export_edited_short(src, project, td, td)
    out_mp4 = os.path.join(td, res["filename"])
    assert os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 5000
    print(json.dumps(res))
`;
  const out = execFileSync('python', ['-c', pyCode], { cwd: ROOT, encoding: 'utf8' }).trim();
  const res = JSON.parse(out);
  assert.equal(res.segments_merged, 2);
  assert.equal(res.layers_count, 2);
  assert.equal(res.subtitles_count, 1);
  assert.ok(res.duration >= 1.8 && res.duration <= 2.3);
});
