# Ariadne Review

**Catch stale UI copy, drifted rules, and silent side effects when coding agents change your Android app.**

A coding agent updates your reading app to keep offline downloads for **30 days** instead of 7.
Your Settings screen still says: *"Downloads expire after 7 days."*
Nobody edited `SettingsScreen.kt` or `strings.xml`, so `git diff` won't warn you — and the mismatch ships.

**Ariadne brings that unchanged sentence back into your code review.**

> **Status:** Standalone Android Alpha (`v0.23.0-alpha`) · Local-only CLI + offline HTML viewer + live plugins for [DeepSeek Harness (DSH)](plugins/dsh/) and [Antigravity](plugins/antigravity/) · Core CLI requires only Git and Python 3.11+ (no Node.js, Android SDK, account, or cloud service).

![Ariadne Changes view showing a 7-to-30-day Kotlin edit linked to the unchanged Settings wording and an open owner question](docs/images/changes-review.png)

---

## How it works

Ariadne keeps a lightweight, human-readable **behavioral map** in `system/` inside your repository. Your coding agent updates the map alongside the code; Ariadne verifies every line anchor against Git and computes what a change actually touches.

```text
  1. Map rules -> screens       2. Run impact on your diff        3. Review offline in browser
  -----------------------       --------------------------        ----------------------------
  system/downloads/cleanup.yaml   ariadne --repo . impact           ariadne --repo . snapshot
  + system/surfaces.yaml          -> flags stale claims             -> .git/ariadne-review.html
                                  -> pulls in untouched UI copy     -> code & string excerpts
                                  -> surfaces missing translations  -> one-click "Copy check"
```

A map entry is small and plain YAML — one behavior, a handful of line-anchored claims, and the screen surfaces that explain it to users:

```yaml
# system/downloads/cleanup.yaml
id: downloads.cleanup
title: Download expiry window
l0: Removes unpinned offline articles after the configured retention window since last open.
files:
  - app/src/main/java/com/example/folio/downloads/DownloadCleanupPolicy.kt
l1:
  - claim: Unpinned downloads expire 7 days after they were last opened by default.
    anchor: app/src/main/java/com/example/folio/downloads/DownloadCleanupPolicy.kt:18-34
surfaces: [S-storage-settings]
```

```yaml
# system/surfaces.yaml
surfaces:
  - id: S-storage-settings
    title: Storage settings
    file: app/src/main/java/com/example/folio/ui/settings/StorageSettingsScreen.kt
    keys:
      - settings_download_cleanup_title
      - settings_download_cleanup_summary
      - settings_download_cleanup_days
```

When someone later changes `DEFAULT_RETENTION_DAYS = 7` to `30` on line 19 — without touching any UI or XML file — `ariadne --repo . impact --scope worktree` immediately tells you **what to re-read** and **which untouched screen copy is affected**:

```text
# change in HEAD (1 files)
# review: 0/2 required answered — still owed: behavior:downloads.cleanup, surface:S-storage-settings

## app/src/main/java/com/example/folio/downloads/DownloadCleanupPolicy.kt · 19 · 1 anchored · 0 in scope

   downloads.cleanup  Download expiry window
      confidence: direct
      re-read claim 1: Unpinned downloads expire 7 days after they were last opened by default.
                       (app/src/main/java/com/example/folio/downloads/DownloadCleanupPolicy.kt:18-34)

## surfaces that describe this behavior (1)

   [ ] S-storage-settings  Storage settings
       app/src/main/java/com/example/folio/ui/settings/StorageSettingsScreen.kt
       keys: settings_download_cleanup_title, settings_download_cleanup_summary, settings_download_cleanup_days
```

---

## Try it in 60 seconds

### Option 1: Open the offline browser demo (no installation)

This repository includes [`demo.html`](demo.html), a self-contained offline review page built from a fictional Android reading app. It makes zero network requests.

```sh
git clone https://github.com/simbolmina/ariadne-review.git
cd ariadne-review
```

Open `demo.html` directly in any browser (e.g., `open demo.html` on macOS or `xdg-open demo.html` on Linux).

