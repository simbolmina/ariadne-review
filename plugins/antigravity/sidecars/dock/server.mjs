import { execFile } from 'node:child_process';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { access } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Response, SidecarApp } from 'sidecar_sdk';

const __dirname = dirname(fileURLToPath(import.meta.url));
const RUNTIME = join(__dirname, 'runtime', 'ariadne.py');
const DIST_DIR = join(__dirname, 'dist');
const PYTHON = process.env.ARIADNE_PYTHON || 'python3';

const MODEL_TIMEOUT_MS = 30_000;
const HEALTH_TIMEOUT_MS = 60_000;
const IMPACT_TIMEOUT_MS = 60_000;
const ANCHOR_TIMEOUT_MS = 15_000;
const DISPOSITION_TIMEOUT_MS = 30_000;
const MAX_OUTPUT_BYTES = 32 * 1024 * 1024;

const REVIEW_STATUSES = new Set([
  'updated',
  'unaffected',
  'needs-owner-decision',
  'needs-model-coverage',
  'out-of-scope',
]);
const REVIEW_ITEM = /^(?:behavior|surface|missing-surface|gap|area):.+$/;

function jsonResponse(status, payload) {
  return new Response(JSON.stringify(payload), {
    status,
    contentType: 'application/json; charset=utf-8',
    headers: { 'Cache-Control': 'no-store' },
  });
}

async function resolveRepo(session) {
  const repo = typeof session === 'string' ? session.trim() : '';
  if (!repo) {
    return { error: 'no-workspace', status: 404, message: 'No active workspace folder.' };
  }
  try {
    await access(resolve(repo, 'system'));
    return { repo };
  } catch {
    return { error: 'no-model', status: 404, repo, message: 'No system/ Ariadne model in this workspace.' };
  }
}

function runRuntime(repo, args, timeoutMs) {
  return new Promise((resolveRun) => {
    execFile(
      PYTHON,
      [RUNTIME, '--repo', repo, '--json', ...args],
      {
        cwd: repo,
        maxBuffer: MAX_OUTPUT_BYTES,
        timeout: timeoutMs,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      },
      (error, stdout, stderr) => {
        const code = error === null ? 0 : typeof error?.code === 'number' ? error.code : 1;
        resolveRun({ code, stdout: stdout || '', stderr: stderr || '' });
      },
    );
  });
}

async function answerWithRuntime(repo, args, timeoutMs, okCodes = [0], badRequestCodes = []) {
  const result = await runRuntime(repo, args, timeoutMs);
  if (!okCodes.includes(result.code)) {
    const badRequest = badRequestCodes.includes(result.code);
    const message = (result.stderr || result.stdout).trim();
    return jsonResponse(badRequest ? 400 : 500, {
      error: badRequest ? 'bad-disposition' : 'runtime-failed',
      repo,
      message: message.slice(-4000) || `ariadne ${args[0]} exited ${result.code}`,
    });
  }
  try {
    const payload = JSON.parse(result.stdout);
    payload.repo = repo;
    return jsonResponse(200, payload);
  } catch {
    return jsonResponse(500, {
      error: 'invalid-json',
      repo,
      message: `ariadne ${args[0]} produced no JSON (exit ${result.code})`,
    });
  }
}

let dispositionQueue = Promise.resolve();
function serializeDisposition(fn) {
  const next = dispositionQueue.then(fn, fn);
  dispositionQueue = next.catch(() => {});
  return next;
}

const app = new SidecarApp();

app.page('/', () => {
  const htmlPath = join(DIST_DIR, 'index.html');
  if (!existsSync(htmlPath)) {
    return new Response('Ariadne UI bundle not built.', { status: 500, contentType: 'text/plain' });
  }
  return new Response(readFileSync(htmlPath, 'utf-8'), {
    contentType: 'text/html; charset=utf-8',
    headers: { 'Cache-Control': 'no-store' },
  });
});

const assetsDir = join(DIST_DIR, 'assets');
if (existsSync(assetsDir)) {
  for (const file of readdirSync(assetsDir)) {
    const fullPath = join(assetsDir, file);
    const contentType = file.endsWith('.js')
      ? 'application/javascript; charset=utf-8'
      : file.endsWith('.css')
        ? 'text/css; charset=utf-8'
        : 'application/octet-stream';
    app.page(`/assets/${file}`, () => new Response(readFileSync(fullPath), { contentType }));
  }
}

