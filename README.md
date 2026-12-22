# Ariadne Review

**A local, human-readable map of how your codebase actually behaves, built for projects where coding agents write most of the code.**

When you stop writing and reading every file yourself, you lose that developer instinct of knowing what else a change might break. Each new agent session starts fresh, so agents quietly break existing features while adding new ones or fixing bugs. Normal markdown docs go stale in a week and nobody trusts them.

**Ariadne** keeps a lightweight, plain-YAML version of your app's behavior right next to the code in `system/`. Your coding agents maintain it alongside code changes, and Ariadne verifies every claim against Git so the map cannot silently rot.

> **[Try the 60-second live browser demo (no install)](https://simbolmina.github.io/ariadne-review/demo.html)**
>
> **Status:** Alpha (`v0.23.0-alpha`) · Local-only CLI + offline HTML viewer + live plugins for [DeepSeek Harness (DSH)](plugins/dsh/) and [Antigravity](plugins/antigravity/) · Requires only Git and Python 3.11+ (no Node.js, Android SDK, account, or cloud service).

![Ariadne Changes view showing a Kotlin edit linked to its recorded claim, unchanged UI wording, and an open owner question](docs/images/changes-review.png)

---

## Why Ariadne works from Day 1

Ariadne was built and refined over 120+ real tasks on a complex ~450-file Android app (220+ mapped Kotlin files, 1,400+ line-anchored claims). It is designed to help both the developer reviewing changes and the coding agents making them.

### 1. Initial mapping doubles as a real code audit

You do not need to map your entire repository up front. Start by asking your coding agent to map **one complex or fragile subsystem** into `system/`.

Because every claim, invariant, and failure mode must cite real `file:start-end` lines (never guesses from filenames), initial mapping forces the agent to actually read the implementation end to end. You walk away on Day 1 with:
- A plain-English map of how that subsystem actually works, in execution order
- An honest blind-spot report (`ariadne status`) showing what is mapped vs. what is still uncovered
- A concrete list of bugs, contradictions, and hidden edge cases found along the way

### 2. Findings turn mapping discoveries into a safe backlog

While mapping existing code or reviewing later changes, agents routinely spot real problems: subtle bugs, duplicated logic, silent edge cases, or mismatches between code and user-facing copy.

Instead of letting those observations disappear in chat history, Ariadne logs them in `system/findings.yaml` with severity, scope (`code`, `copy`, or `model`), line anchors, and linked behaviors.

Just as importantly, **findings support disputes.** If an agent proposes a fix that is actually risky (for example, "remove the second cache" when that cache keeps offline replays fast), marking `action_status: disputed` with an objection note switches the viewer from **Copy task** to **Copy investigation** and omits the disputed instruction. A future agent gets the context and objection instead of blindly breaking something load-bearing.

![Ariadne Findings view showing a disputed finding with Copy investigation and an inline code excerpt](docs/images/findings-disputed.png)

### 3. Diff-aware impact review (not just UI copy)

Once a subsystem is mapped, running `ariadne --repo . impact --scope worktree` after an edit tells both you and your agent what the diff actually affects:
- **Exact claims, invariants, and failure modes to re-read** on the changed lines
- **Downstream behaviors** that depend on the changed code (`depends_on`)
- **Owner decisions & open questions** (`decisions.yaml`) so an agent does not silently undo a deliberate product choice
- **Open findings near the changed lines**
- **Untouched user-facing copy** (`surfaces.yaml`, Android `strings.xml`, `<plurals>`, and missing `values-*/` translations) that may now be out of sync with the code
- **Explicit blind spots** for changed files outside the map (Ariadne never calls an unmapped diff "clean")

### 4. Separate automated checks from manual QA

Passing unit tests can still hide a broken screen on a real device. Task reports in `system/reports/` keep automated verification, review answers, coverage gaps, and remaining manual QA steps visually separate.

![Ariadne Tasks view showing unit tests passed separately from pending manual phone QA](docs/images/tasks-example.png)

---

## What a behavior map looks like

A node in `system/` models **one behavior**, not one file. It stays small, readable, and anchored to real lines in Git:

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
invariants:
  - text: Pinned articles are never deleted by automatic cleanup.
    anchor: app/src/main/java/com/example/folio/downloads/DownloadCleanupPolicy.kt:29-31
    source: owner
surfaces: [S-storage-settings]
```

And a disputed finding discovered while mapping or reviewing lives in `system/findings.yaml`:

```yaml
# system/findings.yaml
findings:
  - id: F-001
    kind: bug
    severity: medium
    status: open
    scope: code
    nodes: [downloads.cleanup]
    anchor: app/src/main/java/com/example/folio/downloads/OfflineCacheManager.kt:19-28
    text: The warm payload cache keeps stale article bytes after a re-download.
    action: Remove the in-memory payload cache.
    action_status: disputed
    action_note: Removing the cache would break fast offline replays.
```

When someone later changes `DEFAULT_RETENTION_DAYS = 7` to `30` on line 19 without touching any screen or XML file, `ariadne --repo . impact --scope worktree` catches both the stale rule claim and the untouched Settings copy:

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

### Option 1: Open the live browser demo (no installation)

Open the hosted offline demo directly in your browser:
**[https://simbolmina.github.io/ariadne-review/demo.html](https://simbolmina.github.io/ariadne-review/demo.html)**

*(You can also open [`demo.html`](demo.html) directly from a local clone. It makes zero network requests.)*

The demo uses a tiny fictional reading app where a 7-day cleanup rule was changed to 30 days while Settings wording still says 7 days. That small example lets you inspect all three core flows in under a minute:
1. **Changes:** The code edit pulled alongside its recorded claim, the unchanged Settings text, an open owner question (`D-001`), and a **Copy check** button that prepares a grounded follow-up prompt for your agent.
2. **Tasks:** An example completed report (`R-001`) showing unit tests passing separately from a pending phone check.
3. **Findings:** A disputed bug fix (`F-001`) showing how **Copy investigation** includes the objection and inline code excerpt instead of telling an agent to delete the cache.

### Option 2: Try the CLI on the 5-minute sandbox repo

Want to edit a real Kotlin file and run `verify`, `status`, `impact`, and `snapshot` live?
Try **[simbolmina/ariadne-demo-android](https://github.com/simbolmina/ariadne-demo-android)** (no Android SDK or Gradle build required).

---

## Install the CLI

Install Ariadne **outside** your target repository. Your repository only holds plain YAML data in `system/`; Ariadne never executes scripts from the opened repo.

**Requirements:** Git and Python 3.11+ (only dependency: `PyYAML>=6.0`).

### Quick install with `pipx` (one command)

```sh
pipx install git+https://github.com/simbolmina/ariadne-review.git
ariadne version
```

### Or install from a local clone

```sh
git clone https://github.com/simbolmina/ariadne-review.git
cd ariadne-review
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/ariadne version
```

---

## Quickstart on your project

### 1. Initialize the map

In a Git repository that already has at least one commit:

```sh
cd /path/to/your-project
ariadne --repo . init
```

- For multi-module Android repos, confirm which module to track: `ariadne --repo . init --module app` (or `--strings-file app/src/main/res/values/strings.xml`).
- `init` creates only missing files under `system/` (`model.yaml`, `surfaces.yaml`, `findings.yaml`, `decisions.yaml`, `reports/`). It never touches your code, rules, or existing skills.

### 2. Run an initial mapping pass with your coding agent

Give your coding agent [`docs/agent-instructions.md`](docs/agent-instructions.md) and ask it to map one important subsystem (and log any real bugs, contradictions, or gaps it spots into `system/findings.yaml`). See [`docs/guide.md`](docs/guide.md) for the one-page walkthrough.

After the first pass, inspect your coverage and findings backlog:

```sh
ariadne --repo . status           # what is mapped vs. still a blind spot
ariadne --repo . findings --open  # bugs, contradictions, and gaps uncovered during mapping
ariadne --repo . verify           # check every anchor, surface, and review stamp
```

### 3. Everyday change and review loop

After you or your agent make changes:

```sh
# 1. See affected behaviors, claims to re-read, linked UI copy, and unmapped gaps
ariadne --repo . impact --scope worktree

# 2. Generate a local, read-only HTML review page (written inside .git/ so git status stays clean)
ariadne --repo . snapshot

# 3. If line numbers shifted without semantic changes, preview or apply safe anchor remaps
ariadne --repo . anchor --remap --all

# 4. Record your review only for nodes you actually checked
ariadne --repo . stamp <node-id> --pending   # before committing (reopens if files change again)
ariadne --repo . stamp <node-id>             # after committing

# 5. Verify anchors, translations, and authoring hygiene
ariadne --repo . verify
ariadne --repo . lint
```

---

## Core CLI commands

| Command | What it does |
|---|---|
| `ariadne --repo . init` | Initialize missing `system/` map files and detect module paths |
| `ariadne --repo . status` | Show modeled vs. unmodeled files per package (honest blind-spot map) |
| `ariadne --repo . findings --open` | List open and confirmed bugs, contradictions, gaps, and disputed fixes |
| `ariadne --repo . finding new --kind bug "<text>"` | Append a new finding with the next `F-NNN` ID to `system/findings.yaml` |
| `ariadne --repo . decisions --open` | Show open owner questions and recorded decisions |
| `ariadne --repo . impact --scope worktree` | Compute affected behaviors, re-read claims, linked copy, and gaps for uncommitted edits |
| `ariadne --repo . snapshot` | Generate `.git/ariadne-review.html` for the current worktree (or `--report R-NNN`) |
| `ariadne --repo . verify` | Validate anchors, XML keys, translations, reports, and staleness (exit `0` ok, `1` errors, `3` needs review) |
| `ariadne --repo . lint` | Check claim budgets, comment-only anchors, dangling refs, and weak citations |
| `ariadne --repo . stamp <id> [--pending]` | Record that a node was reviewed against committed (`HEAD`) or uncommitted worktree code |
| `ariadne --repo . anchor --remap --all` | Preview (or `--apply`) safe line-anchor updates when code moves |
| `ariadne --repo . report new <slug> --kind <k>` | Create a formal task report (`R-NNN`) for risky changes, finding fixes, or manual QA tracking |
| `ariadne --repo . lock <R-NNN>` | Finalize pending stamps and lock a completed task report to `HEAD` |

Run `ariadne --help` or `ariadne <command> --help` for full options.

---

## Live plugins (DeepSeek Harness & Antigravity)

If you use **DeepSeek Harness (DSH)** or **Google Antigravity**, this repository also ships ready-to-install live sidebar/pane plugins with the full five-tab viewer (**Changes**, **Tasks**, **Behavior**, **Decisions**, **Findings**) and in-pane review controls:

| Plugin | Location | What it adds |
|---|---|---|
| **DeepSeek Harness (DSH)** | [`plugins/dsh/`](plugins/dsh/README.md) | Live right-sidebar tab (`Ctrl+Alt+A` / `Cmd+Alt+A`), prebuilt host & client bundles, and bundled `ariadne.py` runtime |
| **Antigravity** | [`plugins/antigravity/`](plugins/antigravity/README.md) | Live auxiliary sidecar pane, `ariadne` agent skill (`SKILL.md`), repository rules (`AGENTS.md`), and bundled `ariadne.py` runtime |

Both plugins follow the same trust boundary as the standalone CLI: they execute only their own bundled `ariadne.py` runtime against `system/` YAML data and never run scripts from the opened repository.

---

## Current alpha scope & limitations

- **Android / Kotlin / Java focus first:** Default `code_extensions` are `.kt`, `.kts`, and `.java` (configurable in `system/model.yaml`), and XML resource checks currently track **one Android module** and **one base `strings.xml`** plus its `values-*/strings.xml` translations. Edits in other modules are flagged as outside coverage rather than silently ignored.
- **Static offline snapshots:** `ariadne snapshot` captures the current worktree or one selected report into a read-only HTML file with a strict Content Security Policy and zero network calls. Re-run `ariadne --repo . snapshot` and refresh after edits.
- **CLI-driven writes in standalone mode:** Recording stamps, findings, dispositions, and reports happens through the CLI (or via your coding agent).

---

## Documentation & related links

- **[Live 60-second browser demo](https://simbolmina.github.io/ariadne-review/demo.html)** (no install needed)
- **[One-page workflow guide](docs/guide.md)** (setup, initial mapping, everyday changes, and task reports)
- **[Agent instructions](docs/agent-instructions.md)** (copy-pasteable contract for any coding agent)
- **[DeepSeek Harness plugin](plugins/dsh/README.md)** (live right-sidebar tab for DSH)
- **[Antigravity plugin](plugins/antigravity/README.md)** (live auxiliary pane, skill, and rules for Antigravity)
- **[Companion Android sandbox (`ariadne-demo-android`)](https://github.com/simbolmina/ariadne-demo-android)** (5-minute hands-on Kotlin trial)

---

## License

Licensed under the **MIT + NO CLAUDE License (`MITNC-1.0` / `LicenseRef-MITNC-1.0`)**. See [LICENSE](LICENSE) for full terms.
