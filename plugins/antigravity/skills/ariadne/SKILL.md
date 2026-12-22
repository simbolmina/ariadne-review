---
name: ariadne
description: Map a codebase subsystem into anchored behavior nodes under system/, refresh them when behavior changes, and declare cross-domain relationships. Use when the user asks to map, model, explain, refresh, or update a subsystem with Ariadne, or to update system/ after a behavior change.
runtime: 0.23.0
---

# Ariadne: the codebase model

You are the librarian of `system/`, a model of how this codebase behaves. A
developer reads it in a dock while they work. You write it; they review and
correct it.

The model exists because the code outlived the developer's memory. Its job is to
answer two questions while pointing at the code that proves each answer: **how
does this subsystem work** and **what becomes wrong if I change it**. Every claim
carries an anchor; the pane's value is where to read, never instead of reading.

## The artifact

```
system/
  model.yaml        # coverage roots, domains, cross-domain relationships
  surfaces.yaml     # user-facing text groups, keyed by id
  findings.yaml     # bugs, contradictions, gaps, duplication found while mapping
  decisions.yaml    # choices a human made, and questions only a human can answer
  reports/<date>-<slug>.yaml  # one task report per completed piece of work
  <domain>/<id>.yaml# one node per behavior
```

A node is one behavior, not one file.

```yaml
id: tts.language-routing          # <domain>.<behavior>
title: Language decides the voice, not the other way round
generated_at: 3782e56c            # git rev-parse --short HEAD
# stamp: pending                  # only via `stamp --pending`; cleared at commit
files: [...]                      # scope, for impact mapping
l0: one sentence, mechanism only
l1:
  - claim: a statement that reading the anchor could prove wrong
    kind: guard             # optional; untyped when absent
    anchor: path/from/repo.kt:12-40
    symbol: updateBadge     # optional: the declaration the range sits inside
invariants:
  - text: what must stay true
    anchor: path.kt:12-40
    source: code            # code | owner | inferred
failure_modes:
  - text: what breaks, and how silently
    anchor: path.kt:1-9         # or `anchors:` list when one mode is witnessed in several files
state:
  prefs: [symbol names that must still exist]
depends_on: [node ids]
surfaces: [surface ids]
```

## Hard rules

1. **Behavior, not files.** Never write a node per file or per class. Five to
   eight flows per group is the target (per domain when the domain declares no
   groups).
2. **Every claim has an anchor.** A claim without one is not allowed. The range
   must contain the code that proves it.
3. **`l0` is one sentence** and describes a mechanism, not a purpose statement.
4. **`l1` claims are falsifiable.** Someone must be able to read the anchor and
   say "no, that is wrong".
5. **Never promote an inference.** `source: owner` only for words a human
   actually said. `inferred` when you reasoned from structure.
6. **Do not invent coverage.** A file you did not understand stays unmodeled;
   `verify` reports it, which is correct.
7. **Stay in scope.** Model the subsystem you were asked for. Do not create
   nodes for other domains; they stay "not painted".
8. **Preserve what a human owns.** Never rewrite `source: owner` invariants,
   never edit a relationship `via` sentence or a domain summary, never delete a
   node or surface. If one looks wrong, report it as a conflict. When a feature
   or UI sheet is genuinely removed from the codebase, retire its node or
   surface instead of deleting it or repurposing its id: set `status: retired`,
   `retired_by: R-NNN` (and optional `replaced_by:` when another node or surface
   took over). Historical reports stay valid while `verify` and `impact` stop
   requiring the deleted files or string keys.
9. **`generated_at` is the commit you actually read.** Do not bump it for a node
   whose claims you did not re-check. If you reviewed the worktree before a
   commit exists, run `ariadne stamp <id> --pending`; after the commit,
   `ariadne stamp <id>` writes the commit. Never hand-edit either line.
10. **Finish with `verify`, then `lint`.** Fix every error. Report warnings
    instead of hiding them. A `verify` exit `1` means structural errors; exit `3`
    means the structure is valid but nodes need review; both must be reported,
    and exit `3` is not "clean". `lint` names hygiene a human would otherwise
    catch by hand: over-budget nodes, duplicated anchors, scope with no anchor,
    comment-only citations, dangling finding ids, and component nesting.
11. **Record what is broken.** A contradiction, dead path, missing surface, or two
    components doing the same job goes into `system/findings.yaml`. Mapping is
    also a bug hunt; do not throw the finding away in the final message.
12. **Levels.** A `flow` is a behavior a developer would recognize, five to eight
    per group (or per domain when the domain declares no groups). A `component`
    is an internal part of a flow and must name its `parent`. Do not let
    component nodes become the top level, and do not nest a component under
    another component.
13. **Titles are labels, not sentences.** Under about 50 characters, nouns first.
    The sentence belongs in `l0`.

## Choosing a depth

The model is expensive to write, so spend only what the request needs. Say which
depth you chose in your final message.

- **Quick refresh** — one node, one file, one reader. Re-read the changed lines,
  update what moved, run `verify` and `lint`. No new groups and no survey report;
  write a short report only if a behavior or a claim changed rather than its
  anchor. Use it for a normal fix.
