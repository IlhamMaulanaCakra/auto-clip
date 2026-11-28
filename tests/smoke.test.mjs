import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import healthHandler from '../api/health.js';

const ROOT = path.resolve(import.meta.dirname, '..');

test('vercel.json is valid and targets dist output', () => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'vercel.json'), 'utf8'));
  assert.equal(cfg.outputDirectory, 'dist');
  assert.equal(cfg.buildCommand, 'npm run build');
  assert.ok(Array.isArray(cfg.rewrites));
});

test('built-in avatars, memes, and SFX assets exist in public/assets', () => {
  const required = [
    'public/assets/avatars/avatar_idle.png',
    'public/assets/avatars/avatar_talk.png',
    'public/assets/memes/wasted.png',
    'public/assets/memes/mission_passed.png',
    'public/assets/memes/bro_what.png',
    'public/assets/memes/shock_stamp.png',
    'public/assets/memes/live_reaction.png',
    'public/assets/sfx/vine_boom.wav',
    'public/assets/sfx/whoosh.wav',
    'public/assets/sfx/wasted_hit.wav',
    'public/assets/sfx/level_up.wav',
    'public/assets/sfx/record_scratch.wav',
    'public/assets/sfx/pop.wav',
  ];
  for (const rel of required) {
    const full = path.join(ROOT, rel);
    assert.ok(fs.existsSync(full), `Missing asset: ${rel}`);
    assert.ok(fs.statSync(full).size > 500, `Asset looks empty: ${rel}`);
  }
});

test('Vercel serverless /api/health returns 200 OK', () => {
  let statusCode = 0;
  let body = null;
  const mockRes = {
    status(code) {
      statusCode = code;
      return this;
    },
    json(payload) {
      body = payload;
      return this;
    },
  };
  healthHandler({}, mockRes);
  assert.equal(statusCode, 200);
  assert.equal(body.ok, true);
  assert.equal(body.browserStudioReady, true);
});

test('production build (dist/index.html) exists when built', () => {
  const distIndex = path.join(ROOT, 'dist', 'index.html');
  assert.ok(fs.existsSync(distIndex), 'Run "npm run build" before testing dist output');
  const html = fs.readFileSync(distIndex, 'utf8');
  assert.match(html, /AutoClip Shorts/);
});
