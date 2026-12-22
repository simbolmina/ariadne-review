# Ariadne · One-Page Guide (Android Alpha)

Ariadne keeps a small behavior map in `system/` so that when code changes, unchanged screens and rules that depend on it come back into your review.

This alpha tracks **one Android module and one base `strings.xml` file**. Other modules are flagged as outside coverage.

## 1. First visit

Run `init` in a Git repository that already has at least one commit:

```sh
ariadne --repo . init
```

- If the repository has multiple Android modules, pass `--module app` (or `--strings-file app/src/main/res/values/strings.xml`) to confirm which module to track.
- `init` creates only missing map files (`system/model.yaml`, `system/surfaces.yaml`, `system/findings.yaml`, `system/decisions.yaml`, and `system/reports/`). It leaves existing rules, skills, and code untouched.
- Review the printed `module`, `strings_file`, `strings_glob`, and `coverage_roots`.

## 2. First useful check

Know what Ariadne can and cannot check at each step:

| Map state | What Ariadne checks | What it cannot prove yet |
|---|---|---|
| Empty map (`init` only) | Editing a base string shows an **unmapped text gap** in `impact --scope worktree`. | Translation coverage (an empty map has no declared keys to compare against locale files). |
| Screen + key declared in `surfaces.yaml` | `verify` checks whether each declared key exists in `strings_file` and warns on missing translations across `strings_glob`. | Which code rule owns that wording. |
| Behavior + linked surface mapped | `impact --scope worktree` links edits to the rule, pulls the unchanged screen wording into review, and flags stale claims. | Files outside `coverage_roots` or outside the tracked module. |

Map one real rule (for example `system/downloads/cleanup.yaml`) and the screen that describes it in `system/surfaces.yaml`:

```yaml
# system/downloads/cleanup.yaml
id: downloads.cleanup
title: Download expiry window
l0: Removes cached chapters older than the configured retention window.
files:
  - app/src/main/java/com/example/reader/DownloadCleaner.kt
l1:
  - claim: Expired downloads are deleted after 7 days.
    anchor: app/src/main/java/com/example/reader/DownloadCleaner.kt:12-18
surfaces: [S-downloads-settings]
```

```yaml
# system/surfaces.yaml
surfaces:
  - id: S-downloads-settings
    title: Downloads settings
    file: app/src/main/java/com/example/reader/SettingsScreen.kt
    keys: [downloads_expire_notice]
```

Record the first review **without typing a commit ID by hand**:

```sh
# If the code is already committed:
ariadne --repo . stamp downloads.cleanup

# If the code has uncommitted edits:
ariadne --repo . stamp downloads.cleanup --pending
```

Then run `ariadne --repo . verify` and `ariadne --repo . impact --scope worktree`.

## 3. Everyday change

For a routine change, you can skip creating a formal task report (repositories that require formal task reports keep their existing report rules):

1. Run `ariadne --repo . impact --scope worktree` (add `--json --evidence` for viewer data).
2. Optional offline review page: run `ariadne --repo . snapshot` to write `.git/ariadne-review.html` (stays outside `git status`) and open it in any browser.
3. Read the changed code and any linked screen wording.
4. Update claims, anchors, or copy where needed.
5. Record the review **only for nodes you actually checked**:
   - Before committing: `ariadne --repo . stamp <id> --pending` (reopens automatically if the files change again).
   - After committing: `ariadne --repo . stamp <id>` (succeeds only if the reviewed content still matches).
6. Run `ariadne --repo . verify` and `ariadne --repo . lint`.

## 4. Risky change or closing a finding

When a change needs a durable decision, closes a finding, or carries manual QA checks, use an explicit task report:

1. Create a report: `ariadne --repo . report new --kind fix --title "Extend download expiry to 30 days"`
2. Inspect task impact: `ariadne --repo . impact --scope task --report R-001`
3. Answer every required item with `disposition` (`--report R-001 --item ... --status ... --note ...`), and record any decisions or remaining manual QA checks in the report.
4. Commit your changes, then finalize: `ariadne --repo . lock R-001`
5. Run `ariadne --repo . verify` and `ariadne --repo . lint --report R-001`.