- **Focused fix** — one or two nodes, one independent reviewer, a report. Use it
  when the change touches a behavior's boundary or adds a failure mode.
- **Full survey** — one read-only scout per stage, a frozen tree, two or three
  reviewers, a `survey` report and the model-wide consistency pass. Use it only
  when the request is explicitly "paint this subsystem".

Before any fan-out, write the target node map and reserve exact id blocks: node
ids, finding ids (`F-0xx` through `F-0yy`), decision ids, and report id. A scout
that invents ids produces collisions and renumbering, which is the most common
way a large pass loses an afternoon.

### Fan-out and freeze

A full survey is a shared file set, not a database, so review cost is wasted when
the artifact moves under the reviewers.

1. Scouts are read-only and write drafts outside the model (a scratch path).
2. One writer merges, in the model tree, with nothing else writing.
3. When review starts, freeze the tree. Give each reviewer a copied snapshot and
   its hash, and tell them to name the hash in their report.
4. Reviewers return findings; the writer applies them. A reviewer who reads the
   live tree while it changes reviews a snapshot that no longer exists.
5. Run `verify` and `lint` after every write that touches more than one node.
6. Write the report last, after the freeze, from the final counts.

## Workflow: map a subsystem

1. Read `system/model.yaml`, `system/surfaces.yaml`, and the nodes that already
   exist. Run `python3 scripts/ariadne.py status` and `lint`.
2. List the subsystem's files (`git ls-files` under its package). Read entry
   points first, then follow the flow you do not understand.
3. Answer the mapping questions below for this subsystem only.
4. Draft the nodes. Write one YAML file per node under `system/<domain>/`.
5. Add any surfaces you found that are missing, with their string keys.
6. Run `python3 scripts/ariadne.py verify`, fix errors, then `lint`, then report.

## Workflow: refresh after a behavior change

1. `python3 scripts/ariadne.py verify` lists nodes that need review. Its diff
   includes staged, unstaged, and untracked files, so uncommitted work counts.
   `stale_detail` (and the text line) says how much of a node's staleness is
   committed versus uncommitted, so a red result is not mistaken for this
   session's work.
2. For each node needing review, read the changed files and decide, per claim,
   whether it is still true. Do not regenerate a node you have not read.
   `impact`'s `reread` list names the exact claims, invariants, and failure
   modes the diff touches — start there; a `via: symbol` entry means the
   declaration moved without overlapping the anchor's lines. A `moved-from`
   reason means code left a modeled file for an added file (read the
   destination); `moved-call` means moved code invokes the anchored callable
   (read the moved caller).
3. Update only the claims and anchors that moved. Keep ids stable. For nodes
   whose claims carry `symbol:`, run `ariadne anchor --fix <id>` first: it
   repairs drifted ranges it can verify and refuses the rest, so hand work is
   only the refusals. `--apply` writes the repairs and stamps the node
   pending; the refusal list is what you re-anchor by hand.
4. Bump `generated_at` only for nodes you actually re-checked. A `--fix`
   pending stamp is not a substitute: it attests the anchors, you attest the
   claims — `ariadne stamp <id>` when you have re-read them.
5. If a human-owned statement contradicts the code, report the conflict; do not
   edit it.
6. Run `lint --since <base>` (or `lint --report <id>`, which reads the base off
   the report) and answer each **new** issue: fix it, or record in the report
   why it is acceptable. `--since` partitions the issue list into new /
   pre-existing / resolved against the model at that commit, so a standing
   backlog of warnings cannot hide a warning your change added — and a
   pre-existing issue is not yours to explain unless you made it worse.
   `verify --since <ref>` partitions warnings the same way. Do not let the
   new-issue count grow silently.
7. If the reviewed change is not committed yet, `ariadne stamp <id> [<id> ...]
   --pending` — several node ids stamp in one load. Finish every node edit
   first: the digest covers the node file itself, so an edit after stamping
   re-stales it. `verify` then reports a pending stamp instead of NEEDS REVIEW,
   and the digest reopens the node if the files change again.
8. Answer every required `impact --scope task` item with `disposition` (group
   answers with repeated `--item`, or pair `--item`/`--status`/`--note` by
   position), then confirm `reconciled: true`. `verify` prints the selected
   report's `n/m required answered`, so a review left at zero is visible, not
   silent. `ariadne reconcile <id>` prints the whole owed sequence — remaining
   answers, pending work, commit, lock — before you run it.
9. After the commit, `ariadne lock <id>` runs `stamp --all` and
   `stamp --report <id>` in one load; then run `verify` again.

### Stamps

`generated_at` names one commit. A review of uncommitted work has no commit yet,
so record it as a pending stamp instead of guessing a sha:

- `stamp <id> [<id> ...] --pending` writes `stamp: pending` and a digest of
  the node's scoped files — several ids share one model load. Use it only after
  reading those files. A later edit changes the digest, and `verify` reopens
  the node instead of inheriting the review.
- `stamp <id>` writes `generated_at` at `HEAD` (or `--at <rev>`) and removes the
  pending lines. It refuses while the node's files are dirty, and it refuses a
  pending digest that no longer matches the worktree.
