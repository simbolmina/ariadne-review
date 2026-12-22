# Ariadne · Agent Instructions

Give these instructions to any coding agent working in a repository with an Ariadne map (`system/`).

---

This repository uses **Ariadne** (`system/`) to link code rules to the screens and wording that describe them.

## Setup (first visit)

If `system/` is missing, initialize it in this Git repository (must have at least one commit):

```sh
ariadne --repo . init
```

If multiple Android modules exist, ask which one to track and pass `--module <name>`. Never overwrite existing map files, rules, skills, or code.

## Everyday workflow

1. Before editing or after making changes, run:
   ```sh
   ariadne --repo . impact --scope worktree
   ```
2. Read the affected code and any linked screen wording (`surfaces.yaml` and `strings.xml`). Check whether the code, the wording, or both should change.
3. Update only the claims and anchors in `system/` that actually moved. Run `ariadne --repo . anchor --remap --all` first if line numbers shifted.
4. Record your review **only for nodes you actually read and verified** — never enter a commit ID by hand:
   - Uncommitted code (including brand-new nodes): `ariadne --repo . stamp <id> --pending`
   - Committed code (or finalizing a pending review after commit): `ariadne --repo . stamp <id>`
   - If a pending review's files changed again, re-read them and re-stamp; never bypass a digest mismatch.
5. Finish with:
   ```sh
   ariadne --repo . verify
   ariadne --repo . lint
   ```
   Fix every error and report warnings honestly. Exit code `3` from `verify` means nodes still need review and is not clean.

## Risky changes and closing findings

When closing a finding, making a risky change, or working in a repository that uses formal task reports:

1. Select or create a report explicitly (`ariadne --repo . report new ...` and pass `--report <id>`).
2. Run `ariadne --repo . impact --scope task --report <id>` and answer every required item via `disposition`.
3. Record what you tested and what still needs manual checking on a device.
4. After committing, run `ariadne --repo . lock <id>`, then `verify` and `lint --report <id>`.

## Hard rules

- **Never invent coverage.** Leave unread files unmapped; an empty map cannot prove translation coverage.
- **Never hand-edit `generated_at`, `stamp`, or `stamp_digest`.** Always use `ariadne stamp`.
- **Never edit `source: owner` invariants, relationship `via` sentences, or domain summaries.** Report conflicts instead.
- **Never delete a node or surface when a feature is removed.** Retire it with `status: retired` and `retired_by: R-NNN`.
- **Never guess runtime placeholder values** (keep `%1$d` as written).
