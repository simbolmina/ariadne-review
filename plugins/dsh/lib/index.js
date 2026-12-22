import { execFile } from "node:child_process";
import { access } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
//#region src/index.ts
const name = "ariadne";
const inject = [
	"webServer",
	"sessions",
	"connection"
];
const RUNTIME = fileURLToPath(new URL("../runtime/ariadne.py", import.meta.url));
const MODEL_TIMEOUT_MS = 3e4;
const HEALTH_TIMEOUT_MS = 6e4;
const IMPACT_TIMEOUT_MS = 6e4;
const ANCHOR_TIMEOUT_MS = 15e3;
const DISPOSITION_TIMEOUT_MS = 3e4;
const MAX_OUTPUT_BYTES = 32 * 1024 * 1024;
const MAX_BODY_BYTES = 16 * 1024;
/** Fail closed: no Connection service means no admission policy to prove. */
function admitted(ctx, req, res) {
	const connection = ctx.connection;
	if (connection === void 0) {
		sendJson(res, 503, {
			error: "no-admission",
			message: "Ariadne requires the DSH Connection service to admit requests."
		});
		return false;
	}
	const rejection = connection.requestRejection({ headers: req.headers });
	if (rejection === void 0) return true;
	res.writeHead(rejection, {
		"content-type": "text/plain; charset=utf-8",
		"cache-control": "no-store"
	});
	res.end(rejection === 401 ? "unauthorized" : "forbidden");
	return false;
}
function runRuntime(repo, args, timeoutMs, python, signal) {
	return new Promise((resolveRun) => {
		const child = execFile(python, [
			RUNTIME,
			"--repo",
			repo,
			"--json",
			...args
		], {
			cwd: repo,
			maxBuffer: MAX_OUTPUT_BYTES,
			timeout: timeoutMs,
			env: {
				...process.env,
				PYTHONIOENCODING: "utf-8"
			}
		}, (error, stdout, stderr) => {
			signal?.removeEventListener("abort", onAbort);
			const raw = error;
			resolveRun({
				code: error === null ? 0 : typeof raw?.code === "number" ? raw.code : 1,
				stdout: stdout || "",
				stderr: stderr || ""
			});
		});
		const onAbort = () => {
			child.kill("SIGTERM");
		};
		signal?.addEventListener("abort", onAbort, { once: true });
	});
}
/** A model workspace is data: a `system/` directory. No executable is required. */
async function isModelWorkspace(repo) {
	try {
		await access(resolve(repo, "system"));
		return true;
	} catch {
		return false;
	}
}
async function repoFor(ctx, config, url) {
	const sessionParam = url.searchParams.get("session");
	const candidate = sessionParam !== null ? ctx.sessions.get(sessionParam)?.header.cwd : config?.repo;
	if (candidate === void 0 || candidate.length === 0) return { error: "no-workspace" };
	const repo = resolve(candidate);
	if (!await isModelWorkspace(repo)) return {
		repo,
		error: "no-model"
	};
	return { repo };
}
function send(res, status, type, body) {
	res.writeHead(status, {
		"content-type": type,
		"cache-control": "no-store"
	});
	res.end(body);
}
function sendJson(res, status, value) {
	send(res, status, "application/json; charset=utf-8", JSON.stringify(value));
}
function sendRepoFailure(res, target) {
	if (target.error === "no-workspace") {
		sendJson(res, 400, {
			error: "no-workspace",
			message: "This session has no workspace directory, so Ariadne has nothing to read."
		});
		return;
	}
	sendJson(res, 404, {
		error: "no-model",
		repo: target.repo,
		message: `No Ariadne model in ${target.repo}. Expected a system/ directory.`
	});
}
let dispositionQueue = Promise.resolve();
function serializeDisposition(task) {
	const run = dispositionQueue.then(task, task);
	dispositionQueue = run.catch(() => {});
	return run;
}
const REVIEW_STATUSES = new Set([
	"updated",
	"unaffected",
	"needs-owner-decision",
	"needs-model-coverage",
	"out-of-scope"
]);
const REVIEW_ITEM = /^(?:behavior|surface|missing-surface|gap|area):.+$/;
/** Read a small JSON object; a pane write never needs more than a line of prose. */
async function readJsonBody(req) {
	const chunks = [];
	let size = 0;
	try {
		for await (const chunk of req) {
			const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
			size += buffer.length;
			if (size > MAX_BODY_BYTES) return { error: {
				status: 413,
				message: `the request body is larger than ${MAX_BODY_BYTES} bytes`
			} };
			chunks.push(buffer);
		}
	} catch {
		return { error: {
			status: 400,
			message: "the request body could not be read"
		} };
	}
	const text = Buffer.concat(chunks).toString("utf8").trim();
	if (text.length === 0) return { error: {
		status: 400,
		message: "a JSON body is required"
	} };
	let value;
	try {
		value = JSON.parse(text);
	} catch {
		return { error: {
			status: 400,
			message: "the request body is not valid JSON"
		} };
	}
	if (value === null || typeof value !== "object" || Array.isArray(value)) return { error: {
		status: 400,
		message: "the request body must be a JSON object"
	} };
	return { body: value };
}
/**
* Run one runtime command and answer with its JSON, or a truthful failure.
*
* `okCodes` exists because `verify` (the health route) communicates state
* through its exit code: 0 ok, 1 model errors, 3 needs review. Those are
* successful reports about a model, not route failures. Any other code is a
* failure and never becomes a 200.
*/
async function answerWithRuntime(res, repo, args, timeoutMs, python, okCodes = [0], badRequestCodes = []) {
	const controller = new AbortController();
	res.on("close", () => {
		if (!res.writableEnded) controller.abort();
	});
	const result = await runRuntime(repo, args, timeoutMs, python, controller.signal);
	if (!okCodes.includes(result.code)) {
		const message = (result.stderr || result.stdout).trim();
		const badRequest = badRequestCodes.includes(result.code);
		sendJson(res, badRequest ? 400 : 500, {
			error: badRequest ? "bad-disposition" : "runtime-failed",
			repo,
			message: message.slice(-4e3) || `ariadne ${args[0]} exited ${result.code}`
		});
		return;
	}
	const body = result.stdout;
	try {
		const payload = JSON.parse(body);
		payload.repo = repo;
		sendJson(res, 200, payload);
	} catch {
		sendJson(res, 500, {
			error: "invalid-json",
			repo,
			message: `ariadne ${args[0]} produced no JSON (exit ${result.code})`
		});
	}
}
function apply(ctx, config) {
	const python = config?.python ?? process.env.ARIADNE_PYTHON ?? "python3";
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: "/ariadne/model.json",
		async handler(req, res) {
			if (!admitted(ctx, req, res)) return;
			const target = await repoFor(ctx, config, new URL(req.url ?? "/", "http://local"));
			if (target.error !== void 0) return sendRepoFailure(res, target);
			await answerWithRuntime(res, target.repo, ["json"], MODEL_TIMEOUT_MS, python);
		}
	}), "ariadne: model route");
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: "/ariadne/health.json",
		async handler(req, res) {
			if (!admitted(ctx, req, res)) return;
			const target = await repoFor(ctx, config, new URL(req.url ?? "/", "http://local"));
			if (target.error !== void 0) return sendRepoFailure(res, target);
			await answerWithRuntime(res, target.repo, ["health"], HEALTH_TIMEOUT_MS, python, [
				0,
				1,
				3
			]);
		}
	}), "ariadne: health route");
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: "/ariadne/changes.json",
		async handler(req, res) {
			if (!admitted(ctx, req, res)) return;
			const url = new URL(req.url ?? "/", "http://local");
			const target = await repoFor(ctx, config, url);
			if (target.error !== void 0) return sendRepoFailure(res, target);
			const scope = url.searchParams.get("scope") === "task" ? "task" : "worktree";
			const args = [
				"impact",
				"--scope",
				scope
			];
			if (scope === "worktree") args.push("--evidence");
			const report = url.searchParams.get("report");
			if (report !== null && report.length > 0) args.push("--report", report);
			await answerWithRuntime(res, target.repo, args, IMPACT_TIMEOUT_MS, python);
		}
	}), "ariadne: changes route");
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: "/ariadne/disposition.json",
		async handler(req, res) {
			if (!admitted(ctx, req, res)) return;
			if (req.method !== "POST") {
				sendJson(res, 405, {
					error: "method-not-allowed",
					message: "Use POST to record a review disposition."
				});
				return;
			}
			const url = new URL(req.url ?? "/", "http://local");
			const parsed = await readJsonBody(req);
			if (parsed.error !== void 0) {
				sendJson(res, parsed.error.status, {
					error: "bad-disposition",
					message: parsed.error.message
				});
				return;
			}
			const body = parsed.body ?? {};
			const report = typeof body.report === "string" ? body.report.trim() : "";
			const hasItem = body.item !== void 0;
			const hasItems = body.items !== void 0;
			const item = typeof body.item === "string" ? body.item.trim() : "";
			const scope = body.scope === void 0 ? "task" : body.scope;
			const clear = body.clear === true;
			const status = typeof body.status === "string" ? body.status.trim() : "";
			const note = typeof body.note === "string" ? body.note : "";
			if (scope !== "task" && scope !== "worktree") {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "The scope must be task or worktree."
				});
				return;
			}
			if (report.includes("\0") || item.includes("\0") || note.includes("\0")) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "A report, item, or note cannot contain a NUL byte."
				});
				return;
			}
			if (report.length === 0) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "A report id is required."
				});
				return;
			}
			if (hasItem === hasItems) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "Pass exactly one of item or items."
				});
				return;
			}
			const items = [];
			if (hasItems) {
				if (!Array.isArray(body.items) || body.items.length === 0 || body.items.length > 500) {
					sendJson(res, 400, {
						error: "bad-disposition",
						message: "The items must be a non-empty list of at most 500 review items."
					});
					return;
				}
				for (const entry of body.items) {
					const key = typeof entry === "string" ? entry.trim() : "";
					if (!REVIEW_ITEM.test(key) || key.length > 300 || key.includes("\0")) {
						sendJson(res, 400, {
							error: "bad-disposition",
							message: "Each item must be behavior:<id>, surface:<id>, area:<id>, missing-surface:<path>, or gap:<path> of at most 300 characters."
						});
						return;
					}
					items.push(key);
				}
			} else {
				if (!REVIEW_ITEM.test(item) || item.length > 400) {
					sendJson(res, 400, {
						error: "bad-disposition",
						message: "The item must be behavior:<id>, surface:<id>, area:<id>, missing-surface:<path>, or gap:<path>."
					});
					return;
				}
				items.push(item);
			}
			if (!clear && !REVIEW_STATUSES.has(status)) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "The status must be updated, unaffected, needs-owner-decision, needs-model-coverage, or out-of-scope."
				});
				return;
			}
			if (!clear && status === "out-of-scope" && !note.trim()) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "Name the owning task or report in the note."
				});
				return;
			}
			if (note.length > 1e3) {
				sendJson(res, 400, {
					error: "bad-disposition",
					message: "The note is longer than 1000 characters."
				});
				return;
			}
			const target = await repoFor(ctx, config, url);
			if (target.error !== void 0) return sendRepoFailure(res, target);
			const args = [
				"disposition",
				`--report=${report}`,
				`--scope=${scope}`,
				...items.map((key) => `--item=${key}`),
				`--note=${note}`
			];
			if (clear) args.push("--clear");
			else args.push(`--status=${status}`);
			await serializeDisposition(() => answerWithRuntime(res, target.repo, args, DISPOSITION_TIMEOUT_MS, python, [0], [2]));
		}
	}), "ariadne: disposition route");
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: "/ariadne/anchor.json",
		async handler(req, res) {
			if (!admitted(ctx, req, res)) return;
			const url = new URL(req.url ?? "/", "http://local");
			const anchor = (url.searchParams.get("anchor") ?? "").trim();
			if (anchor.length === 0) {
				sendJson(res, 400, {
					error: "bad-anchor",
					message: "The anchor query parameter is required."
				});
				return;
			}
			const target = await repoFor(ctx, config, url);
			if (target.error !== void 0) return sendRepoFailure(res, target);
			await answerWithRuntime(res, target.repo, [
				"anchor",
				"--",
				anchor
			], ANCHOR_TIMEOUT_MS, python);
		}
	}), "ariadne: anchor route");
	ctx.logger?.info?.("ariadne: trusted runtime at %s", RUNTIME);
}
//#endregion
export { apply, inject, name };