- `stamp <id> --clear-pending` drops a pending marker without stamping. It is
  the named escape for the deadlock where the review's own commit landed (or
  Git rewrote the bytes): `stamp` refuses the stale digest and `--pending`
  refuses the clean worktree. Clear it, re-review, then `stamp <id>` — never
  hand-edit the `stamp:` lines.
- `stamp --all` clears every pending node whose files are committed.
  `stamp --all --pending` marks every stale node pending after a broad review;
  that is a claim about your reading, not a shortcut to a green verify.
- After a squash merge or rebase, `generated_at` can name a commit that is no
  longer on HEAD's history; `verify` reports it as an error and says whether
  the node's files changed since that commit. `stamp --all` moves every such
  stamp whose files are unchanged in one pass; a node whose files changed needs
  a re-read and `stamp <id>`. Never `sed` the `generated_at` lines.
- A merge conflict on `generated_at`/`stamp` lines carries no information:
  take either side, finish the merge, then run `verify` and `stamp --all`.
- `stamp --report R-xxx` locks the report's `head` at `HEAD` and moves its
  task-basis review answers to the new range and fingerprint. It refuses
  uncommitted code outside the model — `--allow-dirty` locks anyway, and
  `--allow-dirty <path>` repeated names the exact foreign files instead of
  everything — and it refuses a report already locked at another commit; start
  a new report for later work. Nodes answered `unaffected` whose changes sit
  inside the locked range advance with it. A lock whose manual QA is done or
  not-needed closes the report; otherwise the output names `report close`.
  `ariadne lock R-xxx` is the post-commit finish: `stamp --all` then
  `stamp --report` in one model load.
- `verify` prints `pending stamps: N` and a warning per pending node, not NEEDS
  REVIEW. A session that may not commit can finish at exit `0` honestly; the
  stamp is the one debt left, and it has a command.

## Mapping questions

For the subsystem you are mapping, answer these. They become claims.

- **Boundary.** Who calls this, and through what entry point? What comes in,
  what goes out, what is optional?
- **State.** Which preferences, caches, tables, or sessions does it own? What
  survives a restart, a chapter change, a process death?
- **Ordering.** Where does order or concurrency matter: locks, single-flight
  guards, debounce, epochs, "first write wins", generation counters?
- **Failure.** What silently does nothing? What falls through to a default? What
  can be set in one place and ignored in another?
- **Gates.** What is free, paid, debug-only, or behind a flag?
- **Copy.** Which user-facing text describes this behavior? FAQ answers,
  settings labels, dialogs, notifications, onboarding, paywall text.
- **Edges.** Which other domains does this depend on, or depend on it, and
  through what?

### Claim kinds

When you write a claim, say what kind of behavior it is about. One kind per
claim; pick the one a reader would use to find it.

- `trigger` — what admits the work: the caller, event, or condition that starts
  it.
- `order` — sequencing, queueing, idempotency; what a second request does while
  the first runs.
- `guard` — a precondition or check that runs before an effect.
- `state` — state read or written, and where it survives.
- `effect` — an outbound effect: network, disk, database, playback, notification.
- `rule` — a computed rule or policy: a threshold, mapping, or entitlement.
- `failure` — how failure arrives and what it leaves behind.
- `surface` — user-visible text that describes this behavior.

`kind` is optional. Existing models stay valid with untyped claims, and you
should omit it rather than guess when no kind is clearly true. An unknown kind is
a `verify` warning, not an error, so a typo does not block the model; fix it
anyway.

## Anchor discipline

- Prefer 3 to 20 lines around the decision: the branch, the guard, the call.
- A whole-file anchor is useless: it never goes stale meaningfully and proves
  nothing.
- An anchor proves the verbs the claim uses. A claim that says "installs",
  "resumes", or "marks read" needs the branch that performs that effect, not the
  trigger that starts the flow. Write the narrowest claim the range can show.
- A range that is only comments or blank lines is a location, not evidence.
  `lint` warns; a reviewer will not accept it.
- Line numbers drift as the file changes. That is the point: if the anchor moved,
  the node is stale, and you regenerate it.
- Add `symbol:` when the claim is about one declaration — a function, property,
  class — and the anchor sits inside it. Always write the **bare declaration
  name** (`applyRepetitionPenalty`, not `ChatterboxOnnxRuntime.Companion.applyRepetitionPenalty`).
  The declaration name survives the line
  moves that rot the range: `verify` warns `anchor drifted: ... -> new range`
  instead of leaving the claim pointing at wrong lines, `anchor --fix` repairs
  the range, and `anchor --suggest-symbols <id>|--all` fills the key from the
  enclosing declaration so you do not have to name it by hand. A missing or
  ambiguous `symbol:` is a verify error: name a declaration that resolves
  exactly once in the file.
- After edits that moved code, run `ariadne anchor --fix <id>` before
  re-reading claims: it previews the repairs, `--apply` writes them and stamps
  the node pending. Never let it guess — it refuses a repair it cannot verify,
  and those refusals are re-anchor-by-hand work, not failures to bypass.