Inside the demo, look at three things:
1. **Changes** *(shown above)* — The edit from `7` to `30` days in `DownloadCleaner.kt` pulls in the unchanged Settings screen wording (`"Downloads expire after 7 days."`), its `strings.xml` / `values-es/strings.xml` resources, and the open owner decision (`D-001`). Click **Copy check** to see the grounded prompt generated for a coding agent.
2. **Tasks** — An example completed report (`R-001`) showing how Ariadne separates automated checks (unit tests passed) from remaining manual QA (confirming the wording on a phone):

   ![Ariadne Tasks view showing unit tests passed separately from pending manual phone QA](docs/images/tasks-example.png)

3. **Findings** — A disputed issue (`F-001`) whose proposed fix would break warm offline replays. Notice that Ariadne offers **Copy investigation** (with the objection included) alongside the anchored code excerpt rather than blindly telling an agent to delete the cache:

   ![Ariadne Findings view showing a disputed finding with Copy investigation and an inline code excerpt](docs/images/findings-disputed.png)

### Option 2: Run the CLI hands-on with the companion Android demo repo

Want to edit a real Kotlin file and watch `impact` and `snapshot` respond live? Try the companion sandbox repository:
**[simbolmina/ariadne-demo-android](https://github.com/simbolmina/ariadne-demo-android)** (Folio Reader — no Android SDK or Gradle build required).

---

## Install the CLI

Install Ariadne **outside** your Android repository. Your Android repository only holds YAML data in `system/` — Ariadne never executes code from the target repository.

**Requirements:** Git and Python 3.11+ (installs only `PyYAML>=6.0`).

```sh
git clone https://github.com/simbolmina/ariadne-review.git
cd ariadne-review
python3 -m venv .venv
.venv/bin/pip install .
```

Verify the installation:

```sh
.venv/bin/ariadne version
```

> **Tip:** Add `ariadne-review/.venv/bin` to your `PATH` (or symlink `.venv/bin/ariadne` into `~/.local/bin`) so you can run `ariadne` from any repository without typing the full path.

---

## Quickstart on your Android project

### 1. Initialize the map

In your Android Git repository (must have at least one commit):

```sh
cd /path/to/your-android-app
/path/to/ariadne-review/.venv/bin/ariadne --repo . init
```

- If your project has multiple Android modules, specify which one to track:
  `ariadne --repo . init --module app` (or `--strings-file app/src/main/res/values/strings.xml`).
- `init` only creates missing files under `system/` (`model.yaml`, `surfaces.yaml`, `findings.yaml`, `decisions.yaml`, `reports/`). It never modifies your existing code, skills, or rules.

### 2. Map your first rule with your coding agent

Give your coding agent [`docs/agent-instructions.md`](docs/agent-instructions.md) and ask it to map one important rule and the screen wording that describes it. Follow [`docs/guide.md`](docs/guide.md) for the full one-page walkthrough.

### 3. Everyday review loop

After you or your agent edit the codebase:

```sh
# 1. See affected rules, unchanged screen wording, and unmapped gaps
ariadne --repo . impact --scope worktree

# 2. Generate a local, read-only HTML review page (stored in .git/ so git status stays clean)
ariadne --repo . snapshot

# 3. After reading and updating any moved claims/anchors, record your review:
ariadne --repo . stamp <node-id> --pending   # before committing (reopens if files change again)
ariadne --repo . stamp <node-id>             # after committing

# 4. Verify anchors, translations, and authoring hygiene
ariadne --repo . verify
ariadne --repo . lint
```

---

## What Ariadne checks (and refuses to fake)

- **Line-anchored claims & drift repair:** Every claim cites `file:start-end` (and optional enclosing `symbol:`). `verify` catches broken or drifted line anchors; `anchor --remap` and `anchor --fix` repair shifted ranges safely.
- **Android XML resource awareness:** Parses `strings.xml` and `<plurals>` properly — detects multiline value edits, ignores keys inside XML comments, flags duplicate/missing keys, preserves placeholders like `%1$d` without guessing runtime values, and warns on missing translations across `values-*/strings.xml`.
- **Honest blind spots:** `status` and `impact` explicitly list unmodeled files and modules outside coverage. Ariadne never reports an unmapped code change as "clean."
- **Separated trust signals:** Keeps automated structural checks (`verify`), human/agent review stamps (`stamp`), coverage gaps, and manual device QA visibly distinct. `verify` exits `3` (not `0`) when anchors resolve but nodes still need review.
- **Safe agent handoffs:** Generates grounded **Copy check** / **Copy task** prompts with file and line citations. Disputed findings switch to **Copy investigation** and omit the disputed instruction.
- **Private & offline viewer:** `snapshot` embeds only the excerpts needed for the current review into a single read-only HTML file with a strict Content Security Policy and zero network calls.

---

## Core CLI commands

| Command | What it does |
|---|---|
| `ariadne --repo . init` | Initialize missing `system/` map files and detect Android module paths |
| `ariadne --repo . impact --scope worktree` | Show behaviors, re-read claims, linked UI copy, and unmapped gaps for uncommitted edits |
| `ariadne --repo . snapshot` | Generate `.git/ariadne-review.html` for the current worktree (or `--report R-NNN`) |
| `ariadne --repo . verify` | Check anchors, XML keys, translations, reports, and review staleness (exit `0` ok, `1` errors, `3` needs review) |
| `ariadne --repo . lint` | Check authoring hygiene (claim density, comment-only anchors, dangling refs, weak citations) |
| `ariadne --repo . status` | Show modeled vs. unmodeled files per package (blind-spot map) |
| `ariadne --repo . stamp <id> [--pending]` | Record that a node was reviewed against committed (`HEAD`) or uncommitted worktree code |
| `ariadne --repo . anchor --remap --all` | Preview (or `--apply`) line-anchor updates when code shifts without semantic changes |
| `ariadne --repo . report new <slug> --kind <k>` | Create a formal task report (`R-NNN`) for risky changes, findings, or manual QA tracking |
| `ariadne --repo . lock <R-NNN>` | Finalize pending stamps and lock a completed task report to `HEAD` |

Run `ariadne --help` or `ariadne <command> --help` for full options.

---

## Alpha scope & current limitations

This release is intentionally narrow so the core review loop can be tested on real Android projects:

- **One Android module & one base `strings.xml`** (plus its `values-*/strings.xml` translations). Edits in other modules are flagged as outside coverage rather than silently ignored.
- **Kotlin and Java codebases** (`.kt`, `.kts`, `.java` by default).
- **Static offline snapshots:** `ariadne snapshot` captures the current worktree or one selected report. After making edits, re-run `ariadne --repo . snapshot` and refresh the browser tab.
- **Read-only browser viewer:** Recording stamps, dispositions, and reports happens via the CLI (or through your coding agent).

---

## Live plugins (DeepSeek Harness & Antigravity)

If you use **DeepSeek Harness (DSH)** or **Google Antigravity**, this repository also ships ready-to-install live sidebar/pane plugins with the full five-tab viewer (**Changes**, **Tasks**, **Behavior**, **Decisions**, **Findings**) and in-pane disposition controls:

| Plugin | Location | What it adds |
|---|---|---|
| **DeepSeek Harness (DSH)** | [`plugins/dsh/`](plugins/dsh/README.md) | Live right-sidebar tab (`Ctrl+Alt+A` / `Cmd+Alt+A`), prebuilt host & client bundles, and bundled `ariadne.py` runtime |
| **Antigravity** | [`plugins/antigravity/`](plugins/antigravity/README.md) | Live auxiliary sidecar pane, `ariadne` agent skill (`SKILL.md`), repository rules (`AGENTS.md`), and bundled `ariadne.py` runtime |

Both plugins follow the trust boundary of the standalone tool: they execute only their own bundled `ariadne.py` runtime against `system/` YAML data and never run scripts from the opened repository.

---

## Documentation & related links

- **[One-page workflow guide](docs/guide.md)** — Day 1 setup through everyday changes and formal task reports.
- **[Agent instructions](docs/agent-instructions.md)** — Short, copy-pasteable contract to give any coding agent working in a mapped repo.
- **[DeepSeek Harness plugin](plugins/dsh/README.md)** — Live right-sidebar tab for DSH.
- **[Antigravity plugin](plugins/antigravity/README.md)** — Live auxiliary pane, skill, and rules for Antigravity.
- **[Companion Android demo repo (`ariadne-demo-android`)](https://github.com/simbolmina/ariadne-demo-android)** — Small fictional Kotlin app pre-wired with a `system/` map for a 5-minute hands-on trial.

---

## License

Licensed under the **MIT + NO CLAUDE License (`MITNC-1.0` / `LicenseRef-MITNC-1.0`)**. See [LICENSE](LICENSE) for full terms.
