/**
 * Ariadne host half.
 *
 * Two boundaries this file must keep:
 *
 * 1. **Trust.** The pane never runs code from the workspace. It runs the
 *    runtime that ships inside this package (`runtime/ariadne.py`) against the
 *    workspace's model *data* (`system/`). Opening a repository therefore reads
 *    YAML and calls Git; it does not execute anything the repository supplies.
 *
 * 2. **Admission.** Custom Web routes are dispatched by the webserver before
 *    DSH's `/api` fence. Every route here applies `connection.requestRejection`
 *    first, so an Ariadne route answers the same Host/Origin/auth questions as
 *    DSH's protected API — and fails closed when Connection is absent.
 *
 * No model-facing tools and no prompt section on purpose: this is the
 * developer's surface, not another thing the agent has to consult.
 */
import type { Context } from '@deepseek-ai/cordis'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { execFile } from 'node:child_process'
import { access } from 'node:fs/promises'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'ariadne'
export const inject = ['webServer', 'sessions', 'connection']

const RUNTIME = fileURLToPath(new URL('../runtime/ariadne.py', import.meta.url))
const MODEL_TIMEOUT_MS = 30_000
const HEALTH_TIMEOUT_MS = 60_000
const IMPACT_TIMEOUT_MS = 60_000
const ANCHOR_TIMEOUT_MS = 15_000
const DISPOSITION_TIMEOUT_MS = 30_000
const MAX_OUTPUT_BYTES = 32 * 1024 * 1024
const MAX_BODY_BYTES = 16 * 1024

export interface Config {
  /** Optional fallback when a request carries no session; normally unset. */
  repo?: string
  /** Python interpreter for the trusted runtime (default: python3, or `$ARIADNE_PYTHON`). */
  python?: string
}

type RepoResult =
  | { repo: string; error?: undefined }
  | { repo?: string; error: 'no-workspace' | 'no-model' }

interface RunResult {
  /** Process exit code, or 1 when the interpreter itself failed. */
  code: number
  stdout: string
  stderr: string
}

interface ConnectionGuard {
  /** DSH's Host/Origin fence plus browser authentication; undefined means admitted. */
  requestRejection(request: { headers: IncomingMessage['headers'] }): number | undefined
}

