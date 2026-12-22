/**
 * Pure derivation of what the pane may claim.
 *
 * The pane is allowed to say "clean" only after a successful diff. Everything
 * else — loading, failed, no workspace, no model — is its own state, so a slow
 * or broken request can never render as an empty working tree (A-01, A-10).
 */

export type Scope = 'worktree' | 'task'

export type ChangesStatus =
  | 'no-session'
  | 'loading'
  | 'failed'
  | 'no-workspace'
  | 'no-model'
  | 'incomplete'
  | 'clean'
  | 'changed'

export interface ApiFailure {
  message: string
  status?: number | undefined
  code?: string | undefined
  repo?: string | undefined
}

export interface FetchState<T> {
  data: T | null
  error: ApiFailure | null
  loaded: boolean
  loading: boolean
}

export type Confidence = 'direct' | 'surface' | 'broad' | 'indirect'

export interface ImpactReason {
  kind: string
  confidence: Confidence | string
  text?: string
  anchor?: string
  changed?: [number, number][]
  path?: string
  status?: string
  keys?: string[]
  via?: string[]
  surface?: string
  /** Changed symbols the anchored code uses, on a `scope` reason (D-51). */
  symbols?: string[]
  /** The behavior a `dependent`/`dependent-surface`/`behavior` reason names. */
  behavior?: string
  source?: string
  optional_reason?: string
  /** The node whose change started a dependent chain. */
  origin?: string
  /** Confidence of that origin: direct, surface, broad, or indirect. */
  origin_confidence?: Confidence | string
  /** The origin's strongest reason kind, such as `scope` or `claim`. */
  origin_kind?: string
  /** The file(s) code moved out of, on a `moved-from`/`moved-call` reason (D-58). */
  from?: string | string[]
  /** The member the moved code calls, on a `moved-call` reason (D-58). */
  member?: string
}

/** One claim or evidence item a returned behavior needs re-read (D-57). */
export interface RereadItem {
  kind: string
  /** Ordinal inside its list (claim 3 is the node's third l1 claim). */
  index?: number
  text: string
  anchor: string
  /** The `symbol:` that put it on the list when the anchor did not overlap. */
  symbol?: string
  /** `symbol` when it matched through the changed-symbol set. */
  via?: string
}