app.api('/ariadne/model.json', async (data) => {
  const target = await resolveRepo(data.session);
  if (target.error) return jsonResponse(target.status, target);
  return answerWithRuntime(target.repo, ['json'], MODEL_TIMEOUT_MS);
}, 'GET');

app.api('/ariadne/health.json', async (data) => {
  const target = await resolveRepo(data.session);
  if (target.error) return jsonResponse(target.status, target);
  return answerWithRuntime(target.repo, ['health'], HEALTH_TIMEOUT_MS, [0, 1, 3]);
}, 'GET');

app.api('/ariadne/changes.json', async (data) => {
  const target = await resolveRepo(data.session);
  if (target.error) return jsonResponse(target.status, target);
  const scope = data.scope === 'task' ? 'task' : 'worktree';
  const args = ['impact', '--scope', scope];
  if (scope === 'worktree') {
    args.push('--evidence');
  }
  if (typeof data.report === 'string' && data.report.length > 0) {
    args.push('--report', data.report);
  }
  return answerWithRuntime(target.repo, args, IMPACT_TIMEOUT_MS);
}, 'GET');

app.api('/ariadne/anchor.json', async (data) => {
  const anchor = typeof data.anchor === 'string' ? data.anchor.trim() : '';
  if (!anchor) {
    return jsonResponse(400, { error: 'bad-anchor', message: 'The anchor query parameter is required.' });
  }
  const target = await resolveRepo(data.session);
  if (target.error) return jsonResponse(target.status, target);
  return answerWithRuntime(target.repo, ['anchor', '--', anchor], ANCHOR_TIMEOUT_MS);
}, 'GET');

app.api('/ariadne/disposition.json', async (data) => {
  const target = await resolveRepo(data.session);
  if (target.error) return jsonResponse(target.status, target);

  const report = typeof data.report === 'string' ? data.report.trim() : '';
  const hasItem = data.item !== undefined;
  const hasItems = data.items !== undefined;
  const item = typeof data.item === 'string' ? data.item.trim() : '';
  const scope = data.scope === undefined ? 'task' : data.scope;
  const clear = data.clear === true;
  const status = typeof data.status === 'string' ? data.status.trim() : '';
  const note = typeof data.note === 'string' ? data.note : '';

  if (scope !== 'task' && scope !== 'worktree') {
    return jsonResponse(400, { error: 'bad-disposition', message: 'The scope must be task or worktree.' });
  }
  if (report.includes('\0') || item.includes('\0') || note.includes('\0')) {
    return jsonResponse(400, { error: 'bad-disposition', message: 'A report, item, or note cannot contain a NUL byte.' });
  }
  if (!report || hasItem === hasItems) {
    return jsonResponse(400, { error: 'bad-disposition', message: 'A report id and exactly one of item or items are required.' });
  }

  const items = [];
  if (hasItems) {
    if (!Array.isArray(data.items) || data.items.length === 0 || data.items.length > 500) {
      return jsonResponse(400, { error: 'bad-disposition', message: 'items must be a non-empty list of at most 500 items.' });
    }
    for (const entry of data.items) {
      const key = typeof entry === 'string' ? entry.trim() : '';
      if (!REVIEW_ITEM.test(key) || key.length > 300 || key.includes('\0')) {
        return jsonResponse(400, { error: 'bad-disposition', message: 'Invalid review item.' });
      }
      items.push(key);
    }
  } else {
    if (!REVIEW_ITEM.test(item) || item.length > 400) {
      return jsonResponse(400, { error: 'bad-disposition', message: 'Invalid review item.' });
    }
    items.push(item);
  }

  if (!clear && !REVIEW_STATUSES.has(status)) {
    return jsonResponse(400, { error: 'bad-disposition', message: 'Invalid disposition status.' });
  }
  if (!clear && status === 'out-of-scope' && !note.trim()) {
    return jsonResponse(400, { error: 'bad-disposition', message: 'Name the owning task or report in the note.' });
  }
  if (note.length > 1000) {
    return jsonResponse(400, { error: 'bad-disposition', message: 'The note is longer than 1000 characters.' });
  }

  const args = [
    'disposition',
    `--report=${report}`,
    `--scope=${scope}`,
    ...items.map((key) => `--item=${key}`),
    `--note=${note}`,
  ];
  if (clear) args.push('--clear');
  else args.push(`--status=${status}`);

  return serializeDisposition(() =>
    answerWithRuntime(target.repo, args, DISPOSITION_TIMEOUT_MS, [0], [2]),
  );
}, 'POST');

app.run();