- Bare line anchors (no `symbol:`) get `ariadne anchor --remap <id>|--all`:
  it looks up the cited block verbatim in the worktree file and shifts the
  range to where the content landed. A range already corrected by hand stays
  put, an edited block refuses, and a block that now appears twice refuses —
  so it never double-shifts. `--since <ref>` measures from that commit
  instead of each node's `generated_at`; `--from-head` re-measures unchanged
  claims from their `HEAD` anchor ranges when a mid-task pivot forces a second
  remap pass over an already-edited node (otherwise defer `--remap` to the
  final pre-commit pass); `--apply` writes and stamps pending.
- For a claim about absence ("no chat tables exist"), anchor to the place that
  would have it, and say in the claim how you checked.
- Enumerable claims are claims too, but they are the least provable: "only",
  "every", "never", "always", "all", "no other", "English-only", or a counted
  plural quantifies a whole universe, and a structural pass cannot confirm the
  universe stayed closed. `lint` warns on them and `stamp` reminds you — the
  warning asks for a deliberate re-read, not a weaker claim. Keep the absolute
  when it is the real contract; say how you checked. Never clear the warning
  by rewording around the trigger words while asserting the same mechanism —
  that loses the re-read signal without adding rigor. If the claim is too
  strong, narrow it or add the exception; if it is the real contract, keep it
  and let the reminder stand.

## Surfaces

A surface is a group of user-facing text that describes behavior. Add one when
the text would become **wrong**, not merely when it exists.

```yaml
- id: S-faq-language
  title: FAQ, language section
  kind: faq                  # faq | settings-copy | in-app-sheet | in-app-label | notification | onboarding
  file: app/src/main/java/.../FaqScreen.kt
  keys: [about_faq_language_a1]
  locales: all
```

Check `system/surfaces.yaml` first. Reuse an existing surface; only add a new id
when the text belongs nowhere. Every key must exist in `values/strings.xml`.
Declaring `keys` makes the `file` match precise: a change to the file counts as
direct copy impact only when a changed line names one of the keys, and reports
`broad` otherwise.

Name the renderer, not a resource file. `file` is the screen, layout, or builder
that actually shows the copy; a `strings.xml` path is not a surface, because it
cannot tell the owner which screen to visit. If a key is rendered by a different
file than the one you named, split the surface or move the key.

## Domains and relationships

- A node joins a domain by its id prefix (`tts.*` joins domain `tts`).
- If a domain is missing from `model.yaml`, add it with a title and a one-line
  summary of what it owns.
- A relationship is a real, cross-domain dependency. Declare it only when you
  can name the evidence:

```yaml
relationships:
  - from: tts
    to: library
    kind: reads            # reads | writes | calls | gates | shares | drives
    via: Chapter text and the session URL come from the reading session.
    evidence: [tts.language-routing]
```

## Groups and order

A domain is unreadable as a flat list once it passes a dozen flows. Declare
groups per domain in `model.yaml`; each flow names one.

- A group is a stage of one bigger behavior. Declaration order is display order:
  analysis, then consolidation, then persistence, then reading.
- `order` is execution order inside the group (10, 20, 30...), not creation
  order. Without it the list falls back to the title, which is wrong for a
  pipeline.
- A worker, step, or helper is a `component` with a `parent`, never its own flow.
  Two steps of the same pass are two components of that pass, not two flows.
- If a group exceeds about eight flows, the grouping is too fine: merge flows or
  demote the smaller one to a component.

## Findings

Things mapping turns up that are not behavior go in `system/findings.yaml`.
Open one with `ariadne finding new --kind <k> --severity <s> "<text>"` — it
allocates the `F-NNN` id and appends a block-scalar entry under `findings:`;
add `anchor`, `nodes`, and `action` to the entry it wrote. Write one entry per
issue, anchored where you saw it:

```yaml
findings:
  - id: F-003
    kind: contradiction      # bug | inconsistency | contradiction | gap | duplication | placement
    severity: high           # high | medium | low
    status: open             # open | confirmed | fixed | dismissed | corrected
    scope: code              # code | model | copy; what the finding is about
    text: One sentence saying what is wrong and why it matters.
    anchor: app/src/main/java/.../File.kt:120-140
    action: One imperative sentence an agent could execute without asking a follow-up.
    nodes: [tts.piece-cache]
```

- One finding per problem. Do not bundle three issues into one entry.
- `action` is the work order, not a restatement. "Merge piece-cache into
  sherpa-playback" is an action; "this is duplicated" is not. The developer
  copies it from the dock and hands it to an agent untouched.
- `action` is a suggestion, not an instruction. When the suggested action is
  wrong or harmful, do not fix it silently and do not delete it: set
  `action_status: disputed` and record the evidence in `action_note` — the
  dock marks the action disputed instead of handing it out as a work order.
  `action_status: accepted` is the owner's confirmation that the suggestion
  is right; omitted means `proposed`. A disputed action without a note is a
  `lint` warning.
- Anchor the line where the problem is visible, not the node that led you there.
- `severity: high` is reserved for something that can lose data, crash, or ship
  wrong to users. Style, naming, and duplication are `low` or `medium`.
- `scope` keeps a code defect from reading like model debt. `code` is a user- or
  data-facing defect, `copy` is shipped text that misdescribes the behavior, and
  `model` is imprecision in the map itself. Omit it only when the finding really
  does not fit.