/** Fail closed: no Connection service means no admission policy to prove. */
function admitted(ctx: Context, req: IncomingMessage, res: ServerResponse): boolean {
  const connection = (ctx as unknown as { connection?: ConnectionGuard }).connection
  if (connection === undefined) {
    sendJson(res, 503, { error: 'no-admission', message: 'Ariadne requires the DSH Connection service to admit requests.' })
    return false
  }
  const rejection = connection.requestRejection({ headers: req.headers })
  if (rejection === undefined) return true
  res.writeHead(rejection, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' })
  res.end(rejection === 401 ? 'unauthorized' : 'forbidden')
  return false
}

function runRuntime(
  repo: string,
  args: string[],
  timeoutMs: number,
  python: string,
  signal?: AbortSignal,
): Promise<RunResult> {
  return new Promise(resolveRun => {
    const child = execFile(
      python,
      [RUNTIME, '--repo', repo, '--json', ...args],
      {
        cwd: repo,
        maxBuffer: MAX_OUTPUT_BYTES,
        timeout: timeoutMs,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      },
      (error, stdout, stderr) => {
        signal?.removeEventListener('abort', onAbort)
        const raw = error as { code?: number | string } | null
        const code = error === null ? 0 : typeof raw?.code === 'number' ? raw.code : 1
        resolveRun({ code, stdout: stdout || '', stderr: stderr || '' })
      },
    )
    const onAbort = () => { child.kill('SIGTERM') }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

/** A model workspace is data: a `system/` directory. No executable is required. */
async function isModelWorkspace(repo: string): Promise<boolean> {
  try {
    await access(resolve(repo, 'system'))
    return true
  } catch {
    return false
  }
}

async function repoFor(ctx: Context, config: Config, url: URL): Promise<RepoResult> {
  const sessionParam = url.searchParams.get('session')
  // A named session is authoritative: an unknown session or one without a
  // workspace is `no-workspace`, never the configured fallback repo. Only a
  // request that names no session at all may use `config.repo`.
  const candidate = sessionParam !== null
    ? ctx.sessions.get(sessionParam as SessionId)?.header.cwd
    : config?.repo
  if (candidate === undefined || candidate.length === 0) return { error: 'no-workspace' }
  const repo = resolve(candidate)
  if (!(await isModelWorkspace(repo))) return { repo, error: 'no-model' }
  return { repo }
}

function send(res: ServerResponse, status: number, type: string, body: string): void {
  res.writeHead(status, { 'content-type': type, 'cache-control': 'no-store' })
  res.end(body)
}

function sendJson(res: ServerResponse, status: number, value: unknown): void {
  send(res, status, 'application/json; charset=utf-8', JSON.stringify(value))
}

function sendRepoFailure(res: ServerResponse, target: RepoResult): void {
  if (target.error === 'no-workspace') {
    sendJson(res, 400, {
      error: 'no-workspace',
      message: 'This session has no workspace directory, so Ariadne has nothing to read.',
    })
    return
  }
  sendJson(res, 404, {
    error: 'no-model',
    repo: target.repo,
    message: `No Ariadne model in ${target.repo}. Expected a system/ directory.`,
  })
}

// Two pane clicks can arrive together. The runtime recomputes and rewrites the
// same report, so the host serializes the mutation instead of letting the
// read-modify-write race lose one answer.
let dispositionQueue: Promise<void> = Promise.resolve()

function serializeDisposition(task: () => Promise<void>): Promise<void> {
  const run = dispositionQueue.then(task, task)
  dispositionQueue = run.catch(() => {})
  return run
}

const REVIEW_STATUSES = new Set(['updated', 'unaffected', 'needs-owner-decision', 'needs-model-coverage', 'out-of-scope'])
const REVIEW_ITEM = /^(?:behavior|surface|missing-surface|gap|area):.+$/

interface BodyResult {
  body?: Record<string, unknown>
  error?: { status: number; message: string }
}

/** Read a small JSON object; a pane write never needs more than a line of prose. */
async function readJsonBody(req: IncomingMessage): Promise<BodyResult> {
  const chunks: Buffer[] = []
  let size = 0
  try {
    for await (const chunk of req) {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk as string)
      size += buffer.length
      if (size > MAX_BODY_BYTES) {
        return { error: { status: 413, message: `the request body is larger than ${MAX_BODY_BYTES} bytes` } }
      }
      chunks.push(buffer)
    }
  } catch {
    return { error: { status: 400, message: 'the request body could not be read' } }
  }
  const text = Buffer.concat(chunks).toString('utf8').trim()
  if (text.length === 0) return { error: { status: 400, message: 'a JSON body is required' } }
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    return { error: { status: 400, message: 'the request body is not valid JSON' } }
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return { error: { status: 400, message: 'the request body must be a JSON object' } }
  }
  return { body: value as Record<string, unknown> }
}

/**
 * Run one runtime command and answer with its JSON, or a truthful failure.
 *
 * `okCodes` exists because `verify` (the health route) communicates state
 * through its exit code: 0 ok, 1 model errors, 3 needs review. Those are
 * successful reports about a model, not route failures. Any other code is a
 * failure and never becomes a 200.
 */
async function answerWithRuntime(
  res: ServerResponse,
  repo: string,
  args: string[],
  timeoutMs: number,
  python: string,
  okCodes: readonly number[] = [0],
  badRequestCodes: readonly number[] = [],
): Promise<void> {
  // A closed client socket (tab switch, retry) must not leave Python + git
  // running against a dead response.
  const controller = new AbortController()
  res.on('close', () => {
    if (!res.writableEnded) controller.abort()
  })
  const result = await runRuntime(repo, args, timeoutMs, python, controller.signal)
  if (!okCodes.includes(result.code)) {
    const message = (result.stderr || result.stdout).trim()
    const badRequest = badRequestCodes.includes(result.code)
    sendJson(res, badRequest ? 400 : 500, {
      error: badRequest ? 'bad-disposition' : 'runtime-failed',
      repo,
      message: message.slice(-4000) || `ariadne ${args[0]} exited ${result.code}`,
    })
    return
  }
  const body = result.stdout
  try {
    const payload = JSON.parse(body) as Record<string, unknown>
    payload.repo = repo
    sendJson(res, 200, payload)
  } catch {
    // `health` writes its JSON preamble and exits 1/3 through the same stdout
    // path, so a non-JSON body here is a real format failure.
    sendJson(res, 500, {
      error: 'invalid-json',
      repo,
      message: `ariadne ${args[0]} produced no JSON (exit ${result.code})`,
    })
  }
}

export function apply(ctx: Context, config: Config): void {
  const python = config?.python ?? process.env.ARIADNE_PYTHON ?? 'python3'

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/ariadne/model.json',
    async handler(req, res) {
      if (!admitted(ctx, req, res)) return
      const target = await repoFor(ctx, config, new URL(req.url ?? '/', 'http://local'))
      if (target.error !== undefined) return sendRepoFailure(res, target)
      await answerWithRuntime(res, target.repo, ['json'], MODEL_TIMEOUT_MS, python)
    },
  }), 'ariadne: model route')

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/ariadne/health.json',
    async handler(req, res) {
      if (!admitted(ctx, req, res)) return
      const target = await repoFor(ctx, config, new URL(req.url ?? '/', 'http://local'))
      if (target.error !== undefined) return sendRepoFailure(res, target)
      await answerWithRuntime(res, target.repo, ['health'], HEALTH_TIMEOUT_MS, python, [0, 1, 3])
    },
  }), 'ariadne: health route')

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/ariadne/changes.json',
    async handler(req, res) {
      if (!admitted(ctx, req, res)) return
      const url = new URL(req.url ?? '/', 'http://local')
      const target = await repoFor(ctx, config, url)
      if (target.error !== undefined) return sendRepoFailure(res, target)

      const scope = url.searchParams.get('scope') === 'task' ? 'task' : 'worktree'
      const args = ['impact', '--scope', scope]
      if (scope === 'worktree') args.push('--evidence')
      const report = url.searchParams.get('report')
      if (report !== null && report.length > 0) args.push('--report', report)
      await answerWithRuntime(res, target.repo, args, IMPACT_TIMEOUT_MS, python)
    },
  }), 'ariadne: changes route')

  // Writing a disposition is the one Ariadne operation that mutates workspace
  // data. It is a POST, admitted like every read, and the runtime re-derives the
  // impact before accepting an item, so the browser cannot invent a review item.
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/ariadne/disposition.json',
    async handler(req, res) {
      if (!admitted(ctx, req, res)) return
      if (req.method !== 'POST') {
        sendJson(res, 405, { error: 'method-not-allowed', message: 'Use POST to record a review disposition.' })
        return
      }
      const url = new URL(req.url ?? '/', 'http://local')
      const parsed = await readJsonBody(req)
      if (parsed.error !== undefined) {
        sendJson(res, parsed.error.status, { error: 'bad-disposition', message: parsed.error.message })
        return
      }
      const body = parsed.body ?? {}
      const report = typeof body.report === 'string' ? body.report.trim() : ''
      const hasItem = body.item !== undefined
      const hasItems = body.items !== undefined
      const item = typeof body.item === 'string' ? body.item.trim() : ''
      const scope = body.scope === undefined ? 'task' : body.scope
      const clear = body.clear === true
      const status = typeof body.status === 'string' ? body.status.trim() : ''
      const note = typeof body.note === 'string' ? body.note : ''
      if (scope !== 'task' && scope !== 'worktree') {
        sendJson(res, 400, { error: 'bad-disposition', message: 'The scope must be task or worktree.' })
        return
      }
      if (report.includes('\0') || item.includes('\0') || note.includes('\0')) {
        sendJson(res, 400, { error: 'bad-disposition', message: 'A report, item, or note cannot contain a NUL byte.' })
        return
      }
      if (report.length === 0) {
        sendJson(res, 400, { error: 'bad-disposition', message: 'A report id is required.' })
        return
      }
      if (hasItem === hasItems) {
        sendJson(res, 400, { error: 'bad-disposition', message: 'Pass exactly one of item or items.' })
        return
      }
      // A group write shares one status and note across every item; the runtime
      // re-derives the impact and rejects the whole write on one unknown item.
      const items: string[] = []
      if (hasItems) {
        if (!Array.isArray(body.items) || body.items.length === 0 || body.items.length > 500) {
          sendJson(res, 400, {
            error: 'bad-disposition',
            message: 'The items must be a non-empty list of at most 500 review items.',
          })
          return
        }
        for (const entry of body.items) {
          const key = typeof entry === 'string' ? entry.trim() : ''
          if (!REVIEW_ITEM.test(key) || key.length > 300 || key.includes('\0')) {
            sendJson(res, 400, {
              error: 'bad-disposition',
              message: 'Each item must be behavior:<id>, surface:<id>, area:<id>, missing-surface:<path>, or gap:<path> of at most 300 characters.',
            })
            return
          }
          items.push(key)
        }
      } else {
        if (!REVIEW_ITEM.test(item) || item.length > 400) {
          sendJson(res, 400, {
            error: 'bad-disposition',
            message: 'The item must be behavior:<id>, surface:<id>, area:<id>, missing-surface:<path>, or gap:<path>.',
          })
          return
        }
        items.push(item)
      }
      if (!clear && !REVIEW_STATUSES.has(status)) {
        sendJson(res, 400, {
          error: 'bad-disposition',
          message: 'The status must be updated, unaffected, needs-owner-decision, needs-model-coverage, or out-of-scope.',
        })
        return
      }
      if (!clear && status === 'out-of-scope' && !note.trim()) {
        sendJson(res, 400, { error: 'bad-disposition', message: 'Name the owning task or report in the note.' })
        return
      }
      if (note.length > 1000) {
        sendJson(res, 400, { error: 'bad-disposition', message: 'The note is longer than 1000 characters.' })
        return
      }
      const target = await repoFor(ctx, config, url)
      if (target.error !== undefined) return sendRepoFailure(res, target)
      const args = [
        'disposition',
        `--report=${report}`,
        `--scope=${scope}`,
        ...items.map((key) => `--item=${key}`),
        `--note=${note}`,
      ]
      if (clear) args.push('--clear')
      else args.push(`--status=${status}`)
      await serializeDisposition(() => answerWithRuntime(res, target.repo, args, DISPOSITION_TIMEOUT_MS, python, [0], [2]))
    },
  }), 'ariadne: disposition route')

  // The pane reads evidence through the same trusted runtime as everything
  // else. The anchor is data, so a missing file or an out-of-range line is a
  // payload (`exists: false`), not a 500.
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/ariadne/anchor.json',
    async handler(req, res) {
      if (!admitted(ctx, req, res)) return
      const url = new URL(req.url ?? '/', 'http://local')
      const anchor = (url.searchParams.get('anchor') ?? '').trim()
      if (anchor.length === 0) {
        sendJson(res, 400, { error: 'bad-anchor', message: 'The anchor query parameter is required.' })
        return
      }
      const target = await repoFor(ctx, config, url)
      if (target.error !== undefined) return sendRepoFailure(res, target)
      await answerWithRuntime(res, target.repo, ['anchor', '--', anchor], ANCHOR_TIMEOUT_MS, python)
    },
  }), 'ariadne: anchor route')

  ctx.logger?.info?.('ariadne: trusted runtime at %s', RUNTIME)
}