export interface ImpactSurface {
  id: string
  title?: string
  file?: string
  keys?: string[]
  note?: string
  kind?: string
  confidence?: Confidence | string
  reasons?: ImpactReason[]
  behaviors?: string[]
  /** False for downstream or file-scope-only copy: listed, but not blocking. */
  required?: boolean
  review_key?: string
  /** Content identity of this item's own slice of the diff (D-49). */
  item_fingerprint?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

export interface Disposition {
  item: string
  status: string
  note?: string
  at?: string
  range?: string
  fingerprint?: string
  /** Content identity of this item's own slice of the diff (D-49). */
  item_fingerprint?: string
  /** Which change the answer was written against; absent on older reports. */
  basis?: string
}

export interface ReviewItem {
  key: string
  kind: 'behavior' | 'surface' | 'missing-surface' | 'gap' | 'area' | string
  id: string
  title: string
  required: boolean
  confidence?: string
  /** Content identity of this item's own slice of the diff (D-49). */
  item_fingerprint?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

/** One area a survey claims to cover; the owner answers it as a review item. */
export interface SurveyArea {
  id: string
  title?: string
  /** The mapper's claim: covered, residual, or owner-decision. */
  status?: 'covered' | 'residual' | 'owner-decision' | string
  note?: string
  nodes?: string[]
  review_key?: string
  confidence?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

export interface Survey {
  /** What the survey covers: the domain's files, or its boundary. */
  coverage?: 'domain' | 'boundary' | string
  areas?: SurveyArea[]
}

export interface ReviewSummary {
  report: string | null
  /** The range answers are stored against: usually the task range, not the view. */
  range: string
  fingerprint: string
  /** The diff the pane is currently looking at; equal to `range` in task scope. */
  view_range?: string
  /** `task` when answers belong to the report range, `view` when no task exists. */
  basis?: 'task' | 'view' | string
  required_total: number
  required_answered: number
  optional_total: number
  optional_answered: number
  /** Optional items by kind: behavior, surface, gap. */
  optional_by_kind?: Record<string, number>
  unanswered: string[]
  stale: string[]
  reconciled: boolean
  items: ReviewItem[]
}

export interface ImpactMissingSurface {
  id: string
  file: string
  title?: string
  keys: string[]
  confidence?: string
  reasons?: ImpactReason[]
  behaviors?: string[]
  review_key?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

export interface ImpactGap {
  id: string
  path: string
  status?: string
  title?: string
  confidence?: string
  reasons?: ImpactReason[]
  review_key?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

export interface ImpactBehavior {
  id: string
  title: string
  l0: string
  level?: string
  group?: string
  generated_at?: string
  confidence: Confidence | string
  reasons: ImpactReason[]
  touched: string[]
  claims_touched?: ImpactReason[]
  invariants_touched?: ImpactReason[]
  failure_modes_touched?: ImpactReason[]
  /** The claims and evidence items to re-read for this change (D-57). */
  reread?: RereadItem[]
  surfaces?: ImpactSurface[]
  /** False for a downstream (indirect) item: listed, but not blocking. */
  required?: boolean
  review_key?: string
  /** Content identity of this item's own slice of the diff (D-49). */
  item_fingerprint?: string
  disposition?: Disposition | null
  disposition_stale?: boolean
}

export interface ChangedFile {
  status: string
  added: number
  deleted: number
  old_path?: string
}

export interface Wording {
  key?: string
  value?: string
  anchor?: string
  uses?: string[]
  warning?: string
}

export interface WorktreeEvidence {
  module: string | null
  wording: Record<string, Wording[]>
  previews: Record<string, { anchor: string; edit: string; before: string; after: string }>
  files: Record<string, {
    ranges: [number, number][]
    removed: [number, number][]
    outside: boolean
    context?: { behavior: string; kind: string; distance: number; text: string; anchor: string }[]
  }>
}

export interface Impact {
  evidence?: WorktreeEvidence
  spec: string
  kind: string
  base: string
  head: string
  scope?: Scope | 'explicit'
  changed: number
  complete: boolean
  files: Record<string, ChangedFile>
  behaviors: ImpactBehavior[]
  surfaces: ImpactSurface[]
  missing_surfaces?: ImpactMissingSurface[]
  gaps?: ImpactGap[]
  unmodeled: string[]
  unmodeled_other?: string[]
  model_files?: string[]
  findings_near?: (Omit<Finding, 'kind'> & { kind?: string; anchor: string; gap: number })[]
  claims_touched?: number
  counts?: Record<string, number>
  review?: ReviewSummary | null
  /** Present when the selected report declares a survey. */
  survey?: Survey | null
  report?: string | null
  report_selection?: { reason?: string; ambiguous?: boolean; alternatives?: string[]; unresolved?: string[] } | null
  task_range?: string | null
}

export interface StaleMap {
  [nodeId: string]: string[]
}

export interface Health {
  status: 'ok' | 'needs-review' | 'error'
  errors: string[]
  warnings: string[]
  info: string[]
  stale: StaleMap
  /** Node ids reviewed in the worktree, awaiting a commit stamp. */
  pending?: Record<string, string[]>
  unmodeled: string[]
  claims: number
  anchors: number
  modeled_files: number
  coverage_files: number
  schema: number
  runtime: string
  /** Per-surface key and locale state from `verify`; absent on older runtimes. */
  surface_state?: Record<string, SurfaceHealth>
}

export interface ChangesView {
  status: ChangesStatus
  /** True only when a successful diff proved zero changes. */
  clean: boolean
  /** A previous payload exists but the latest request failed. */
  staleData: boolean
  changed: number
  behaviors: number
  surfaces: number
  unmodeled: number
  needsReview: number
  message: string
}

const EMPTY = {
  clean: false,
  staleData: false,
  changed: 0,
  behaviors: 0,
  surfaces: 0,
  unmodeled: 0,
  needsReview: 0,
}

function failureStatus(error: ApiFailure): ChangesStatus {
  if (error.code === 'no-model') return 'no-model'
  if (error.code === 'no-workspace') return 'no-workspace'
  return 'failed'
}

/**
 * Decide what the Changes tab is allowed to say.
 * `clean` is asserted only for a complete, error-free, zero-change diff.
 */
export function deriveChangesView(input: {
  sessionId?: string | undefined
  error?: ApiFailure | null | undefined
  data?: Impact | null | undefined
  scope: Scope
  health?: Health | null | undefined
}): ChangesView {
  const { sessionId, error, data, scope, health } = input
  const staleIds = Object.keys(health?.stale ?? {})
  const touchedIds = new Set((data?.behaviors ?? []).map(behavior => behavior.id))
  const needsReview = staleIds.filter(id => touchedIds.has(id)).length

  if (sessionId === undefined) {
    return { ...EMPTY, status: 'no-session', message: 'Ariadne needs a session to know which workspace to read.' }
  }
  if (error) {
    const status = failureStatus(error)
    if (status === 'no-workspace' || status === 'no-model' || data === null || data === undefined) {
      return { ...EMPTY, status, message: error.message }
    }
  }
  if (data === null || data === undefined) {
    return { ...EMPTY, status: 'loading', message: 'Reading the diff…' }
  }

  const counts = {
    changed: data.changed ?? 0,
    behaviors: data.behaviors?.length ?? 0,
    surfaces: data.surfaces?.length ?? 0,
    unmodeled: (data.unmodeled?.length ?? 0) + (data.unmodeled_other?.length ?? 0),
    needsReview,
  }
  const failed = error !== null && error !== undefined
  if (failed) {
    return {
      ...EMPTY,
      ...counts,
      status: 'failed',
      clean: false,
      staleData: true,
      message: error.message,
    }
  }
  if (data.complete !== true) {
    return {
      ...EMPTY,
      ...counts,
      status: 'incomplete',
      clean: false,
      staleData: false,
      message: 'The impact result is incomplete, so the tree is not known to be clean.',
    }
  }
  const clean = counts.changed === 0
  return {
    ...EMPTY,
    ...counts,
    status: clean ? 'clean' : 'changed',
    clean,
    staleData: false,
    message: clean
      ? scope === 'worktree'
        ? 'Working tree is clean.'
        : 'No changes in the selected task range.'
      : `${counts.changed} file${counts.changed === 1 ? '' : 's'} changed`,
  }
}

/** How many behaviors at each confidence tier; used for the summary line. */
export function confidenceCounts(data: Impact | null | undefined): Record<Confidence, number> {
  const out: Record<Confidence, number> = { direct: 0, surface: 0, broad: 0, indirect: 0 }
  for (const behavior of data?.behaviors ?? []) {
    const key = (behavior.confidence as Confidence)
    if (key in out) out[key] += 1
    else out.broad += 1
  }
  return out
}

/** Stable display order: evidence first, inference last. */
export const CONFIDENCE_ORDER: Confidence[] = ['direct', 'surface', 'broad', 'indirect']

export const CONFIDENCE_LABEL: Record<Confidence, string> = {
  direct: 'evidence lines changed',
  surface: 'surface text changed',
  broad: 'file is in declared scope',
  indirect: 'depends on a changed behavior',
}

/** Display titles for the separated review groups. */
export const IMPACT_GROUP_LABEL: Record<Confidence, string> = {
  direct: 'evidence lines changed',
  surface: 'surface-only behavior',
  broad: 'declared file scope only',
  indirect: 'downstream dependents',
}

export const REVIEW_STATUS_LABEL: Record<string, string> = {
  updated: 'updated',
  unaffected: 'unaffected',
  'needs-owner-decision': 'needs owner decision',
  'needs-model-coverage': 'needs model coverage',
  'out-of-scope': 'out of scope',
}

export function reviewStatusLabel(status: string | undefined): string {
  if (!status) return 'unreviewed'
  return REVIEW_STATUS_LABEL[status] ?? status.replace(/-/g, ' ')
}

export function dispositionCurrent(item: {
  disposition?: Disposition | null
  disposition_stale?: boolean
}): boolean {
  return item.disposition !== null && item.disposition !== undefined && item.disposition_stale !== true
}

export interface BehaviorGroup {
  confidence: Confidence
  label: string
  behaviors: ImpactBehavior[]
}

/** Separate evidence, broad scope, surface-only, and downstream review sets. */
export function impactGroups(data: Impact | null | undefined): BehaviorGroup[] {
  const groups: BehaviorGroup[] = []
  for (const confidence of CONFIDENCE_ORDER) {
    const behaviors = (data?.behaviors ?? []).filter(behavior => behavior.confidence === confidence)
    if (behaviors.length > 0) {
      groups.push({ confidence, label: IMPACT_GROUP_LABEL[confidence], behaviors })
    }
  }
  return groups
}

const REASON_LABEL: Record<string, string> = {
  claim: 'claim anchor',
  invariant: 'invariant anchor',
  failure_mode: 'failure-mode anchor',
  scope: 'file scope',
  dependent: 'reverse dependency',
  surface: 'surface linked to this behavior',
  'surface-file': 'surface file changed',
  'surface-key': 'surface key changed',
  'dependent-surface': 'surface of a dependent behavior',
  behavior: 'linked behavior',
  'missing-surface': 'copy with no modeled surface',
  unmodeled: 'code outside the model',
  'moved-from': 'code moved out of a modeled file',
  'moved-call': 'moved code calls this behavior',
}

export function reasonLabel(reason: ImpactReason): string {
  return REASON_LABEL[reason.kind] ?? reason.kind.replace(/_/g, ' ')
}

/** One line of evidence under a behavior. */
export function describeReason(reason: ImpactReason): string {
  const parts: string[] = [reasonLabel(reason)]
  if (reason.path) parts.push(reason.path)
  if (reason.from) parts.push(`from ${Array.isArray(reason.from) ? reason.from.join(', ') : reason.from}`)
  if (reason.member) parts.push(`calls ${reason.member}`)
  if (reason.anchor) parts.push(reason.anchor)
  if (reason.keys?.length) parts.push(reason.keys.join(', '))
  if (reason.via?.length) parts.push(reason.via.join(' → '))
  if (reason.status && reason.status !== 'modified') parts.push(reason.status)
  if (reason.changed?.length) parts.push(formatRanges(reason.changed))
  return parts.join(' · ')
}

/** Human line spans; an optional cap keeps a long unmodeled file scannable. */
export function formatRanges(ranges: [number, number][] | undefined, cap?: number): string {
  const all = ranges ?? []
  const shown = cap === undefined ? all : all.slice(0, cap)
  const text = shown
    .map(([start, end]) => start === end ? `line ${start}` : `lines ${start}-${end}`)
    .join(', ')
  const rest = all.length - shown.length
  return rest > 0 ? `${text} · +${rest} more` : text
}

/**
 * A surface changed itself when its file or a key it owns changed. A surface
 * returned only because a behavior declares it is linked copy, not edited copy.
 */
/** Use the same short handoff from the lead and the individual screen rows. */
export function changeCheck(rule: ImpactBehavior, surface?: ImpactSurface, data?: WorktreeEvidence, decisions?: Decision[]) {
  const first = surface && data?.wording[surface.id]?.[0]
  const preview = data?.previews[rule.id]
  const reason = rule.reasons.find(r => r.anchor && !r.optional_reason && (!preview || r.anchor === preview.anchor))
  const relevant = (decisions ?? []).filter(d => d.nodes?.includes(rule.id)
    && (d.status === 'open' || (d.status === 'decided' && d.source === 'owner')))
  const prompt = [
    [rule.id, reason?.anchor, reason?.text || rule.title].filter(Boolean).join(' · '),
    preview && [preview.edit !== reason?.anchor && preview.edit, preview.before && `- ${preview.before}`, `+ ${preview.after}`].filter(Boolean).join('\n'),
    surface && `${surface.id} · ${first?.key ?? surface.title ?? surface.file ?? ''}`,
    !first?.uses?.length && surface?.file, first?.value, first?.warning, first?.anchor, ...(first?.uses ?? []).slice(0, 2),
    ...relevant.map(d => `${d.id} (${d.status}): ${d.text}`),
    'Check the intended rule against the edit and any linked wording before changing either. Report tests and remaining manual checks.',
  ].filter(Boolean).join('\n')
  return { reason, preview, relevant, prompt }
}

export function surfaceChanged(surface: { reasons?: ImpactReason[] }): boolean {
  return (surface.reasons ?? []).some(reason =>
    reason.kind === 'surface-file' || reason.kind === 'surface-key' || reason.kind === 'missing-surface',
  )
}

export interface ImpactOrigin {
  id: string
  confidence: string
  kind: string
}

/** The node that started a dependent chain, with the strength of its reason. */
export function behaviorOrigin(behavior: ImpactBehavior): ImpactOrigin | null {
  const reason = behavior.reasons.find(item => item.kind === 'dependent' && item.origin !== undefined)
  if (reason?.origin === undefined) return null
  return {
    id: reason.origin,
    confidence: String(reason.origin_confidence ?? 'indirect'),
    kind: reason.origin_kind ?? '',
  }
}

/** True when a behavior has at least one anchored claim, invariant, or failure. */
export function hasAnchorEvidence(behavior: ImpactBehavior): boolean {
  return behavior.reasons.some(reason =>
    reason.kind === 'claim' || reason.kind === 'invariant' || reason.kind === 'failure_mode',
  )
}

// ------------------------------------------------------------------ by-file view
//
// D-50: the evidence-first tier list is still available, but the default view
// groups by the file the reader actually edited. Everything is derived from
// `behaviors[].reasons[]`: an anchor path is a direct hit, a `path` on a scope
// reason is an in-scope hit, and a dependent's `origin` files it under the
// file where its root already sits.

const ANCHOR_RANGE_TAIL = /:\d+(?:-\d+)?$/

/** The path part of `path:start-end`; an anchor without a range returns itself. */
function anchorPath(anchor: string | undefined): string | null {
  if (anchor === undefined) return null
  const path = anchor.replace(ANCHOR_RANGE_TAIL, '')
  return path.length > 0 ? path : null
}

/** Contiguous or overlapping `[start, end]` spans collapse into one. */
function mergeRanges(ranges: [number, number][]): [number, number][] {
  const sorted = [...ranges].sort((a, b) => a[0] - b[0] || a[1] - b[1])
  const merged: [number, number][] = []
  for (const [start, end] of sorted) {
    const last = merged[merged.length - 1]
    if (last !== undefined && start <= last[1] + 1) last[1] = Math.max(last[1], end)
    else merged.push([start, end])
  }
  return merged
}

/** Model nodes that declare this file (or its pre-rename path) in `files`. */
function sharedCount(path: string, oldPath: string | undefined, nodes: { files?: ScopeEntry[] }[] | undefined): number {
  let count = 0
  for (const node of nodes ?? []) {
    const files = (node.files ?? []).map(scopePath)
    if (files.includes(path) || (oldPath !== undefined && files.includes(oldPath))) count += 1
  }
  return count
}

/** Changed symbols the behavior's scope reason for `path` names (D-51). */
export function scopeSymbols(behavior: ImpactBehavior, path: string): string[] {
  const reason = (behavior.reasons ?? []).find(
    item => item.kind === 'scope' && item.path === path && (item.symbols?.length ?? 0) > 0,
  )
  return reason?.symbols ?? []
}

export interface ImpactFileGroup {
  path: string
  /** Changed line spans on this file, merged for the row label. */
  ranges: [number, number][]
  /** Anchored hits first, then residual in-scope hits; dependents collapse. */
  anchored: ImpactBehavior[]
  scope: ImpactBehavior[]
  downstream: ImpactBehavior[]
  /** Model nodes whose `files` list this path — the shared-file blast radius. */
  shared: number
}

export interface ImpactFileView {
  groups: ImpactFileGroup[]
  /** Returned behaviors no changed file can claim (copy-linked ones land here). */
  unfiled: ImpactBehavior[]
}

/**
 * One group per changed file the returned behaviors name, ordered by anchored
 * hits. A renamed file groups under its new path — anchors cite new positions.
 */
export function impactFileGroups(
  changes: Impact | null | undefined,
  nodes?: { files?: ScopeEntry[] }[] | undefined,
): ImpactFileView {
  const anchored = new Map<string, ImpactBehavior[]>()
  const scope = new Map<string, ImpactBehavior[]>()
  const ranges = new Map<string, [number, number][]>()
  const dependents: { behavior: ImpactBehavior; origin: string }[] = []
  const unfiled: ImpactBehavior[] = []

  const note = (map: Map<string, ImpactBehavior[]>, path: string, behavior: ImpactBehavior) => {
    const bucket = map.get(path)
    if (bucket === undefined) map.set(path, [behavior])
    else if (!bucket.includes(behavior)) bucket.push(behavior)
  }

  for (const behavior of changes?.behaviors ?? []) {
    let placed = false
    for (const reason of behavior.reasons ?? []) {
      if (reason.kind === 'claim' || reason.kind === 'invariant' || reason.kind === 'failure_mode') {
        const path = anchorPath(reason.anchor)
        if (path !== null) {
          note(anchored, path, behavior)
          ranges.set(path, [...(ranges.get(path) ?? []), ...(reason.changed ?? [])])
          placed = true
        }
      } else if (
        (reason.kind === 'scope' || reason.kind === 'moved-from' || reason.kind === 'moved-call')
        && reason.path !== undefined
      ) {
        // A move's destination file owns the row: the source behaviors read as
        // in-scope there, exactly like an edit to a file the node only names.
        note(scope, reason.path, behavior)
        ranges.set(reason.path, [...(ranges.get(reason.path) ?? []), ...(reason.changed ?? [])])
        placed = true
      }
    }
    if (!placed) {
      const origin = behaviorOrigin(behavior)
      if (origin !== null) dependents.push({ behavior, origin: origin.id })
      else unfiled.push(behavior)
    }
  }

  // "In scope" is the residual set: a behavior already anchored at this file
  // renders as a full row, so it does not count (or render) as compact scope.
  for (const [path, list] of scope) {
    const anchoredHere = anchored.get(path) ?? []
    const residual = list.filter(behavior => !anchoredHere.includes(behavior))
    // A scope hit whose anchored code names a changed symbol leads the plain
    // in-scope rows (D-51). Stable sort keeps the payload order inside each.
    residual.sort(
      (a, b) => Number(scopeSymbols(b, path).length > 0) - Number(scopeSymbols(a, path).length > 0),
    )
    scope.set(path, residual)
  }

  const files = changes?.files ?? {}
  const paths = [...new Set([...anchored.keys(), ...scope.keys()])].sort(
    (a, b) =>
      (anchored.get(b)?.length ?? 0) - (anchored.get(a)?.length ?? 0)
      || (scope.get(b)?.length ?? 0) - (scope.get(a)?.length ?? 0)
      || a.localeCompare(b),
  )
  const groups: ImpactFileGroup[] = paths.map(path => ({
    path,
    ranges: mergeRanges(ranges.get(path) ?? []),
    anchored: anchored.get(path) ?? [],
    scope: scope.get(path) ?? [],
    downstream: [],
    shared: sharedCount(path, files[path]?.old_path, nodes),
  }))

  for (const { behavior, origin } of dependents) {
    const group = groups.find(item =>
      item.anchored.some(hit => hit.id === origin) || item.scope.some(hit => hit.id === origin),
    )
    if (group === undefined) unfiled.push(behavior)
    else group.downstream.push(behavior)
  }

  return { groups, unfiled }
}

/** A changed file that at least `min` model nodes declare in `files` — a hub file. */
export interface SharedChangeFile {
  path: string
  count: number
}

export function sharedChangeFiles(
  changes: Impact | null | undefined,
  nodes?: { files?: ScopeEntry[] }[] | undefined,
  min = 5,
): SharedChangeFile[] {
  const files = changes?.files ?? {}
  const shared: SharedChangeFile[] = []
  for (const [path, record] of Object.entries(files)) {
    const count = sharedCount(path, record?.old_path, nodes)
    if (count >= min) shared.push({ path, count })
  }
  return shared.sort((a, b) => b.count - a.count || a.path.localeCompare(b.path))
}

// ------------------------------------------------------------------ domain lens
//
// A domain a direct hit paints gets a chip; domains reached only through
// scope, downstream, or copy collapse into the "also reaches" line.

export interface ImpactDomain {
  id: string
  title: string
  count: number
}

export interface ImpactDomainLens {
  direct: ImpactDomain[]
  reached: ImpactDomain[]
}

export function domainLens(changes: Impact | null | undefined, domains?: Domain[] | undefined): ImpactDomainLens {
  const titles = new Map((domains ?? []).map(domain => [domain.id, domain.title]))
  const counts = new Map<string, number>()
  const directIds = new Set<string>()
  for (const behavior of changes?.behaviors ?? []) {
    const id = domainOf(behavior.id)
    counts.set(id, (counts.get(id) ?? 0) + 1)
    if (behavior.confidence === 'direct') directIds.add(id)
  }
  const declared = (domains ?? []).map(domain => domain.id)
  const order = [
    ...declared.filter(id => counts.has(id)),
    ...[...counts.keys()].filter(id => !declared.includes(id)).sort(),
  ]
  const direct: ImpactDomain[] = []
  const reached: ImpactDomain[] = []
  for (const id of order) {
    const item: ImpactDomain = { id, title: titles.get(id) ?? id, count: counts.get(id) ?? 0 }
    if (directIds.has(id)) direct.push(item)
    else reached.push(item)
  }
  return { direct, reached }
}

export function statusLabel(status: string): string {
  switch (status) {
    case 'added': return 'added'
    case 'deleted': return 'deleted'
    case 'renamed': return 'renamed'
    case 'renamed-from': return 'renamed from'
    case 'copied': return 'copied'
    case 'untracked': return 'untracked'
    case 'modified': return 'modified'
    default: return status
  }
}

/** `prefix` comes from the model, so no repo path is hardcoded in the UI. */
export function shortenPath(path: string, prefix?: string): string {
  if (!prefix) return path
  return path.startsWith(prefix) ? path.slice(prefix.length) : path
}

/** Behaviors whose model changed since their generated_at. */
export function staleBehaviorIds(health: Health | null | undefined): string[] {
  return Object.keys(health?.stale ?? {})
}

// ------------------------------------------------------------------- model shape
//
// The pane reads the model.json payload directly. These types keep the client
// honest about which fields exist; nothing here is target-specific.

/**
 * The eight domain-agnostic claim kinds. `kind` is optional on a claim: models
 * written before the field existed stay valid and render as `untyped`.
 */
export const CLAIM_KINDS = [
  'trigger', 'order', 'guard', 'state', 'effect', 'rule', 'failure', 'surface',
] as const
export type ClaimKind = typeof CLAIM_KINDS[number]
export type ClaimKindValue = ClaimKind | 'untyped'

/** Meaning of each kind, used as the icon's title in the ledger. */
export const CLAIM_KIND_MEANING: Record<ClaimKind, string> = {
  trigger: 'what admits the work',
  order: 'sequencing, queueing, idempotency',
  guard: 'precondition before an effect',
  state: 'read or written state',
  effect: 'outbound effect',
  rule: 'computed rule or policy',
  failure: 'how failure arrives',
  surface: 'user-visible text',
}

export function isClaimKind(value: unknown): value is ClaimKind {
  return typeof value === 'string' && (CLAIM_KINDS as readonly string[]).includes(value)
}

export interface Claim { claim: string; anchor?: string; kind?: ClaimKind }
export interface Invariant { text: string; anchor?: string; anchors?: string[]; source?: string }
export interface FailureMode { text: string; anchor?: string; anchors?: string[] }
export interface NodeState { prefs?: string[]; [key: string]: unknown }

/**
 * A `files:` scope entry: a bare path, or a `{path, note}` mapping whose note
 * is the declared justification for impact scope without a claim anchor
 * (C-129). The pane must never render the raw entry — go through scopePath.
 */
export type ScopeEntry = string | { path?: string; note?: string; reason?: string }
export function scopePath(entry: ScopeEntry): string {
  return typeof entry === 'string' ? entry : String(entry?.path ?? '')
}
export function scopeNote(entry: ScopeEntry): string | undefined {
  if (typeof entry === 'string') return undefined
  const note = entry?.note ?? entry?.reason
  return note === undefined ? undefined : String(note)
}

export interface Node {
  id: string
  title: string
  l0: string
  status?: 'active' | 'retired'
  retired_by?: string
  replaced_by?: string | string[]
  level?: 'flow' | 'component'
  parent?: string
  group?: string
  order?: number
  generated_at?: string
  files?: ScopeEntry[]
  l1?: Claim[]
  invariants?: Invariant[]
  failure_modes?: FailureMode[]
  state?: NodeState
  depends_on?: string[]
  surfaces?: string[]
}

export interface SurfaceDef {
  id: string
  title?: string
  status?: 'active' | 'retired'
  retired_by?: string
  replaced_by?: string | string[]
  kind?: string
  file?: string
  keys?: string[]
  locales?: string | string[]
  note?: string
}

export interface SurfaceHealth {
  keys: number
  missing: string[]
  locales: { present: number; total: number; weakest?: string } | null
}

export interface Decision {
  id: string
  domain?: string
  status: string
  text: string
  rationale?: string
  source?: string
  date?: string
  nodes?: string[]
}

export interface DomainGroup { id: string; title: string; summary?: string }
export interface Domain { id: string; title: string; summary?: string; groups?: DomainGroup[] }
export interface Relationship { from: string; to: string; kind: string; via?: string; evidence?: string[] }

export interface Finding {
  id: string
  kind: string
  severity: 'high' | 'medium' | 'low'
  status: string
  text: string
  anchor?: string
  action?: string
  /** Whether the suggested action is disputed; absent means proposed (D-57). */
  action_status?: 'proposed' | 'disputed' | 'accepted' | string
  /** The evidence for a disputed action (D-57). */
  action_note?: string
  nodes?: string[]
  /** What the finding is about; absent on models written before the field. */
  scope?: string
  resolution?: string
  fixed_by?: string
  fixed_at?: string
}

export function activeFinding(finding: Pick<Finding, 'status'>): boolean {
  return finding.status === 'open' || finding.status === 'confirmed'
}

type FindingPrompt = Omit<Finding, 'kind'>

export function findingHandoff(item: FindingPrompt) {
  const disputed = item.action_status === 'disputed'
  const action = item.action?.trim()
  const suggestion = disputed || !action ? undefined
    : `${item.action_status === 'accepted' ? 'Accepted' : 'Proposed'} fix: ${action}`
  const objection = disputed ? `Disputed. Objection: ${item.action_note?.trim() || 'No reason recorded.'}` : undefined
  const text = [
    `${item.id} (${item.severity}): ${item.text}`,
    objection ?? suggestion,
    item.anchor,
    item.nodes?.join(', '),
    suggestion
      ? 'Verify against the code. Fix if warranted, update the model and record the outcome.'
      : 'Investigate before editing. Report evidence and recommend a next step.',
  ].filter(Boolean).join('\n')
  return { text, label: suggestion ? 'Copy task' : 'Copy investigation', objection, suggestion }
}

export interface ManualQa { status?: string; notes?: string; steps?: string[] }

export interface ReportSummary {
  what_changed?: { title: string; items: string[] }[]
  verification?: string[]
  residuals?: string[]
  manual_qa?: ManualQa | null
}

export interface Report {
  id: string
  kind: string
  title: string
  status: string
  base?: string
  head?: string
  before?: string
  summary?: ReportSummary
  behaviors?: { touched?: string[]; relevant?: string[] }
  findings?: string[]
  review?: { dispositions?: Disposition[] }
  /** A survey's own coverage claim and area checklist. */
  survey?: Survey
}

export interface Model {
  runtime?: string
  schema?: number
  title?: string
  /** Injected by the host: the workspace the model was read from. */
  repo?: string
  path_prefix?: string
  package_root?: string
  coverage_roots?: string[]
  code_extensions?: string[]
  nodes?: Node[]
  surfaces?: Record<string, SurfaceDef>
  domains?: Domain[]
  relationships?: Relationship[]
  findings?: Finding[]
  decisions?: Decision[]
  reports?: Report[]
  report?: Report | null
  report_selection?: {
    reason?: string
    ambiguous?: boolean
    alternatives?: string[]
    unresolved?: string[]
    task_range?: string | null
  } | null
}

export interface AnchorLine { number: number; text: string; hit: boolean }

export interface AnchorExcerpt {
  anchor: string
  path: string | null
  exists: boolean
  start: number | null
  end: number | null
  total_lines: number
  low: number
  high: number
  lines: AnchorLine[]
  error: string | null
}

export function domainOf(nodeId: string): string {
  return nodeId.includes('.') ? nodeId.split('.')[0] ?? 'other' : 'other'
}

export function compareNodes(a: Node, b: Node): number {
  return (a.order ?? 999) - (b.order ?? 999) || a.title.localeCompare(b.title)
}

export interface DomainSection {
  domain: Domain
  flows: Node[]
  components: Node[]
  /** False when the domain is declared but no node paints it yet. */
  painted: boolean
}

/** Current navigation excludes retired entries. Reports keep the original model. */
export function currentModel(model: Model): Model {
  const retired = new Set((model.nodes ?? []).filter(n => n.status === 'retired').map(n => n.id))
  const surfaces = Object.entries(model.surfaces ?? {})
  const removed = new Set(surfaces.filter(([, s]) => s.status === 'retired').map(([id]) => id))
  if (!retired.size && !removed.size) return model
  return {
    ...model,
    nodes: model.nodes?.filter(n => !retired.has(n.id)).map(n => ({
      ...n,
      depends_on: n.depends_on?.filter(id => !retired.has(id)),
      surfaces: n.surfaces?.filter(id => !removed.has(id)),
    })),
    surfaces: Object.fromEntries(surfaces.filter(([id]) => !removed.has(id))),
  }
}

/**
 * Every declared domain, painted or not, plus any domain a node introduces.
 * Declaration order is display order; undeclared domains follow by id.
 */
export function domainSections(model: Model): DomainSection[] {
  const nodes = model.nodes ?? []
  const byDomain = new Map<string, Node[]>()
  for (const node of nodes) {
    const id = domainOf(node.id)
    byDomain.set(id, [...(byDomain.get(id) ?? []), node])
  }
  const declared = model.domains ?? []
  const sections: DomainSection[] = declared.map(domain => {
    const list = (byDomain.get(domain.id) ?? []).slice()
    byDomain.delete(domain.id)
    return {
      domain,
      flows: list.filter(node => (node.level ?? 'flow') !== 'component').sort(compareNodes),
      components: list.filter(node => node.level === 'component').sort(compareNodes),
      painted: list.length > 0,
    }
  })
  for (const id of [...byDomain.keys()].sort()) {
    const list = byDomain.get(id) ?? []
    sections.push({
      domain: { id, title: id },
      flows: list.filter(node => (node.level ?? 'flow') !== 'component').sort(compareNodes),
      components: list.filter(node => node.level === 'component').sort(compareNodes),
      painted: true,
    })
  }
  return sections
}

/** Flatten `state` into readable chips without inventing keys. */
export function describeState(state: NodeState | undefined): { key: string; value: string }[] {
  if (state === undefined) return []
  const out: { key: string; value: string }[] = []
  for (const [key, raw] of Object.entries(state)) {
    if (raw === null || raw === undefined) continue
    const value = Array.isArray(raw)
      ? raw.map(item => typeof item === 'string' ? item : JSON.stringify(item)).join(', ')
      : typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    if (value.length === 0) continue
    out.push({ key: key.replace(/_/g, ' '), value })
  }
  return out
}

function stateValues(state: NodeState | undefined): string[] {
  if (state === undefined) return []
  return Object.values(state).flatMap(raw => {
    if (raw === null || raw === undefined) return []
    if (typeof raw === 'string' || typeof raw === 'number' || typeof raw === 'boolean') return [String(raw)]
    return [JSON.stringify(raw)]
  })
}

function surfaceText(surfaceId: string, surfaces: Record<string, SurfaceDef>): string {
  const surface = surfaces[surfaceId]
  if (surface === undefined) return surfaceId
  return [surface.id, surface.title ?? '', surface.file ?? '', surface.kind ?? '', ...(surface.keys ?? [])].join(' ')
}

export function nodeMatches(node: Node, query: string, surfaces: Record<string, SurfaceDef> = {}): boolean {
  const q = query.trim().toLowerCase()
  if (q.length === 0) return true
  const fields: string[] = [
    node.id, node.title, node.l0, node.level ?? 'flow', node.parent ?? '', node.group ?? '',
    node.generated_at ?? '',
    ...(node.files ?? []).flatMap(entry => [scopePath(entry), scopeNote(entry) ?? '']),
    ...(node.l1 ?? []).flatMap(claim => [claim.claim, claim.anchor ?? '']),
    ...(node.invariants ?? []).flatMap(inv => [inv.text, inv.anchor ?? '', ...(inv.anchors ?? [])]),
    ...(node.failure_modes ?? []).flatMap(failure => [
      failure.text, failure.anchor ?? '', ...(failure.anchors ?? []),
    ]),
    ...(node.depends_on ?? []),
    ...stateValues(node.state),
    ...(node.surfaces ?? []).map(id => surfaceText(id, surfaces)),
  ]
  return q.split(/\s+/).every(word => fields.join('\n').toLowerCase().includes(word))
}

export function decisionMatches(decision: Decision, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (q.length === 0) return true
  const fields = [
    decision.id, decision.text, decision.rationale ?? '', decision.status, decision.source ?? '',
    decision.date ?? '', decision.domain ?? '', ...(decision.nodes ?? []),
  ].join('\n').toLowerCase()
  return q.split(/\s+/).every(word => fields.includes(word))
}

export function surfaceMatches(surface: SurfaceDef, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (q.length === 0) return true
  const fields = [
    surface.id, surface.title ?? '', surface.kind ?? '', surface.file ?? '',
    ...(surface.keys ?? []), surface.note ?? '',
    Array.isArray(surface.locales) ? surface.locales.join(' ') : surface.locales ?? '',
  ].join('\n').toLowerCase()
  return q.split(/\s+/).every(word => fields.includes(word))
}

export interface SearchHits {
  flows: Node[]
  components: Node[]
  decisions: Decision[]
  surfaces: SurfaceDef[]
  total: number
}

/** Search everything a developer can read: claims, failures, state, deps, copy. */
export function searchModel(model: Model, query: string): SearchHits {
  const q = query.trim()
  if (q.length === 0) return { flows: [], components: [], decisions: [], surfaces: [], total: 0 }
  const surfaces = model.surfaces ?? {}
  const flows: Node[] = []
  const components: Node[] = []
  for (const section of domainSections(model)) {
    for (const node of section.flows) if (nodeMatches(node, q, surfaces)) flows.push(node)
    for (const node of section.components) if (nodeMatches(node, q, surfaces)) components.push(node)
  }
  const decisions = (model.decisions ?? []).filter(decision => decisionMatches(decision, q))
  const surfaceHits = Object.values(surfaces).filter(surface => surfaceMatches(surface, q))
  return {
    flows,
    components,
    decisions,
    surfaces: surfaceHits,
    total: flows.length + components.length + decisions.length + surfaceHits.length,
  }
}

/** Reports arrive oldest first (the runtime sorts by filename); newest first here. */
export function reportOrder(reports: Report[] | undefined): Report[] {
  return [...(reports ?? [])].reverse()
}

export function isUnfinished(report: Report): boolean {
  return report.status !== 'done' && report.status !== 'abandoned'
}

export function unfinishedReports(reports: Report[] | undefined): Report[] {
  return reportOrder(reports).filter(isUnfinished)
}

/** One line explaining what a report still owes, used by the queue. */
export function reportOutstanding(report: Report): string[] {
  const out: string[] = []
  if (isUnfinished(report)) out.push(report.status === 'partial' ? 'survey partial' : report.status)
  const qa = report.summary?.manual_qa
  if (qa?.status === 'pending') out.push('manual QA pending')
  const residuals = report.summary?.residuals ?? []
  if (residuals.length > 0) out.push(`${residuals.length} residual${residuals.length === 1 ? '' : 's'}`)
  return out
}

export type QaState = 'pending' | 'done' | 'not-needed' | 'missing'

export function manualQaState(report: Report | null | undefined): {
  state: QaState
  label: string
  notes?: string
  steps: string[]
} {
  const qa = report?.summary?.manual_qa
  if (qa === undefined || qa === null) {
    return { state: 'missing', label: 'no manual QA recorded', steps: [] }
  }
  const steps = qa.steps ?? []
  switch (qa.status) {
    case 'pending':
      return { state: 'pending', label: 'manual QA pending', notes: qa.notes, steps }
    case 'done':
      return { state: 'done', label: 'manual QA done', notes: qa.notes, steps }
    case 'not-needed':
      return { state: 'not-needed', label: 'manual QA not needed', notes: qa.notes, steps }
    default:
      return { state: 'missing', label: `manual QA status ${qa.status ?? 'unset'}`, notes: qa.notes, steps }
  }
}

/** What a report's `before` field means depends on its kind. */
export function beforeLabel(kind: string | undefined): string {
  switch (kind) {
    case 'fix': return 'the bug'
    case 'feature': return 'what was missing'
    case 'refactor': return 'the friction'
    case 'survey': return 'scope mapped'
    case 'docs': return 'what the docs did not cover'
    case 'chore': return 'why this changed'
    default: return 'context'
  }
}

/** Honest one-line locale state for a surface, from `verify`'s surface_state. */
export function surfaceLocaleLabel(surface: SurfaceDef, state: SurfaceHealth | undefined): string {
  if (state === undefined) return 'locale state not checked'
  const locales = state.locales
  if (locales === null) return 'no locale files declared'
  if (locales.present === 0) return `0/${locales.total} locales`
  if (locales.present >= locales.total) return `all ${locales.total} locales`
  return `${locales.present}/${locales.total} locales`
}

export function surfaceKeysLabel(surface: SurfaceDef, state: SurfaceHealth | undefined): string {
  const declared = surface.keys ?? []
  if (declared.length === 0) return 'no keys declared'
  const missing = state?.missing ?? []
  if (missing.length === 0) return `${declared.length} key${declared.length === 1 ? '' : 's'}`
  return `${declared.length - missing.length}/${declared.length} keys resolve`
}

// ------------------------------------------------------------ pane derivations
//
// Everything the redesigned pane shows as a count is derived here, so a ledger,
// meter, badge or proportion can never drift from the payload it describes.

/** How many claims of each kind a node declares; unknown kinds are `untyped`. */
export function shapeLedger(node: Node): { kind: ClaimKindValue; count: number }[] {
  const counts = new Map<ClaimKindValue, number>()
  for (const claim of node.l1 ?? []) {
    const kind: ClaimKindValue = isClaimKind(claim.kind) ? claim.kind : 'untyped'
    counts.set(kind, (counts.get(kind) ?? 0) + 1)
  }
  const out: { kind: ClaimKindValue; count: number }[] = []
  for (const kind of CLAIM_KINDS) {
    const count = counts.get(kind) ?? 0
    if (count > 0) out.push({ kind, count })
  }
  const untyped = counts.get('untyped') ?? 0
  if (untyped > 0) out.push({ kind: 'untyped', count: untyped })
  return out
}

/**
 * Claims in their original order, keeping the original one-based numbering even
 * when a kind isolates them (`03 05 06 12`). `null` means every claim.
 */
export function filteredClaims(
  claims: Claim[],
  isolate: ClaimKindValue | null,
): { claim: Claim; index: number }[] {
  return claims
    .map((claim, index) => ({ claim, index }))
    .filter(({ claim }) => isolate === null || (isClaimKind(claim.kind) ? claim.kind : 'untyped') === isolate)
}

/** One node in map order, with the domain/group/parent it is displayed under. */
export interface MapEntry {
  node: Node
  domain: Domain
  group?: DomainGroup
  parent?: Node
}

/**
 * Flatten the map in display order: declared domain, declared group, `order`,
 * then title. Components follow their parent; nodes whose parent is absent from
 * the model stay visible at the end of their domain rather than disappearing.
 */
export function walkMap(model: Model): MapEntry[] {
  const entries: MapEntry[] = []
  const emitted = new Set<string>()
  const nodes = model.nodes ?? []

  for (const section of domainSections(model)) {
    const { domain, flows, components } = section
    const children = new Map<string, Node[]>()
    for (const component of components) {
      const parent = component.parent ?? ''
      children.set(parent, [...(children.get(parent) ?? []), component])
    }
    const declared = new Map((domain.groups ?? []).map(group => [group.id, group]))

    const emit = (node: Node, group: DomainGroup | undefined, parent: Node | undefined) => {
      if (emitted.has(node.id)) return
      emitted.add(node.id)
      entries.push({
        node,
        domain,
        ...(group === undefined ? {} : { group }),
        ...(parent === undefined ? {} : { parent }),
      })
      for (const child of [...(children.get(node.id) ?? [])].sort(compareNodes)) {
        emit(child, group, node)
      }
    }

    const buckets = new Map<string, Node[]>()
    for (const flow of flows) {
      const key = flow.group ?? ''
      buckets.set(key, [...(buckets.get(key) ?? []), flow])
    }
    const keys: string[] = []
    for (const group of domain.groups ?? []) {
      if (buckets.has(group.id)) keys.push(group.id)
    }
    for (const key of [...buckets.keys()].sort()) {
      if (key === '' || keys.includes(key)) continue
      keys.push(key)
    }
    if (buckets.has('')) keys.push('')

    for (const key of keys) {
      const group = declared.get(key)
      for (const flow of [...(buckets.get(key) ?? [])].sort(compareNodes)) emit(flow, group, undefined)
    }

    // A component whose parent lives in another domain (or nowhere) is not
    // silently dropped: it is shown under its own domain.
    for (const component of [...components].sort(compareNodes)) {
      if (emitted.has(component.id)) continue
      emit(component, declared.get(component.group ?? ''), undefined)
    }
  }
  for (const node of nodes) {
    if (emitted.has(node.id)) continue
    emitted.add(node.id)
    entries.push({ node, domain: { id: domainOf(node.id), title: domainOf(node.id) } })
  }
  return entries
}

/** Previous/next in map order; null at the ends (or for an unknown id). */
export function mapNeighbors(entries: MapEntry[], id: string): { previous: MapEntry | null; next: MapEntry | null } {
  const index = entries.findIndex(entry => entry.node.id === id)
  if (index < 0) return { previous: null, next: null }
  return { previous: entries[index - 1] ?? null, next: entries[index + 1] ?? null }
}

export type FindingStatusFilter = 'all' | 'open' | 'confirmed'

/** What a finding is about: a code defect, a copy defect, or model debt. */
export type FindingScope = 'code' | 'model' | 'copy'
/** 'unscoped' is the honest bucket for models written before `scope` existed. */
export type FindingScopeFilter = 'all' | FindingScope | 'unscoped'

/** One node is one behavior; past this many claims it is two. Mirrors the runtime. */
export const CLAIM_BUDGET = 8

export interface FindingTriage {
  /** Live (open or confirmed) findings, filtered by status, kind, and scope. */
  live: Finding[]
  fixed: Finding[]
  dismissed: Finding[]
  /** Corrected findings: the text was wrong, the model changed. Never queued. */
  corrected: Finding[]
  /** Counts of live findings by status (kind and scope filters do not affect these). */
  status: Record<FindingStatusFilter | 'other', number>
  /** Kind counts recomputed inside the active status and scope filters. */
  kinds: { kind: string; count: number }[]
  /** Scope counts inside the active status filter; `unscoped` for absent scope. */
  scopes: { scope: string; count: number }[]
  /** Proportions of all live findings, never fixed, dismissed, or corrected ones. */
  severity: Record<'high' | 'medium' | 'low', number>
}

const SEVERITY_RANK: Record<string, number> = { high: 0, medium: 1, low: 2 }
const FINDING_STATUS_RANK: Record<string, number> = { open: 0, confirmed: 1 }

function compareFindings(a: Finding, b: Finding): number {
  return (SEVERITY_RANK[a.severity] ?? 3) - (SEVERITY_RANK[b.severity] ?? 3)
    || (FINDING_STATUS_RANK[a.status] ?? 2) - (FINDING_STATUS_RANK[b.status] ?? 2)
    || a.id.localeCompare(b.id, undefined, { numeric: true })
}

/** The triage queue: fixed, dismissed, and corrected findings are archived. */
export function findingTriage(
  findings: Finding[] | undefined,
  filters: { status?: FindingStatusFilter; kind?: string | null; scope?: FindingScopeFilter } = {},
): FindingTriage {
  const status = filters.status ?? 'all'
  const kind = filters.kind ?? null
  const scope = filters.scope ?? 'all'
  const all = [...(findings ?? [])]
  const live = all.filter(activeFinding).sort(compareFindings)
  const fixed = all.filter(finding => finding.status === 'fixed').sort(compareFindings)
  const dismissed = all.filter(finding => finding.status === 'dismissed').sort(compareFindings)
  const corrected = all.filter(finding => finding.status === 'corrected').sort(compareFindings)
  const inStatus = status === 'all' ? live : live.filter(finding => finding.status === status)
  const inScope = scope === 'all'
    ? inStatus
    : inStatus.filter(finding => (finding.scope ?? 'unscoped') === scope)
  const counts = new Map<string, number>()
  for (const finding of inScope) counts.set(finding.kind, (counts.get(finding.kind) ?? 0) + 1)
  const kinds = [...counts.entries()]
    .map(([label, count]) => ({ kind: label, count }))
    .sort((a, b) => b.count - a.count || a.kind.localeCompare(b.kind))
  const scopeCounts = new Map<string, number>()
  for (const finding of inStatus) {
    const label = finding.scope ?? 'unscoped'
    scopeCounts.set(label, (scopeCounts.get(label) ?? 0) + 1)
  }
  const scopes = [...scopeCounts.entries()]
    .map(([label, count]) => ({ scope: label, count }))
    .sort((a, b) => b.count - a.count || a.scope.localeCompare(b.scope))
  const severity = { high: 0, medium: 0, low: 0 }
  for (const finding of live) {
    if (finding.severity in severity) severity[finding.severity] += 1
  }
  return {
    live: kind === null ? inScope : inScope.filter(finding => finding.kind === kind),
    fixed,
    dismissed,
    corrected,
    status: {
      all: live.length,
      open: live.filter(finding => finding.status === 'open').length,
      confirmed: live.filter(finding => finding.status === 'confirmed').length,
      other: live.filter(finding => finding.status !== 'open' && finding.status !== 'confirmed').length,
    },
    kinds,
    scopes,
    severity,
  }
}

/** Numeric order of a decision id (`D-010` → 10); non-standard ids sort first. */
export function decisionNumber(id: string): number {
  const match = /(\d+)\s*$/.exec(id)
  return match === null ? 0 : Number(match[1])
}

export interface DecisionGroup {
  domain: string
  decisions: Decision[]
}

export interface DecisionRegister {
  /** Open questions, oldest id first: the only queue waiting on a human. */
  open: Decision[]
  /** Rulings grouped by domain; unassigned rulings use the empty domain. */
  decided: DecisionGroup[]
  superseded: Decision[]
}

/** Partition decisions into a queue (open) and a register (ruled/superseded). */
export function decisionRegister(decisions: Decision[] | undefined): DecisionRegister {
  const all = decisions ?? []
  const open = all
    .filter(decision => decision.status === 'open')
    .sort((a, b) => decisionNumber(a.id) - decisionNumber(b.id) || a.id.localeCompare(b.id, undefined, { numeric: true }))
  const superseded = all
    .filter(decision => decision.status === 'superseded')
    .sort((a, b) => decisionNumber(b.id) - decisionNumber(a.id))
  const decided = all.filter(decision => decision.status !== 'open' && decision.status !== 'superseded')
  const groups = new Map<string, Decision[]>()
  for (const decision of decided) {
    const key = decision.domain ?? ''
    groups.set(key, [...(groups.get(key) ?? []), decision])
  }
  const order = [...groups.keys()].sort((a, b) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)))
  return {
    open,
    decided: order.map(domain => ({
      domain,
      decisions: [...(groups.get(domain) ?? [])].sort((a, b) => decisionNumber(b.id) - decisionNumber(a.id)),
    })),
    superseded,
  }
}

/** The first clause of a sentence, used as a one-line action title. */
export function firstClause(text: string): string {
  const trimmed = text.trim()
  const match = /^(.+?)(?::|;|\.\s|\.$|$)/.exec(trimmed)
  return (match?.[1] ?? trimmed).trim()
}

export interface LeadMetric {
  label: string
  value: string
  risk?: boolean
}

export interface ReportLead {
  tone: 'accent' | 'warn' | 'ok'
  kicker: string
  title: string
  sub?: string
  metrics: LeadMetric[]
  /** True only when `title` is an action the payload actually recorded. */
  actionable: boolean
}

function reviewOptional(review: ReviewSummary | null | undefined): number {
  if (review === null || review === undefined) return 0
  return Math.max(0, review.optional_total - review.optional_answered)
}

function resumeMetrics(report: Report, review: ReviewSummary | null | undefined): LeadMetric[] {
  const residuals = report.summary?.residuals ?? []
  const metrics: LeadMetric[] = []
  if (residuals.length > 0) metrics.push({ label: residuals.length === 1 ? 'residual' : 'residuals', value: String(residuals.length), risk: true })
  if (review !== null && review !== undefined) {
    metrics.push({
      label: 'answered',
      value: `${review.required_answered}/${review.required_total}`,
      risk: review.required_answered < review.required_total,
    })
  }
  const optional = reviewOptional(review)
  if (optional > 0) metrics.push({ label: optional === 1 ? 'optional item' : 'optional items', value: String(optional), risk: true })
  return metrics
}

/**
 * The one thing a report owes, as a tier-1 claim. Actionable text is only ever
 * taken from the payload: a report with no QA step and no residual says so
 * instead of receiving an invented action (A-01's honesty rule, D-27).
 */
export function reportLead(report: Report, review?: ReviewSummary | null): ReportLead {
  const qa = manualQaState(report)
  const residuals = report.summary?.residuals ?? []
  const range = `${report.base ?? 'base'} → ${report.head ?? 'worktree'}`

  if (report.status === 'in-progress') {
    const step = qa.state === 'pending' ? qa.steps[0] : undefined
    const residual = step === undefined ? residuals[0] : undefined
    const title = step !== undefined ? step : residual !== undefined ? firstClause(residual) : report.title
    const notes = qa.state === 'pending' && qa.notes !== undefined && qa.notes.length > 0 ? qa.notes : undefined
    const absence = step === undefined && residual === undefined ? reportOutstanding(report).join(' · ') : undefined
    const sub = notes ?? absence
    return {
      tone: 'accent',
      kicker: 'WAITING ON YOU',
      title,
      ...(sub === undefined || sub.length === 0 ? {} : { sub }),
      metrics: resumeMetrics(report, review),
      actionable: step !== undefined || residual !== undefined,
    }
  }

  if (report.status === 'partial') {
    const outstanding = reportOutstanding(report)
    return {
      tone: 'warn',
      kicker: 'MODEL COVERAGE DEBT',
      title: outstanding.length > 0 ? outstanding.join(' · ') : 'survey partial',
      sub: report.title,
      metrics: review === null || review === undefined
        ? []
        : [{
            label: 'behaviors answered',
            value: `${review.required_answered}/${review.required_total}`,
            risk: review.required_answered < review.required_total,
          }],
      actionable: false,
    }
  }

  if (report.status === 'done' || report.status === 'abandoned') {
    const owed = review !== null && review !== undefined && review.unanswered.length === 0
    return {
      tone: 'ok',
      kicker: 'CLOSED RANGE',
      title: report.title,
      metrics: [
        { label: 'range', value: range },
        ...(review === null || review === undefined
          ? []
          : [{ label: 'review', value: owed ? 'no review answers are owed' : `${review.unanswered.length} still owed` }]),
      ],
      actionable: false,
    }
  }

  return {
    tone: 'accent',
    kicker: 'REPORT',
    title: report.title,
    sub: `status ${report.status === '' ? '(unset)' : report.status}`,
    metrics: [{ label: 'range', value: range }],
    actionable: false,
  }
}

export interface ChangeFacts {
  files: number
  behaviors: number
  text: number
  unmodeled: number
  /** Behaviors with a changed anchor (direct) or changed copy (surface). */
  evidence: number
  /** Behaviors whose file is in declared scope but no anchor overlaps. */
  scope: number
  /** Reverse-dependency behaviors, not independently touched. */
  downstream: number
  /** Copy whose file or key changed, plus copy with no modeled surface. */
  changedCopy: number
  /** Copy returned only because a behavior declares it. */
  linkedCopy: number
  codeGaps: number
  otherFiles: number
  modelFiles: number
  findings: number
  /** Only a complete, successful, zero-change diff reads as clean. */
  clean: boolean
}

/** The four figures at the top of Changes, derived from the payload. */
export function changeFacts(data: Impact | null | undefined, view: ChangesView): ChangeFacts {
  const behaviors = data?.behaviors ?? []
  const surfaces = data?.surfaces ?? []
  const missing = data?.missing_surfaces ?? []
  let evidence = 0
  let scope = 0
  let downstream = 0
  for (const behavior of behaviors) {
    if (behavior.confidence === 'direct' || behavior.confidence === 'surface') evidence += 1
    else if (behavior.confidence === 'broad') scope += 1
    else downstream += 1
  }
  const changedSurfaces = surfaces.filter(surfaceChanged).length
  const changedCopy = changedSurfaces + missing.length
  const codeGaps = data?.gaps !== undefined ? data.gaps.length : (data?.unmodeled?.length ?? 0)
  const otherFiles = (data?.unmodeled_other ?? []).length
  return {
    files: data?.changed ?? 0,
    behaviors: behaviors.length,
    text: surfaces.length + missing.length,
    unmodeled: codeGaps + otherFiles,
    evidence,
    scope,
    downstream,
    changedCopy,
    linkedCopy: surfaces.length - changedSurfaces,
    codeGaps,
    otherFiles,
    modelFiles: (data?.model_files ?? []).length,
    findings: (data?.findings_near ?? []).filter(activeFinding).length,
    clean: view.clean,
  }
}