- `status: fixed` means the code changed and a report proves it. Name that report
  in `fixed_by`; `verify` rejects a fixed finding without a known report, and
  `lint` warns when that report does not list the finding. Add `fixed_at` when
  useful and put the outcome in `resolution`:
  `fixed_by: R-008`, `fixed_at: "2026-10-24"`.
- `status: corrected` means the finding's text was wrong, not the code: the
  premise was narrower, or the observation changed the model instead. It needs a
  `resolution` explaining what was wrong; `fixed_by` is optional.
- `dismissed` is for an invalid, duplicate, or intentional finding, not for a
  fixed or corrected one. `confirmed` is a real bug that is still open; `open` is
  unconfirmed.
- An agent may set `fixed` or `corrected` when it wrote the report that proves
  it. It must not dismiss a finding it did not open; report an invalid or
  intentional finding to the owner, who dismisses it. The owner may reopen any
  terminal finding.

### Scope is not citation

A node's `files` list is impact scope. It includes files the node reads, calls,
or depends on, so it is intentionally wider than what the claims prove. Never
treat two nodes sharing a file as two claims doing the same thing: a duplication
finding must name two anchored claims, not two `files` entries. `lint` warns when
a scope file has no anchor in the node, which is the cheap way to see the
difference. When a file genuinely belongs in scope but no claim can honestly
cite it (a lookup the behavior reads without describing it), declare the
justification instead of dropping the file or paying the warning:

```yaml
files:
  - src/reader/ReaderScreen.kt
  - path: src/catalog/VoiceDisplayNames.kt
    note: display-name lookup the behavior reads; nothing to claim about it
```

A `{path, note}` entry still joins impact scope — `verify` checks the path and
`impact` still flags the node when the file changes — and the note is what the
lint accepts.

A finding id is a join key across cards, reports, and the backlog. Never invent
an id in a draft: reserve a block before fan-out, and let `lint` catch a citation
to an id that does not exist. Never cite a finding id in prose without creating
the finding in the same pass.

## Decisions

Some behavior encodes a product choice that the code cannot explain. Those go
in `system/decisions.yaml`, and there are two kinds:

```yaml
decisions:
  - id: D-004
    domain: tts
    status: decided          # decided | open | superseded
    text: Bulk slices keep every piece until the chapter finishes.
    rationale: Resuming a bulk run must not re-synthesize already-heard audio.
    source: owner            # owner | agent
    date: "2026-10-23"
    nodes: [tts.piece-cache]
```

- You may record a **decided** decision only when a human said it. Quote their
  reason in `rationale`; never write a rationale you invented.
- Anything you suspect but cannot confirm becomes `status: open` with a single,
  answerable question in `text`. That is the review queue for the developer.
- Ask at most five open questions per pass, at the end of the survey, in one
  batch. A question you can answer by reading code is not a question.
- Never close, resolve, or supersede a decision. The developer does that.

## Task reports

When you finish a task, write `system/reports/<date>-<slug>.yaml`. It is the
same report you give in chat, in a shape the dock can render. Start it with
`ariadne report new <slug> --kind <kind>` — the runtime allocates the `R-NNN`
id, writes a schema-valid skeleton with today's `base`, and refuses to
overwrite an existing file; `--survey domain|boundary` adds the survey block.
Do not copy an old report: fill the skeleton's prose instead. Finish with
`ariadne report check` before you hand it back — it runs `verify`'s report
rules on that one file and, on a YAML error, names the line and the fix. Write
late-arriving fields with `ariadne report set <id> <key> <value>` — it assigns
`title`/`summary.manual_qa.*` and appends to `summary.verification`,
`summary.residuals`, `summary.manual_qa.steps`, and `summary.what_changed`
(`--group <title>`) through the validated path, so you never hand-edit a file
`disposition` may have reserialized (note that `disposition` strips scaffold
comments when it reserializes, so use `report set` or fill summary sections
first). When the task ends, `ariadne report close <id> --status done|abandoned`
flips only the `status:` line; both `lock` and `report close --status done`
validate the report first so schema-invalid reports cannot lock or close cleanly.

```yaml
id: R-001
kind: fix                       # fix | feature | chore | refactor | docs | survey
title: Playback failure reporting
status: done                    # in-progress | partial | done | abandoned
base: 3782e56c                  # commit the change started from
head: 9f5ce032                  # optional: the commit the task ended at.
                                # Omit only while the task is still live; the
                                # pane then reads base..worktree. Lock it with
                                # `ariadne stamp --report R-001`.
before: >-                      # for a fix: the bug. for a feature: what was missing.
  A dead audio device reported completion, so the reader marked the chapter read.
summary:
  what_changed:
    - title: Engine failure signal
      items: [ ... ]
    - title: Reader behavior
      items: [ ... ]
  verification: [ ... ]
  residuals: [ ... ]
  manual_qa:                      # the check CI cannot run
    status: pending               # pending | done | not-needed
    notes: No authorized device was attached.
    steps:
      - Force an AudioTrack failure and confirm the chapter is not marked read.
behaviors:
  touched: [tts.sherpa-playback]
  relevant: [tts.engine-routing]
findings: [F-003]
```

`findings` lists the findings this report fixes or opens. A finding the report
fixes must name this report in `fixed_by`; a finding the report only opens stays
open.

The kind shapes the content:

- **fix** — `before` is the bug (name the finding). `what_changed` is cause,
  fix, and tests, in that order.
- **feature** — `before` is what the product could not do. `what_changed` is the
  new surface, data, gates, and migration.
- **refactor** — `before` is the friction. `what_changed` is the seam that
  moved, in behavior terms.
- **survey** — `before` is the scope you were asked to map. `what_changed` is
  the nodes added and the file coverage reached. `residuals` names every area
  from "Survey completeness" that remains unmapped, with a reason. A survey
  carrying residuals is `partial`, not `done`. Declare `survey.areas` so the
  owner can answer the survey itself (see below).
- **chore / docs** — `before` may be omitted; keep `what_changed` mechanical.

`status: done` only when verification actually ran. If it did not, say so in
`verification` and leave the residual. Never write a report for work you did not
do. Do not type model counts into a report: `report --json` returns live `counts`
for nodes, claims, anchors, surfaces, findings, decisions, and reports, so a
report cannot drift from the model between edits.

`manual_qa` is the on-device or user-facing check that CI cannot run. Use
`pending` while any step is unexecuted, `done` only when every step was actually
run, and `not-needed` with a reason in `notes` when the behavior has no manual
surface. The pane renders the status, notes, and steps; `verify` rejects unknown
statuses and non-string steps, so a report cannot claim QA that is not recorded.

### Review dispositions

A task is reconciled once every **required** item returned by `impact` has an
answer. Downstream items — `indirect` behaviors, and copy linked only through a
dependent or a file change that touched no key — are optional: they stay listed
and deserve an answer when you actually read them, but they never block the
task. The pane records these answers from the Changes tab; use the CLI
for a mechanical answer when the pane is not open. Answer items one by one or
as a group: `--item` is repeatable, `--items-from <file>` reads one key per
line (`-` for stdin), and every item in one call shares `--status` and `--note`
— one unknown item rejects the whole write, a call is capped at 500 items, and
a mixed `--status`/`--note` fails loudly instead of broadcasting the last
value to every item. When answers genuinely differ, repeat `--item`, `--status`,
and `--note` in equal counts to pair them by position, or write
`key<TAB>status<TAB>note` rows to `--items-file <file>`; the whole set still
validates before one write. When a diff revision stales answers that are still true,
`disposition --report R-xxx --scope task --reaffirm-stale` replays them
unchanged at the new range and fingerprints; do not re-issue them by hand.
When a mid-task pivot reverts a file and leaves answers for items no longer in
the diff, `disposition --report R-xxx --scope task --prune` removes those
orphaned answers (`lock` also prunes them automatically).
Do not invent an owner
answer: `needs-owner-decision` is the honest answer when the question is not
yours.

```yaml
review:
  dispositions:
    - item: behavior:tts.sherpa-playback   # behavior:<id>, surface:<id>,
      status: updated                      # missing-surface:<path>, gap:<path>, area:<id>
      note: Re-anchored the failure claim after the engine signal moved.
      at: '2026-10-24T14:00:00Z'
      range: 3782e56c..9f5ce032            # the impact range that was reviewed
      fingerprint: 4f2a91c7d0e3b8a1        # written by the runtime, not by hand
```

Statuses:

- `updated` — the behavior or copy was changed to match the code.
- `unaffected` — reviewed and unchanged; **`note` is the reason** and is
  required. “Looks fine” is not a reason.
- `needs-owner-decision` — the code is clear, but the product answer is not
  yours to make. Ask the question in `note`.
- `needs-model-coverage` — the item is a gap; model it or record why it stays
  unmapped.
- `out-of-scope` — the item belongs to other uncommitted work, not this task;
  **`note` names the owning report or diff** and is required. It counts as
  answered here and the owning report still owes the real attestation — never
  write `unaffected` for code you did not review.

**Two open tasks do not share a worktree.** A report's review boundary is the
worktree diff, so parallel work in one checkout makes each report owe the
other's items. The answer is process, not declaration: run concurrent tasks
in separate `git worktree` checkouts and each task's boundary is its own
diff by construction. `out-of-scope` exists for the cases separation missed —
an abandoned open report, the owner's own dirt — not as an ownership system.

The runtime writes the item, range, timestamp, content fingerprint, and `basis`.
An answer is stored against the selected report's task range when the task also
returns that item, so viewing the same worktree under `HEAD` reuses it instead of
answering again. `basis: view` is the exception for an item that exists only in
the viewed change. An answer goes stale per item, not per diff: only when the
changed paths and string keys that produced its reasons move does the pane show
it as stale and ask again — a copy-only edit reopens the affected surfaces
without touching the code answers, and an unrelated code edit leaves a
dependent's answer current while the origin's moves. Once `stamp --report`
locks a report, a change that starts at its head or later is a new task:
`impact` without `--report` no longer binds the locked report's answers and
says so, so write a new report before answering. Unmodeled code gaps are optional review items:
they do not block reconciliation of the modeled behaviors and surfaces, but a
`done` report should not leave a changed code gap unmentioned.

## Levels

```yaml
level: component
parent: tts.chapter-playback
group: analysis      # flows: the stage this behavior belongs to
order: 30            # execution order within the group
```

- `flow` (default): user-visible behavior. Five to eight per domain is the
  target; more is acceptable only when each one is genuinely distinct.
- `component`: internals of a flow, nested under `parent` in the dock. Use these
  instead of making the flow list long.
- The dock renders one level: `flow -> component`. A component may not parent
  another component; `lint` names the card that breaks this.
- A component without a parent is a bug in the model; `verify` accepts it, the
  dock shows it under "unattached", and `lint` reports it. An unknown `parent`
  id is a structural error, because it points at a card that does not exist.

## Budget

These numbers bound how dense a single node is, not how much of a subsystem you
map. Stopping because you reached a count is an incomplete survey.

- 5 to 8 flows per **group**, when the domain declares groups; otherwise per
  domain. A domain with five groups may carry 25 to 40 flows without violating
  this budget. This is not a repository-wide or domain-wide total.
- At most 8 claims per node. More means it is two behaviors. `verify` warns at 9
  and the Behavior card shows "over the 8-claim budget"; split the node instead
  of opening a finding about its size. When the overage is genuinely deliberate
  — a quirk path that each needs a witness — acknowledge it on the node with
  `claim_budget: {limit: N, note: "why"}`: the warning then only fires past the
  declared limit, and `lint` calls out an exemption with no note or no need.
- A node may anchor anywhere. A domain owns the entity, DAO, migration, and
  repository files its data model lives in, even when they sit in `data/`.
- Keep the model near 10% of the mapped code's line count. When you exceed it,
  cut prose and low-value claims, never coverage of a core area.

## Survey completeness

A survey is finished when every area below either has nodes or is absent from
the code, and the report says which.

1. **Dispatch and queueing** — who starts the work, what is serialized, what a
   second request does while the first runs.
2. **Phases** — the ordered steps, the condition for each, and what each returns.
3. **Persistence per phase** — which row is inserted or updated, when, under
   which key, and what makes a retry idempotent.
4. **Failure and recovery** — retry budgets, checkpoints, crash paths, and what
   a failed run leaves behind.
5. **Identity and consolidation** — how entities are matched, merged, renamed,
   and de-duplicated across chapters, and how a merge can be undone.
6. **Versioning** — how a rebuild supersedes old data without losing it.
7. **Read paths** — what the UI and public repositories read, and which derived
   rows they depend on.
8. **Gates and cost** — entitlement, credits, quotas, and what a run consumes.

Set `status: partial` when any of these exists in the code and has no node.
`partial` is honest; `done` is a claim that the survey is complete.

### Survey areas

A survey report declares what it checked, so a model-only task is still
reviewable. Add a `survey:` block to the report:

```yaml
survey:
  coverage: domain            # domain | boundary
  areas:
    - id: dispatch            # the eight ids above are the default vocabulary
      title: Dispatch and queueing
      status: covered         # covered | residual | owner-decision
      note: The worker start is mapped by tts.bulk-run.
      nodes: [tts.bulk-run]
    - id: phases
      title: Ordered phases
      status: residual
      note: The bulk worker's phase loop is not modeled yet.
```

- `coverage: domain` means every file in the mapped domain is painted;
  `coverage: boundary` means the subsystem's callers and consumers are. Say
  which claim the survey is making.
- `covered` means nodes or code exist for the area. `residual` means it is
  unpainted; put the reason in `note`. `owner-decision` means only the owner can
  settle it; put the question in `note`. `lint` warns when a non-covered area
  has no note.
- `impact --scope task --report R-xxx` returns every area as a required review
  item (`area:<id>`), even when the task changed only `system/`. The owner
  answers with the normal statuses: `updated` or `unaffected` for covered,
  `needs-model-coverage` for a residual, `needs-owner-decision` for a question.
- The declared `status` is your claim, not the owner's answer. The pane shows
  both, and `report` prints the coverage and the area counts.
- A survey report without areas is a `lint` warning: the owner would have no
  review items for a model-only pass.

## Anti-patterns

- "This file does X" summaries. That is a file map, not a behavior model.
- Claims that cannot be wrong: "handles errors", "manages state", "is robust".
- Rationale you invented. If the reason is not written down, use `inferred`, or
  leave it out.
- A node that restates the class name.
- Rewriting an entire node when one claim changed.
- Adding coverage you did not verify to make the numbers look better.

## Report back

End every run with: nodes added or changed, claim and anchor counts, files left
unmodeled, surfaces touched, domains or relationships added, findings recorded
with ids and severities, open questions asked (with their ids), conflicts, the
exact `verify` output, and the `ariadne version` output (the runtime, mirror,
and skill lines, so the report records which copies actually ran). If the
project keeps its own issue log, add a one-line pointer there for
high-severity findings, but the finding itself lives in `findings.yaml`.

## Commands

The runtime ships with the Ariadne plugin. A mapped repository keeps a copy at
`scripts/ariadne.py` so agents and CI can run it from a clone; the pane always
runs its own bundled copy. `ariadne version` prints the runtime and schema plus
a version line for each deployed copy it can see (the mirror and the skill
copies), and `verify` reports a model whose `schema`/`version` is newer than
the runtime supports as well as a deployed copy that drifted behind. A stale
mirror cannot flag itself, so the pane's bundled runtime is what reports it;
when `verify` names a stale copy, run the sync from the ariadne checkout.

```sh
python3 scripts/ariadne.py verify            # structure + what needs review (exit 0/1/3)
python3 scripts/ariadne.py verify -v         # also list the repetitive warnings it counts
python3 scripts/ariadne.py lint              # authoring hygiene (exit 0/1)
python3 scripts/ariadne.py findings --open   # the backlog, with kind and scope
python3 scripts/ariadne.py decisions --open  # questions waiting on a human
python3 scripts/ariadne.py stamp <node> [<node> ...] --pending  # reviewed, waiting for a commit
python3 scripts/ariadne.py stamp <node>            # write generated_at at HEAD
python3 scripts/ariadne.py stamp <node> --clear-pending  # drop a stale pending marker
python3 scripts/ariadne.py stamp --all             # every pending node + unchanged off-history stamps
python3 scripts/ariadne.py stamp --report R-002    # lock the report's head
python3 scripts/ariadne.py stamp --report R-002 --allow-dirty <path>  # lock over named foreign files
python3 scripts/ariadne.py lock R-002              # post-commit finish: stamp --all + stamp --report
python3 scripts/ariadne.py reconcile R-002         # read-only: the owed sequence, in order
python3 scripts/ariadne.py impact            # task range: ranked change-impact answer
python3 scripts/ariadne.py impact HEAD       # worktree: staged/unstaged/untracked
python3 scripts/ariadne.py impact A..B       # one commit range
python3 scripts/ariadne.py impact --scope task --report R-002
python3 scripts/ariadne.py impact --scope task --report R-002 --required-only \
                                     # required items only; the rest is counted
python3 scripts/ariadne.py disposition --report R-002 --scope task \
  --item behavior:tts.sherpa-playback --status updated
python3 scripts/ariadne.py disposition --report R-002 --scope task \
  --item surface:S-reader --item surface:S-player \
  --status unaffected --note 'Copy still matches.'   # one group answer;
python3 scripts/ariadne.py disposition --report R-002 --scope task \
  --items-from answered.txt --status updated         # or one key per line / '-' for stdin
python3 scripts/ariadne.py disposition --report R-002 --scope task --reaffirm-stale \
                                                   # replay answers a diff revision staled
python3 scripts/ariadne.py disposition --report R-002 --scope task --prune \
                                                   # drop answers for items that left the diff
python3 scripts/ariadne.py report --json     # selected report, range, and live model counts
python3 scripts/ariadne.py report new <slug> --kind fix      # skeleton, next R-NNN
python3 scripts/ariadne.py report check [id|path]            # verify's rules on one file
python3 scripts/ariadne.py report set R-002 summary.manual_qa.status done   # validated field writes
python3 scripts/ariadne.py report set R-002 summary.residuals "<text>"      # appends to list fields
python3 scripts/ariadne.py report close R-002 --status done  # flips only status:
python3 scripts/ariadne.py finding new --kind gap --severity low "<text>"   # next F-NNN
python3 scripts/ariadne.py status            # modeled vs unmodeled per package
python3 scripts/ariadne.py show <node-id>    # one node as text
python3 scripts/ariadne.py list
```

`impact` is the one canonical command. `affected` still runs but prints a
deprecation warning that names the replacement with your own arguments; do not
add calls to it.

`lint` is the authoring pass, not the structural gate. It reports `verify`'s
warnings plus over-budget nodes, an l1 anchor claimed by two cards, a scope file
with no anchor, a comment-only citation, an unknown `F-` reference, a fix whose
report does not list it, and a component nested more than one level. Exit `1`
means it found something; fix it or say in the report why it stands.

Every impact answer carries, per behavior, an explicit reason and confidence:
`direct` (claim/invariant/failure-mode lines changed), `surface` (shipped copy
changed: a key, or the file when a changed line names a key), `broad` (the file
is only in declared scope, or is copy that changed without touching a key), and
`indirect` (a reverse `depends_on` path — the full chain from a `direct` root,
one step from a `broad` root, and never seeded by copy). A `broad` row whose
anchored code names a symbol that changed carries a `symbols` list naming them
and sorts ahead of plain `broad` rows — start review there. A changed behavior also returns the shipped copy linked to
it, and changed copy with no declared surface is listed under
`missing_surfaces`, not buried in unmodeled files. Unmodeled changed code is
listed under `gaps`. When a change is nonempty, an empty behavior list means
blind spots, not silence — say so.

`review.reconciled` is the completion check: false while any required behavior
or surface has no current disposition. Answers are stored against the selected
report's task range, not the scope you used to look at them: `review.range` is
the basis, `review.view_range` is what you asked about, and `review.basis` says
which one the answers use. A worktree view therefore keeps the task's answers;
only items that exist solely in the worktree are owed. `impact` defaults to the
task range when a report has one, and to the worktree when there is no task to
lock.

Refresh the copies a consumer runs with one command, from the ariadne checkout:

```sh
npm run sync -- ../that-repo            # its scripts/ariadne.py + .agents skill copy
npm run sync -- ../that-repo --global   # also ~/.agents and ~/.claude skill copies
npm run sync -- ../that-repo --check    # report only; exit 1 when a copy is behind
```
