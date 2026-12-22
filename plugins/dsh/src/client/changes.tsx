import { DirectEvidence, EvidenceIndex } from './evidence.tsx'
import { FindingRow } from './findings.tsx'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Anchor, Band, BandLead, Caret, CopyButton, FactRow, Icon, Lead, Meter, Split, TextRow,
  clamp, readPreference, writePreference,
} from './bits.tsx'
import {
  CONFIDENCE_LABEL,
  CONFIDENCE_ORDER,
  activeFinding,
  beforeLabel,
  behaviorOrigin,
  changeCheck,
  changeFacts,
  confidenceCounts,
  describeReason,
  dispositionCurrent,
  domainLens,
  domainOf,
  formatRanges,
  impactFileGroups,
  impactGroups,
  manualQaState,
  reasonLabel,
  reportLead,
  reportOrder,
  REVIEW_STATUS_LABEL,
  reviewStatusLabel,
  sharedChangeFiles,
  shortenPath,
  statusLabel,
  surfaceChanged,
} from './state.ts'
import type {
  ChangeFacts,
  ChangesView,
  Confidence,
  Decision,
  Disposition,
  Domain,
  Health,
  Impact,
  ImpactBehavior,
  ImpactDomainLens,
  ImpactFileGroup,
  ImpactFileView,
  ImpactGap,
  ImpactMissingSurface,
  ImpactReason,
  ImpactSurface,
  Node,
  Report,
  ReportLead,
  ReviewSummary,
  SharedChangeFile,
} from './state.ts'

const fs = (n: number) => `calc(var(--dsh-content-font-size, 14px) * ${(n / 14).toFixed(3)} * var(--ari-scale, 1))`
const mono = { fontFamily: 'var(--dsh-font-family-code, ui-monospace, Menlo, monospace)' } as const

type NodeLite = Pick<Node, 'id' | 'title' | 'files'>
interface ReportSelection {
  reason?: string
  ambiguous?: boolean
  alternatives?: string[]
  unresolved?: string[]
}

const KIND_COLOR: Record<string, string> = {
  fix: 'var(--ari-high)', feature: 'var(--ari-low)', refactor: 'var(--ari-medium)',
  chore: 'var(--ari-muted)', docs: 'var(--ari-muted)', survey: 'var(--ari-muted)',
}

const CONFIDENCE_COLOR: Record<Confidence, string> = {
  direct: 'var(--ari-low)',
  surface: 'var(--ari-medium)',
  broad: 'var(--ari-muted)',
  indirect: 'var(--ari-dim)',
}

const REASON_ICON: Record<string, string> = {
  claim: 'claim', invariant: 'invariant', failure_mode: 'failure', scope: 'change',
  dependent: 'arrow', surface: 'surface', 'surface-file': 'surface', 'surface-key': 'surface',
  behavior: 'surface', 'dependent-surface': 'surface', 'missing-surface': 'surface', unmodeled: 'change',
  'moved-from': 'arrow', 'moved-call': 'arrow',
}

const GROUP_ICON: Record<Confidence, string> = {
  direct: 'claim',
  surface: 'surface',
  broad: 'file',
  indirect: 'edge',
}

const DISPOSITION_COLOR: Record<string, string> = {
  updated: 'var(--ari-ok)',
  unaffected: 'var(--ari-muted)',
  'needs-owner-decision': 'var(--ari-medium)',
  'needs-model-coverage': 'var(--ari-medium)',
}

const STATUS_COLOR: Record<string, string> = {
  'in-progress': 'var(--ari-low)',
  partial: 'var(--ari-medium)',
  done: 'var(--ari-ok)',
  abandoned: 'var(--ari-muted)',
}

export interface DispositionInput {
  /** One review item, or a whole group answered with the shared status/note. */
  item?: string | undefined
  items?: string[] | undefined
  status?: string | undefined
  note?: string | undefined
  clear?: boolean | undefined
}

/** Gaps from the review plus changed files the payload only lists as unmodeled. */
function coverageGaps(changes: Impact | null | undefined): ImpactGap[] {
  const gaps = changes?.gaps ?? []
  const known = new Set(gaps.map(gap => gap.path))
  const extra = (changes?.unmodeled ?? [])
    .filter(path => !known.has(path))
    .map(path => ({ id: path, path, status: '', review_key: `gap:${path}` }))
  return [...gaps, ...extra]
}

function StatusPill({ status, small = false }: { status: string; small?: boolean | undefined }) {
  const color = STATUS_COLOR[status] ?? 'var(--ari-muted)'
  return (
    <span style={{
      ...mono, fontSize: fs(small ? 8.8 : 9.2), color, flex: 'none',
      border: `1px solid ${color}`, borderRadius: 4, padding: '0 4px', lineHeight: 1.5,
    }}>{status}</span>
  )
}

function NodeLink({ id, label, onOpen }: {
  id: string
  label?: string | undefined
  onOpen?: ((id: string) => void) | undefined
}) {
  const [hover, setHover] = useState(false)
  if (onOpen === undefined) {
    return <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)' }}>{label ?? id}</span>
  }
  return (
    <button
      onClick={() => onOpen(id)}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      title={`open ${id} in Behavior`}
      style={{
        ...mono, fontSize: fs(9.2), border: 'none', background: 'transparent', padding: 0,
        cursor: 'pointer', display: 'inline-flex', alignItems: 'baseline', gap: 3,
        color: hover ? 'var(--ari-title)' : 'var(--ari-muted)', maxWidth: '100%',
      }}
    >
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', textDecoration: hover ? 'underline' : 'none' }}>
        {label ?? id}
      </span>
      <span aria-hidden="true">→</span>
    </button>
  )
}

const reviewNotes: Record<string, { placeholder: string; required: boolean }> = {
  unaffected: { placeholder: 'reason (required)', required: true },
  'out-of-scope': { placeholder: 'owning task or report (required)', required: true },
  'needs-owner-decision': { placeholder: 'question for the owner', required: false },
  'needs-model-coverage': { placeholder: 'what stays unmapped', required: false },
}

function ReviewNote({ label, prompt, busy, note, setNote, onSave }: {
  label: string; prompt: typeof reviewNotes[string]; busy: boolean
  note: string; setNote: (text: string) => void; onSave: () => void
}) {
  const invalid = prompt.required && !note.trim()
  return (
    <>
      <input
        aria-label={`reason for ${label}`}
        value={note}
        onChange={event => setNote(event.target.value)}
        required={prompt.required}
        placeholder={prompt.placeholder}
        style={{
          border: '1px solid var(--ari-line)', borderRadius: 4, background: 'var(--ari-bg)',
          color: 'var(--ari-body)', fontSize: fs(9.4), padding: '1px 4px', minWidth: 90, flex: 1,
        }}
      />
      <button
        onClick={onSave}
        disabled={busy || invalid}
        style={{
          border: '1px solid var(--ari-line)', borderRadius: 4, background: 'var(--ari-panel)',
          color: invalid ? 'var(--ari-muted)' : 'var(--ari-body)',
          fontSize: fs(9.4), padding: '0 6px',
          cursor: invalid ? 'default' : 'pointer',
        }}
      >save</button>
    </>
  )
}

function ReviewControl({ item, disabledReason, onDisposition, hidden }: {
  item: {
    review_key?: string | undefined
    disposition?: Disposition | null | undefined
    disposition_stale?: boolean | undefined
    title?: string | undefined
  }
  disabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
  hidden?: boolean | undefined
}) {
  const key = item.review_key
  const current = dispositionCurrent(item)
  const disposition = item.disposition
  const [editing, setEditing] = useState(false)
  const [choice, setChoice] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (!key || hidden) return null

  const save = async (status: string, reason: string) => {
    if (!onDisposition || busy) return
    setBusy(true)
    setError(null)
    try {
      await onDisposition({ item: key, status, note: reason })
      setEditing(false)
      setChoice('')
      setNote('')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(false)
    }
  }

  const clear = async () => {
    if (!onDisposition || busy) return
    setBusy(true)
    setError(null)
    try {
      await onDisposition({ item: key, clear: true })
      setEditing(false)
      setChoice('')
      setNote('')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(false)
    }
  }

  const choose = (value: string) => {
    setChoice(value)
    if (value === '') return
    if (reviewNotes[value]) {
      setEditing(true)
      setNote(disposition?.status === value ? disposition.note ?? '' : '')
      return
    }
    void save(value, '')
  }

  const label = item.title ?? key
  const disabled = disabledReason !== undefined || onDisposition === undefined
  const prompt = reviewNotes[choice]

  return (
    <div title={disabledReason} style={{ marginTop: 5, display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <span style={{ fontSize: fs(9.2), color: 'var(--ari-muted)', flex: 'none' }}>review</span>
      {current ? (
        <span title={disposition?.note ?? ''} style={{
          fontSize: fs(9.4), color: DISPOSITION_COLOR[disposition?.status ?? ''] ?? 'var(--ari-body)',
          border: `1px solid ${DISPOSITION_COLOR[disposition?.status ?? ''] ?? 'var(--ari-line)'}`,
          borderRadius: 4, padding: '0 5px', flex: 'none',
        }}>{reviewStatusLabel(disposition?.status)}</span>
      ) : (
        <span style={{
          fontSize: fs(9.2), color: 'var(--ari-medium)', border: '1px solid var(--ari-medium)',
          borderRadius: 4, padding: '0 5px', flex: 'none',
        }}>{item.disposition_stale ? 'stale' : 'unreviewed'}</span>
      )}
      {disposition?.note && (
        <span style={{ fontSize: fs(9.4), color: 'var(--ari-muted)', ...clamp(2), minWidth: 0 }}>{disposition.note}</span>
      )}
      {disabled ? null : current && !editing ? (
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 5, flex: 'none' }}>
          <button
            onClick={() => { setEditing(true); setChoice(disposition?.status ?? ''); setNote(disposition?.note ?? '') }}
            style={{ border: 'none', background: 'transparent', color: 'var(--ari-muted)', cursor: 'pointer', fontSize: fs(9.4), padding: 0 }}
          >change</button>
          <button
            onClick={() => { void clear() }}
            style={{ border: 'none', background: 'transparent', color: 'var(--ari-muted)', cursor: 'pointer', fontSize: fs(9.4), padding: 0 }}
          >clear</button>
        </span>
      ) : (
        <>
          <select
            aria-label={`review ${label}`}
            value={choice}
            disabled={busy}
            onChange={event => choose(event.target.value)}
            style={{
              border: '1px solid var(--ari-line)', borderRadius: 4, background: 'var(--ari-bg)',
              color: 'var(--ari-dim)', fontSize: fs(9.4), padding: '0 2px', maxWidth: 135,
            }}
          >
            <option value="">review…</option>
            {Object.entries(REVIEW_STATUS_LABEL).map(([value, text]) => (
              <option key={value} value={value}>{text}</option>
            ))}
          </select>
          {prompt && (
            <>
              <ReviewNote label={label} prompt={prompt} busy={busy} note={note} setNote={setNote}
                onSave={() => void save(choice, note)} />
            </>
          )}
          {busy && <span style={{ fontSize: fs(9.2), color: 'var(--ari-muted)' }}>saving…</span>}
          {editing && !busy && (
            <button
              onClick={() => { setEditing(false); setChoice(''); setNote(''); setError(null) }}
              style={{ border: 'none', background: 'transparent', color: 'var(--ari-muted)', cursor: 'pointer', fontSize: fs(9.4), padding: 0 }}
            >cancel</button>
          )}
        </>
      )}
      {error && <span style={{ fontSize: fs(9.2), color: 'var(--ari-high)', flexBasis: '100%' }}>{error}</span>}
    </div>
  )
}

/**
 * One status and note for a whole group of review items, posted as `items`
 * (Step 4: "all downstream of X: unaffected, because…" is one write). The
 * per-item ReviewControl stays on every row for an individual answer.
 */
function GroupReviewControl({ items, label, disabledReason, onDisposition }: {
  items: string[]
  /** What the group is, for the control's label: "downstream of demo.one". */
  label: string
  disabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
}) {
  const [choice, setChoice] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (items.length === 0) return null

  const save = async (status: string, reason: string) => {
    if (!onDisposition || busy) return
    setBusy(true)
    setError(null)
    try {
      await onDisposition({ items, status, note: reason })
      setChoice('')
      setNote('')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(false)
    }
  }

  const choose = (value: string) => {
    setChoice(value)
    if (value === '') return
    setNote('')
    if (reviewNotes[value]) return
    void save(value, '')
  }

  const disabled = disabledReason !== undefined || onDisposition === undefined
  const prompt = reviewNotes[choice]

  return (
    <span title={disabledReason} style={{ display: 'inline-flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      {disabled ? null : (
        <>
          <select
            aria-label={`review all ${label}`}
            value={choice}
            disabled={busy}
            onChange={event => choose(event.target.value)}
            style={{
              border: '1px solid var(--ari-line)', borderRadius: 4, background: 'var(--ari-bg)',
              color: 'var(--ari-dim)', fontSize: fs(9.4), padding: '0 2px', maxWidth: 135,
            }}
          >
            <option value="">review all…</option>
            {Object.entries(REVIEW_STATUS_LABEL).map(([value, text]) => (
              <option key={value} value={value}>{text}</option>
            ))}
          </select>
          {prompt && (
            <>
              <ReviewNote label={label} prompt={prompt} busy={busy} note={note} setNote={setNote}
                onSave={() => void save(choice, note)} />
              <button
                onClick={() => { setChoice(''); setNote(''); setError(null) }}
                style={{ border: 'none', background: 'transparent', color: 'var(--ari-muted)', cursor: 'pointer', fontSize: fs(9.4), padding: 0 }}
              >cancel</button>
            </>
          )}
          {busy && <span style={{ fontSize: fs(9.2), color: 'var(--ari-muted)' }}>saving…</span>}
          {error && <span style={{ fontSize: fs(9.2), color: 'var(--ari-high)', flexBasis: '100%' }}>{error}</span>}
        </>
      )}
    </span>
  )
}

/** One review row in the Tasks bands: confidence dot, title, link, control. */
function ReviewBehaviorRow({ behavior, reviewDisabledReason, onDisposition, onOpenBehavior }: {
  behavior: ImpactBehavior
  reviewDisabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '6px 0' }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', minWidth: 0 }}>
        <span style={{
          width: 5, height: 5, borderRadius: 3, flex: 'none',
          background: CONFIDENCE_COLOR[behavior.confidence as Confidence] ?? 'var(--ari-muted)',
        }} />
        <span style={{ fontSize: fs(11.4), fontWeight: 620, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>{behavior.title}</span>
        <span style={{ marginLeft: 'auto', flex: 'none' }}><NodeLink id={behavior.id} onOpen={onOpenBehavior} /></span>
      </div>
      <ReviewControl item={behavior} disabledReason={reviewDisabledReason} onDisposition={onDisposition} />
    </div>
  )
}

function Retry({ onClick }: { onClick: () => void }) {
  return (
    <button onClick={onClick} style={{
      marginTop: 7, border: 'none', background: 'transparent', color: 'var(--ari-muted)',
      padding: 0, fontSize: fs(9.2), cursor: 'pointer', textDecoration: 'underline', textUnderlineOffset: 2,
    }}>retry</button>
  )
}

function ReasonRow({ reason, prefix }: { reason: ImpactReason; prefix?: string | undefined }) {
  // Scope reasons only carry `text` when the anchored code names a changed
  // symbol (D-51), so the detail line is also what names the link.
  const detail = reason.text && ['claim', 'invariant', 'failure_mode', 'scope'].includes(reason.kind) ? reason.text : null
  const text = describeReason(reason.path ? { ...reason, path: shortenPath(reason.path, prefix) } : reason)
  return (
    <div style={{ display: 'flex', gap: 7, padding: '2px 0', alignItems: 'flex-start' }}>
      <span style={{ color: 'var(--ari-muted)', flex: 'none', marginTop: 3 }}>
        <Icon name={REASON_ICON[reason.kind] ?? 'claim'} size={10} />
      </span>
      <div style={{ minWidth: 0 }}>
        <div title={text} style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', lineHeight: 1.5, ...clamp(2) }}>
          {text}
        </div>
        {detail && (
          <div style={{ fontSize: fs(11), color: 'var(--ari-body)', lineHeight: 1.55, marginTop: 1, ...clamp(3) }}>
            {detail}
          </div>
        )}
      </div>
    </div>
  )
}

/** The figures at the top of Changes, each with its own mono label. */
function Facts({ facts, shared = [] }: { facts: ChangeFacts; shared?: SharedChangeFile[] | undefined }) {
  const behaviorDetail = [
    facts.evidence > 0 ? `${facts.evidence} evidence` : '',
    facts.scope > 0 ? `${facts.scope} scope` : '',
    facts.downstream > 0 ? `${facts.downstream} downstream` : '',
  ].filter(part => part.length > 0).join(' · ')
  const copyDetail = [
    facts.changedCopy > 0 ? `${facts.changedCopy} changed` : '',
    facts.linkedCopy > 0 ? `${facts.linkedCopy} linked` : '',
  ].filter(part => part.length > 0).join(' · ')
  const unmodeledDetail = [
    facts.codeGaps > 0 ? `${facts.codeGaps} code` : '',
    facts.otherFiles > 0 ? `${facts.otherFiles} other` : '',
  ].filter(part => part.length > 0).join(' · ')
  const items: { label: string; value: number; detail?: string; title?: string }[] = [
    { label: 'files', value: facts.files, ...(facts.modelFiles > 0 ? { detail: `${facts.modelFiles} model` } : {}) },
    { label: 'behaviors', value: facts.behaviors, ...(behaviorDetail.length > 0 ? { detail: behaviorDetail } : {}) },
    { label: 'text', value: facts.text, ...(copyDetail.length > 0 ? { detail: copyDetail } : {}) },
    { label: 'unmodeled', value: facts.unmodeled, ...(unmodeledDetail.length > 0 ? { detail: unmodeledDetail } : {}) },
    // Hub files: the diff touches code that many behaviors share (D-50).
    ...(shared.length > 0
      ? [{
        label: 'shared files', value: shared.length,
        title: shared.map(item => `${item.path} · in ${item.count} behavior files`).join('\n'),
      }]
      : []),
  ]
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 18px', marginTop: 10 }}>
      {items.map(item => (
        <div key={item.label} title={item.title}>
          <div style={{
            ...mono, fontSize: fs(8.6), letterSpacing: '.12em', textTransform: 'uppercase',
            color: 'var(--ari-muted)',
          }}>{item.label}</div>
          <div style={{ ...mono, fontSize: fs(9.2), fontWeight: 650, color: 'var(--ari-title)', lineHeight: 1.4 }}>{item.value}</div>
          {item.detail !== undefined && (
            <div style={{ ...mono, fontSize: fs(8.4), color: 'var(--ari-muted)', lineHeight: 1.4 }}>{item.detail}</div>
          )}
        </div>
      ))}
    </div>
  )
}

/** The current task sits in Changes; the full report and its review live in Tasks. */
function CurrentTask({ report, changes, onOpenTask }: {
  report?: Report | null | undefined
  changes?: Impact | null | undefined
  onOpenTask?: (() => void) | undefined
}) {
  if (report === null || report === undefined) return null
  const qa = manualQaState(report)
  const review = changes?.review ?? null
  const reviewForReport = review !== null && review.report === report.id ? review : null
  const residuals = report.summary?.residuals?.length ?? 0
  const qaText = qa.state === 'pending'
    ? `QA ${qa.steps.length} pending`
    : qa.state === 'done' ? 'QA done'
      : qa.state === 'not-needed' ? 'QA not needed' : ''
  const meta = [
    `${report.base ?? 'base'} → ${report.head ?? 'worktree'}`,
    qaText,
    reviewForReport !== null ? `${reviewForReport.required_answered}/${reviewForReport.required_total} review` : '',
    residuals > 0 ? `${residuals} residual${residuals === 1 ? '' : 's'}` : '',
  ].filter(part => part.length > 0)
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', marginTop: 9, paddingTop: 6, minWidth: 0 }}>
      <div style={{ display: 'flex', gap: '4px 8px', alignItems: 'baseline', flexWrap: 'wrap' }}>
        <span style={{ ...mono, fontSize: fs(8.8), letterSpacing: '.12em', color: 'var(--ari-muted)' }}>CURRENT TASK</span>
        <StatusPill status={report.status} small />
        <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{report.id}</span>
        {report.kind.length > 0 && (
          <span style={{ ...mono, fontSize: fs(9), color: KIND_COLOR[report.kind] ?? 'var(--ari-muted)' }}>{report.kind}</span>
        )}
        {onOpenTask !== undefined && (
          <button
            onClick={onOpenTask}
            title={`open ${report.id} in Tasks`}
            style={{
              marginLeft: 'auto', border: 'none', background: 'transparent', color: 'var(--ari-muted)',
              cursor: 'pointer', fontSize: fs(9), padding: 0, flex: 'none',
            }}
          >open in Tasks →</button>
        )}
      </div>
      <div title={report.title} style={{ fontSize: fs(11.4), fontWeight: 620, color: 'var(--ari-title)', lineHeight: 1.5, marginTop: 2, ...clamp(1) }}>
        {report.title}
      </div>
      <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', lineHeight: 1.5, marginTop: 1, ...clamp(2) }}>
        {meta.join(' · ')}
      </div>
    </div>
  )
}

function StateLead({ view, onRetry }: { view: ChangesView; onRetry?: (() => void) | undefined }) {
  const tone = view.status === 'failed' || view.status === 'incomplete' || view.status === 'no-model' || view.status === 'no-workspace'
    ? 'warn'
    : view.clean ? 'ok' : 'accent'
  const kicker = view.status === 'loading' ? 'READING THE DIFF'
    : view.status === 'failed' ? 'IMPACT FAILED'
      : view.status === 'incomplete' ? 'IMPACT INCOMPLETE'
        : view.status === 'no-model' ? 'NO MODEL'
          : view.status === 'no-workspace' ? 'NO WORKSPACE'
            : view.status === 'no-session' ? 'NO SESSION'
              : view.status === 'clean' ? 'WORKTREE' : 'WORKTREE'
  const title = view.status === 'loading' ? 'The tree is not known to be clean yet.'
    : view.status === 'failed' ? 'Impact failed'
      : view.status === 'incomplete' ? 'Impact result is incomplete'
        : view.status === 'no-model' ? 'No Ariadne model in this workspace'
          : view.status === 'no-workspace' ? 'This session has no workspace'
            : view.status === 'no-session' ? 'No session'
              : view.clean ? (view.changed === 0 ? 'Working tree is clean' : 'Clean') : `${view.changed} files changed`
  const sub = view.status === 'failed'
    ? `${view.message} Nothing is known to be clean. The last successful diff may be out of date.`
    : view.status === 'incomplete'
      ? 'This is a partial result. The tree is not known to be clean.'
      : view.status === 'no-model'
        ? 'The pane reads system/ from the session workspace.'
        : view.status === 'no-workspace'
          ? 'Ariadne reads a repository; open a session inside one.'
          : view.status === 'loading' ? undefined : view.message
  return (
    <Lead tone={tone} kicker={kicker} title={title} sub={sub}>
      {view.status === 'failed' || view.status === 'incomplete'
        ? onRetry !== undefined ? <Retry onClick={onRetry} /> : null
        : null}
    </Lead>
  )
}

function BehaviorRow({ behavior, changes, prefix, onOpenBehavior }: {
  behavior: ImpactBehavior
  changes: Impact
  prefix?: string | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  const color = CONFIDENCE_COLOR[behavior.confidence as Confidence] ?? 'var(--ari-muted)'
  const files = behavior.touched.slice(0, 4)
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '9px 0 8px', minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
        <span style={{ width: 6, height: 6, borderRadius: 3, background: color, flex: 'none', marginTop: 6 }} />
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontSize: fs(11.6), fontWeight: 600, color: 'var(--ari-title)', lineHeight: 1.5, ...clamp(2) }}>
            {behavior.title}
          </div>
          <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', flexWrap: 'wrap', marginTop: 2 }}>
            <NodeLink id={behavior.id} onOpen={onOpenBehavior} />
          </div>
          {behavior.l0 && (
            <div style={{ fontSize: fs(11), color: 'var(--ari-dim)', lineHeight: 1.55, marginTop: 3, ...clamp(2) }}>
              {behavior.l0}
            </div>
          )}
          <div style={{ marginTop: 3 }}>
            {behavior.reasons.map((reason, index) => <ReasonRow key={`${reason.kind}-${index}`} reason={reason} prefix={prefix} />)}
          </div>
          {(behavior.reread ?? []).length > 0 && (
            <div
              title={(behavior.reread ?? []).map(item => `${item.kind} ${item.index ?? ''}: ${item.anchor}`).join('\n')}
              style={{ ...mono, fontSize: fs(9), color: 'var(--ari-medium)', marginTop: 3, ...clamp(2) }}
            >
              re-read {(behavior.reread ?? []).slice(0, 5).map(item => `${item.kind.replace('_', ' ')} ${item.index ?? ''}${item.via === 'symbol' ? ` (symbol ${item.symbol})` : ''}`.trim()).join(', ')}
              {(behavior.reread ?? []).length > 5 ? `, +${(behavior.reread ?? []).length - 5} more` : ''}
            </div>
          )}
          {files.length > 0 && (
            <div style={{ marginTop: 4 }}>
              {files.map(path => {
                const file = changes.files?.[path]
                return (
                  <div key={path} style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
                    <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {shortenPath(path, prefix)}
                    </span>
                    {file !== undefined && (
                      <span style={{ marginLeft: 'auto', ...mono, fontSize: fs(9.2), flex: 'none', color: 'var(--ari-muted)' }}>
                        {statusLabel(file.status)}{' '}
                        <span style={{ color: 'var(--ari-ok)' }}>+{file.added}</span>{' '}
                        <span style={{ color: 'var(--ari-high)' }}>-{file.deleted}</span>
                      </span>
                    )}
                  </div>
                )
              })}
              {behavior.touched.length > files.length && (
                <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>+{behavior.touched.length - files.length} more files</div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/**
 * A behavior that no changed anchor reached. It stays visible, but as one
 * scannable row: the exact changed lines for a scope hit, or the immediate
 * dependency edge and the chain's root for a downstream hit. Copy rows are
 * rendered separately, so they are not repeated inside every behavior.
 */
function CompactBehaviorRow({ behavior, prefix, onOpenBehavior }: {
  behavior: ImpactBehavior
  prefix?: string | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  const color = CONFIDENCE_COLOR[behavior.confidence as Confidence] ?? 'var(--ari-muted)'
  const scope = behavior.reasons.filter(reason => reason.kind === 'scope')
  const dependent = behavior.reasons.find(reason => reason.kind === 'dependent')
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '6px 0 5px', minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', minWidth: 0 }}>
        <span style={{ width: 5, height: 5, borderRadius: 3, background: color, flex: 'none', marginTop: 5 }} />
        <span title={behavior.l0} style={{ fontSize: fs(11.4), fontWeight: 600, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
          {behavior.title}
        </span>
        <span style={{ marginLeft: 'auto', flex: 'none' }}><NodeLink id={behavior.id} onOpen={onOpenBehavior} /></span>
      </div>
      {scope.length > 0 ? (
        <div style={{ marginLeft: 12 }}>
          {scope.slice(0, 2).map((reason, index) => <ReasonRow key={`${reason.path}-${index}`} reason={reason} prefix={prefix} />)}
          {scope.length > 2 && (
            <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>+{scope.length - 2} more files in scope</div>
          )}
        </div>
      ) : dependent !== undefined ? (
        <div style={{ marginLeft: 12 }}>
          <div title={(dependent.via ?? []).join(' → ')} style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', lineHeight: 1.5 }}>
            {dependent.text ?? describeReason(dependent)}
          </div>
        </div>
      ) : null}
    </div>
  )
}

// ------------------------------------------------------------------ by-file view
//
// D-50: the pane reads like the question "I edited these lines — what does
// that touch?" One row per changed file, ordered by anchored hits; the tier
// view stays one toggle away.

const fileName = (path: string) => path.split('/').pop() ?? path

/** `496-513, 700-702` compact spans; the third-and-more ranges collapse. */
function compactRangeText(ranges: [number, number][]): string {
  const shown = ranges.slice(0, 3).map(([start, end]) => start === end ? `${start}` : `${start}-${end}`).join(', ')
  return ranges.length > 3 ? `${shown} · +${ranges.length - 3} more` : shown
}

/** A chip per directly-hit domain; reached-only domains stay a line of text. */
function DomainLensRow({ lens, active, onPick }: {
  lens: ImpactDomainLens
  active: string | null
  onPick: (id: string | null) => void
}) {
  if (lens.direct.length + lens.reached.length <= 1) return null
  return (
    <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: '3px 6px', alignItems: 'baseline' }}>
      {lens.direct.map(domain => {
        const on = active === domain.id
        return (
          <button
            key={domain.id}
            onClick={() => onPick(on ? null : domain.id)}
            aria-pressed={on}
            title={on ? 'show every domain again' : `show only ${domain.title}`}
            style={{
              ...mono, fontSize: fs(9.2), cursor: 'pointer', borderRadius: 5, padding: '1px 7px', flex: 'none',
              border: `1px solid ${on ? 'var(--ari-medium)' : 'var(--ari-line)'}`,
              background: on ? 'color-mix(in srgb, var(--ari-medium) 14%, transparent)' : 'transparent',
              color: on ? 'var(--ari-title)' : 'var(--ari-muted)',
            }}
          >{domain.title} ({domain.count})</button>
        )
      })}
      {lens.reached.length > 0 && (
        <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>
          also reaches {lens.reached.map(domain => `${domain.title} (${domain.count})`).join(', ')}
        </span>
      )}
    </span>
  )
}

/** The persisted by-file/by-signal choice. */
function ChangesViewToggle({ mode, onPick }: {
  mode: 'file' | 'signal'
  onPick: (mode: 'file' | 'signal') => void
}) {
  const option = (id: 'file' | 'signal', label: string) => {
    const on = mode === id
    return (
      <button
        key={id}
        onClick={() => onPick(id)}
        aria-pressed={on}
        title={`list behaviors ${label}`}
        style={{
          ...mono, fontSize: fs(9.2), cursor: 'pointer', borderRadius: 5, padding: '1px 7px',
          border: `1px solid ${on ? 'var(--ari-medium)' : 'var(--ari-line)'}`,
          background: on ? 'color-mix(in srgb, var(--ari-medium) 14%, transparent)' : 'transparent',
          color: on ? 'var(--ari-title)' : 'var(--ari-muted)',
        }}
      >{label}</button>
    )
  }
  return (
    <span style={{ display: 'inline-flex', gap: 4, alignItems: 'baseline' }}>
      {option('file', 'by file')}
      {option('signal', 'by signal')}
    </span>
  )
}

/** One changed file: anchored rows, compact scope rows, downstream collapsed. */
function FileGroupRow({ group, changes, prefix, onOpenBehavior, open, onToggle }: {
  group: ImpactFileGroup
  changes: Impact
  prefix?: string | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
  open: boolean
  onToggle: () => void
}) {
  const [showDownstream, setShowDownstream] = useState(false)
  const short = shortenPath(group.path, prefix)
  const label = [
    fileName(short),
    compactRangeText(group.ranges),
    `${group.anchored.length} anchored`,
    `${group.scope.length} in scope`,
    group.shared > 1 ? `shared by ${group.shared} behaviors` : '',
  ].filter(part => part.length > 0).join(' · ')
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)' }}>
      <button
        onClick={onToggle}
        aria-expanded={open}
        title={short}
        style={{
          display: 'flex', gap: 8, alignItems: 'flex-start', width: '100%', textAlign: 'left',
          border: 'none', background: 'transparent', padding: '7px 0', cursor: 'pointer',
          color: 'inherit', font: 'inherit', minWidth: 0,
        }}
      >
        <span style={{ color: 'var(--ari-muted)', flex: 'none', marginTop: 1 }}><Icon name="file" size={11} /></span>
        <span style={{
          ...mono, fontSize: fs(9.4), color: 'var(--ari-body)', lineHeight: 1.6, flex: 1, minWidth: 0,
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{label}</span>
        <Caret open={open} />
      </button>
      {open && (
        <div style={{ paddingBottom: 6 }}>
          {group.anchored.map(behavior => (
            <BehaviorRow
              key={behavior.id}
              behavior={behavior}
              changes={changes}
              prefix={prefix}
              onOpenBehavior={onOpenBehavior}
            />
          ))}
          {group.scope.map(behavior => (
            <CompactBehaviorRow
              key={behavior.id}
              behavior={behavior}
              prefix={prefix}
              onOpenBehavior={onOpenBehavior}
            />
          ))}
          {group.downstream.length > 0 && (
            <div style={{ marginTop: 4 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
                <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>
                  downstream · {group.downstream.length}
                </span>
                <button
                  onClick={() => setShowDownstream(value => !value)}
                  aria-expanded={showDownstream}
                  aria-label={showDownstream ? 'hide downstream items' : 'show downstream items'}
                  style={{
                    border: 'none', background: 'transparent', color: 'var(--ari-muted)',
                    cursor: 'pointer', fontSize: fs(9), padding: 0,
                    textDecoration: 'underline', textUnderlineOffset: 2,
                  }}
                >{showDownstream ? 'hide' : 'show'}</button>
              </div>
              {showDownstream ? group.downstream.map(behavior => (
                <CompactBehaviorRow
                  key={behavior.id}
                  behavior={behavior}
                  prefix={prefix}
                  onOpenBehavior={onOpenBehavior}
                />
              )) : (
                <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', paddingTop: 2 }}>
                  {group.downstream.slice(0, 4).map(behavior => behavior.id).join(' · ')}
                  {group.downstream.length > 4 ? ` · +${group.downstream.length - 4} more` : ''}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/** The by-file list: file groups, then behaviors no changed file can claim. */
function FileView({ view, changes, prefix, onOpenBehavior, expandAll }: {
  view: ImpactFileView
  changes: Impact
  prefix?: string | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
  /** Test seam: render every row expanded, like `expandDownstream` does for bands. */
  expandAll?: boolean | undefined
}) {
  const [open, setOpen] = useState<Set<string>>(new Set())
  const toggle = (path: string) => setOpen(current => {
    const next = new Set(current)
    if (next.has(path)) next.delete(path)
    else next.add(path)
    return next
  })
  return (
    <div style={{ marginTop: 8 }}>
      {view.groups.map(group => (
        <FileGroupRow
          key={group.path}
          group={group}
          changes={changes}
          prefix={prefix}
          onOpenBehavior={onOpenBehavior}
          open={expandAll === true || open.has(group.path)}
          onToggle={() => toggle(group.path)}
        />
      ))}
      {view.unfiled.length > 0 && (
        <div style={{ borderTop: '1px solid var(--ari-line)', paddingTop: 7, marginTop: 2 }}>
          <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>
            copy-linked behaviors · {view.unfiled.length} — no changed file claims them
          </div>
          {view.unfiled.map(behavior => (
            <BehaviorRow
              key={behavior.id}
              behavior={behavior}
              changes={changes}
              prefix={prefix}
              onOpenBehavior={onOpenBehavior}
            />
          ))}
        </div>
      )}
    </div>
  )
}

function SurfaceRow({ surface, prefix, showReview, reviewDisabledReason, onDisposition, compact = false, compactKeys = false, checkText }: {
  surface: ImpactSurface | ImpactMissingSurface
  prefix?: string | undefined
  showReview: boolean
  reviewDisabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
  compact?: boolean | undefined
  compactKeys?: boolean | undefined
  checkText?: string | undefined
}) {
  const title = 'title' in surface ? surface.title : undefined
  const keys = surface.keys ?? []
  const changedKeys = [...new Set((surface.reasons ?? []).flatMap(reason => reason.keys ?? []))]
  const summarizeKeys = compact || compactKeys
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '7px 0', minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'baseline' }}>
        <span style={{ color: 'var(--ari-medium)', flex: 'none' }}><Icon name="surface" size={10} /></span>
        <span style={{ fontSize: fs(11.4), fontWeight: 620, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
          {title ?? surface.file ?? surface.id}
        </span>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center', flex: 'none' }}>
          <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{surface.id}</span>
          {checkText !== undefined && <CopyButton label="Copy check" text={checkText} />}
        </span>
      </div>
      {'file' in surface && surface.file !== undefined && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginLeft: 17, marginTop: 1, ...clamp(1) }}>
          {shortenPath(surface.file, prefix)}
        </div>
      )}
      {keys.length > 0 && (
        <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-dim)', marginLeft: 17, marginTop: 2, ...clamp(2) }}>
          {summarizeKeys && changedKeys.length === 0
            ? `${keys.length} key${keys.length === 1 ? '' : 's'}`
            : `${changedKeys.length > 0 ? 'changed keys' : 'keys'}: ${(changedKeys.length > 0 ? changedKeys : keys).join(', ')}`}
        </div>
      )}
      {!compact && (surface.reasons ?? []).map((reason, index) => (
        <div key={index} style={{ marginLeft: 17 }}><ReasonRow reason={reason} prefix={prefix} /></div>
      ))}
      {(surface.behaviors ?? []).length > 0 && (
        <div style={{ marginLeft: 17, marginTop: 1 }}>
          <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>describes: </span>
          {(surface.behaviors ?? []).map((id, index) => (
            <span key={id}>
              {index > 0 && <span style={{ color: 'var(--ari-muted)', fontSize: fs(9) }}> · </span>}
              <NodeLink id={id} />
            </span>
          ))}
        </div>
      )}
      <div style={{ marginLeft: 17 }}>
        <ReviewControl item={surface} disabledReason={reviewDisabledReason} onDisposition={onDisposition} hidden={!showReview} />
      </div>
    </div>
  )
}

function GapRow({ gap, changes, prefix, showReview, reviewDisabledReason, onDisposition }: {
  gap: ImpactGap
  changes?: Impact | null | undefined
  prefix?: string | undefined
  showReview: boolean
  reviewDisabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
}) {
  const file = changes?.files?.[gap.path]
  const ranges = gap.reasons?.find(reason => reason.kind === 'unmodeled')?.changed
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '5px 0' }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', minWidth: 0 }}>
        <Icon name="file" size={10} color="var(--ari-muted)" />
        <span title={gap.path} style={{ ...mono, fontSize: fs(9.4), color: 'var(--ari-dim)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {shortenPath(gap.path, prefix)}
        </span>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 8, alignItems: 'baseline', flex: 'none', ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>
          {gap.status !== undefined && gap.status !== '' && <span>{statusLabel(gap.status)}</span>}
          {file !== undefined && (
            <span>
              <span style={{ color: 'var(--ari-ok)' }}>+{file.added}</span>{' '}
              <span style={{ color: 'var(--ari-high)' }}>-{file.deleted}</span>
            </span>
          )}
        </span>
      </div>
      {ranges !== undefined && ranges.length > 0 && (
        <div title={`changed at ${formatRanges(ranges)}`} style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginLeft: 17, marginTop: 1, ...clamp(1) }}>
          changed at {formatRanges(ranges, 3)}
        </div>
      )}
      <ReviewControl item={gap} disabledReason={reviewDisabledReason} onDisposition={onDisposition} hidden={!showReview} />
    </div>
  )
}

function splitVerification(line: string): { command: string; result?: string } {
  const match = /^(.+?)(?:\s+[—–-]\s+|\s+→\s+)(.+)$/.exec(line)
  return match === null ? { command: line } : { command: match[1] ?? line, result: match[2] }
}

const OPTIONAL_KIND_LABEL: Record<string, string> = {
  behavior: 'downstream',
  surface: 'copy',
  gap: 'code gaps',
}

/**
 * "3 optional unanswered (downstream 2, code gaps 1)": the optional side of the
 * reconciliation band. Optional items still owe an answer when read, but they
 * never block a task — so they are counted by kind, not lumped into "gaps".
 */
function optionalUnansweredText(review: ReviewSummary): string {
  const count = Math.max(0, review.optional_total - review.optional_answered)
  if (count === 0) return '0 optional unanswered'
  const byKind = new Map<string, number>()
  for (const item of review.items ?? []) {
    if (item.required !== false) continue
    const current = item.disposition !== null && item.disposition !== undefined && item.disposition_stale !== true
    if (current) continue
    byKind.set(item.kind, (byKind.get(item.kind) ?? 0) + 1)
  }
  const order = ['behavior', 'surface', 'gap']
  const kinds = [...byKind.keys()].sort(
    (a, b) => (order.indexOf(a) === -1 ? order.length : order.indexOf(a))
      - (order.indexOf(b) === -1 ? order.length : order.indexOf(b))
      || a.localeCompare(b),
  )
  const detail = kinds
    .map(kind => `${OPTIONAL_KIND_LABEL[kind] ?? kind} ${byKind.get(kind)}`)
    .join(', ')
  return `${count} optional unanswered${detail.length > 0 ? ` (${detail})` : ''}`
}

/** The selected report as one ladder: action, sections, then reference. */
function ReportBody({ report, changes, nodes, prefix, selection, wide, onOpenBehavior }: {
  report: Report
  changes?: Impact | null | undefined
  nodes?: NodeLite[] | undefined
  prefix?: string | undefined
  selection?: ReportSelection | null | undefined
  wide: boolean
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  const titleOf = (id: string) => nodes?.find(node => node.id === id)?.title ?? id
  const summary = report.summary ?? {}
  const groups = summary.what_changed ?? []
  const verification = summary.verification ?? []
  const residuals = summary.residuals ?? []
  const touched = report.behaviors?.touched ?? []
  const relevant = report.behaviors?.relevant ?? []
  const dispositions = report.review?.dispositions ?? []
  const near = changes?.findings_near?.filter(activeFinding) ?? []
  const qa = manualQaState(report)
  const lead: ReportLead = reportLead(report, changes?.review ?? null)
  const [openResidual, setOpenResidual] = useState<string | null>(null)
  const review = changes?.review ?? null

  const copy = lead.actionable
    ? [`${report.id}: ${report.title}`, lead.title, touched.join(', ')].filter(Boolean).join('\n')
    : undefined

  return (
    <div style={{ minWidth: 0, paddingBottom: 6 }}>
      {wide && (
        <div style={{ marginTop: 2 }}>
          <div style={{ display: 'flex', gap: 7, alignItems: 'center', minWidth: 0 }}>
            <span style={{
              ...mono, fontSize: fs(9), letterSpacing: '.06em', textTransform: 'uppercase',
              color: KIND_COLOR[report.kind] ?? 'var(--ari-muted)', flex: 'none',
            }}>{report.kind}</span>
            <span style={{ fontSize: fs(13.5), fontWeight: 650, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>{report.title}</span>
            <span style={{ marginLeft: 'auto' }}><StatusPill status={report.status} /></span>
          </div>
          <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 2 }}>
            {report.id}
            {report.survey?.coverage !== undefined && report.survey.coverage.length > 0 && (
              <span style={{ marginLeft: 8, border: '1px solid var(--ari-line)', borderRadius: 5, padding: '0 5px' }}>
                coverage: {report.survey.coverage}
              </span>
            )}
          </div>
        </div>
      )}

      <Lead
        tone={lead.tone}
        kicker={lead.kicker}
        title={lead.title}
        sub={lead.sub}
        metrics={lead.metrics}
        copyText={copy}
      />

      <Band
        icon="flow"
        label="manual qa"
        count={`${qa.steps.length > 0 ? qa.steps.length : ''} ${qa.state}`.trim()}
        tone={qa.state === 'pending' ? 'warn' : qa.state === 'done' || qa.state === 'not-needed' ? 'ok' : undefined}
      >
        {qa.notes !== undefined && qa.notes.length > 0 && (
          <div style={{ fontSize: fs(10.4), color: 'var(--ari-body)', lineHeight: 1.55, padding: '5px 0 2px' }}>{qa.notes}</div>
        )}
        {qa.steps.length > 0 ? qa.steps.map((step, index) => {
          const at = step.indexOf(':')
          const head = at >= 0 ? step.slice(0, at).trim() : step
          const detail = at >= 0 ? step.slice(at + 1).trim() : undefined
          return (
            <TextRow
              key={index}
              index={String(index + 1).padStart(2, '0')}
              title={head}
              {...(detail !== undefined && detail.length > 0 ? { detail } : {})}
            />
          )
        }) : (
          <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '6px 0 2px' }}>
            no QA steps were recorded
          </div>
        )}
      </Band>

      {residuals.length > 0 && (
        <Band icon="finding" label="residuals" count={residuals.length} tone="warn">
          {residuals.map((residual, index) => (
            <TextRow
              key={index}
              dot="warn"
              title={residual}
              open={openResidual === residual}
              onToggle={() => setOpenResidual(openResidual === residual ? null : residual)}
            />
          ))}
        </Band>
      )}

      {verification.length > 0 && (
        <Band icon="guard" label="verified" count={verification.length} tone="ok">
          {verification.map((line, index) => {
            const parsed = splitVerification(line)
            return <FactRow key={index} mark="✓" label={parsed.command} {...(parsed.result === undefined ? {} : { value: parsed.result })} />
          })}
        </Band>
      )}

      {review !== null && (
        <Band icon="ledger" label="reconciliation" count={`${review.required_answered}/${review.required_total}`}>
          <Meter total={review.required_total} filled={review.required_answered} label={`${review.required_total} total`} />
          <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 3 }}>
            answered {review.required_answered} · outstanding {Math.max(0, review.required_total - review.required_answered)}
            {' · '}{optionalUnansweredText(review)}
          </div>
        </Band>
      )}

      <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', borderTop: '1px solid var(--ari-line)', marginTop: 20, paddingTop: 5 }}>
        base {report.base ?? 'base'} → {report.head ?? 'worktree'}
        {changes !== null && changes !== undefined ? ` · ${changes.changed} files · ${(changes.behaviors ?? []).length} behaviors` : ''}
      </div>

      {groups.map(group => (
        <Band key={group.title} icon="change" label={group.title} count={(group.items ?? []).length}>
          {(group.items ?? []).map((item, index) => (
            <TextRow key={index} title={item} />
          ))}
        </Band>
      ))}

      {report.before !== undefined && report.before.length > 0 && (
        <Band icon="change" label={beforeLabel(report.kind)}>
          <p style={{ fontSize: fs(11.6), lineHeight: 1.65, color: 'var(--ari-body)', margin: '6px 0 0' }}>
            {report.before}
          </p>
        </Band>
      )}

      {(touched.length > 0 || relevant.length > 0) && (
        <Band icon="flow" label="behaviors" count={touched.length + relevant.length}>
          {touched.map(id => (
            <TextRow key={`t-${id}`} icon="flow" title={titleOf(id)} meta={<NodeLink id={id} onOpen={onOpenBehavior} />} />
          ))}
          {relevant.map(id => (
            <TextRow key={`r-${id}`} icon="edge" title={titleOf(id)} meta={<NodeLink id={id} onOpen={onOpenBehavior} />} />
          ))}
        </Band>
      )}

      {near.length > 0 && (
        <Band icon="finding" label="findings near these lines" count={near.length}>
          {near.map(finding => <FindingRow key={finding.id} finding={finding} />)}
        </Band>
      )}

      {dispositions.length > 0 || (report.findings ?? []).length > 0 || selection !== null && selection !== undefined ? (
        <details style={{ marginTop: 16 }}>
          <summary style={{ cursor: 'pointer', ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)' }}>
            context
            {dispositions.length > 0 ? ` · ${dispositions.length} review answer${dispositions.length === 1 ? '' : 's'}` : ''}
          </summary>
          <div style={{ marginTop: 5 }}>
            {dispositions.length > 0 && (
              <Band icon="decision" label="review dispositions" count={dispositions.length} tone="ok">
                {dispositions.map(disposition => (
                  <div key={disposition.item} style={{ display: 'flex', gap: 7, alignItems: 'flex-start', padding: '3px 0', borderTop: '1px solid var(--ari-line)' }}>
                    <span style={{
                      flex: 'none', ...mono, fontSize: fs(9), color: DISPOSITION_COLOR[disposition.status] ?? 'var(--ari-body)',
                      border: `1px solid ${DISPOSITION_COLOR[disposition.status] ?? 'var(--ari-line)'}`, borderRadius: 4, padding: '0 4px',
                    }}>{reviewStatusLabel(disposition.status)}</span>
                    <span style={{ minWidth: 0 }}>
                      <span style={{ display: 'block', ...mono, fontSize: fs(9.2), color: 'var(--ari-dim)' }}>{disposition.item}</span>
                      {disposition.note !== undefined && (
                        <span style={{ display: 'block', fontSize: fs(10.2), color: 'var(--ari-body)', lineHeight: 1.45 }}>{disposition.note}</span>
                      )}
                    </span>
                  </div>
                ))}
              </Band>
            )}
            {(report.findings ?? []).length > 0 && (
              <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 7 }}>
                findings · {(report.findings ?? []).join(', ')}
              </div>
            )}
            {selection !== null && selection !== undefined && (
              <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 7 }}>
                {selection.reason !== undefined ? `selection: ${selection.reason}` : 'selection: explicit'}
                {selection.ambiguous === true ? ` · also on this base: ${(selection.alternatives ?? []).join(', ')}` : ''}
                {(selection.unresolved ?? []).length > 0 ? ` · unresolved base: ${(selection.unresolved ?? []).join(', ')}` : ''}
              </div>
            )}
          </div>
        </details>
      ) : null}
    </div>
  )
}

/** Task detail: the report ladder plus the review items it owes an answer to. */
export function ImpactReviewBands({ changes, view, review, nodes, prefix, reviewDisabledReason, onDisposition, onOpenBehavior, expandDownstream }: {
  changes: Impact
  view: ChangesView
  review: ReviewSummary | null
  nodes?: NodeLite[] | undefined
  prefix?: string | undefined
  reviewDisabledReason?: string | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
  /** Test seam: start the optional bands open instead of collapsed. */
  expandDownstream?: boolean | undefined
}) {
  const hits = changes.behaviors ?? []
  const surveyAreas = changes.survey?.areas ?? []
  const surveyCoverage = changes.survey?.coverage
  const counts = confidenceCounts(changes)
  const surfaces = (changes.surfaces ?? []).filter(surface => surface.confidence !== 'indirect' || (surface.reasons ?? []).length > 0)
  const missingSurfaces = changes.missing_surfaces ?? []
  const gaps = coverageGaps(changes)
  const titleOf = (id: string) => nodes?.find(node => node.id === id)?.title ?? id
  const noteStyle = { ...mono, fontSize: fs(9), color: 'var(--ari-muted)', lineHeight: 1.55 }
  const toggleStyle = {
    ...mono, fontSize: fs(9), color: 'var(--ari-accent)', background: 'none',
    border: 'none', padding: 0, cursor: 'pointer',
  } as const
  const [showDownstream, setShowDownstream] = useState(expandDownstream === true)
  const [showDownstreamCopy, setShowDownstreamCopy] = useState(expandDownstream === true)

  // Optional items keep their ReviewControl: they still deserve an answer when
  // the owner actually reads them, but they never block `reconciled` (D-48).
  const requiredHits = hits.filter(behavior => behavior.required !== false)
  // A file-scope hit has no anchored evidence of its own, so the broad items
  // group under the file that returned them and take one shared answer (D-48's
  // group write). A direct behavior keeps its one-by-one control.
  const anchoredHits = requiredHits.filter(behavior => behavior.confidence !== 'broad')
  const scopeGroups = new Map<string, ImpactBehavior[]>()
  for (const behavior of requiredHits.filter(behavior => behavior.confidence === 'broad')) {
    const file = (behavior.reasons ?? []).find(reason => reason.kind === 'scope')?.path ?? ''
    scopeGroups.set(file, [...(scopeGroups.get(file) ?? []), behavior])
  }
  const scopedBroad = [...scopeGroups.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  const downstreamGroups = new Map<string, ImpactBehavior[]>()
  for (const behavior of hits.filter(behavior => behavior.required === false)) {
    const origin = behaviorOrigin(behavior)?.id ?? ''
    downstreamGroups.set(origin, [...(downstreamGroups.get(origin) ?? []), behavior])
  }
  const downstream = [...downstreamGroups.entries()].sort((a, b) => a[0].localeCompare(b[0]))

  const requiredSurfaces = surfaces.filter(surface => surface.required !== false)
  const downstreamCopyGroups = new Map<string, ImpactSurface[]>()
  for (const surface of surfaces.filter(surface => surface.required === false)) {
    const reason = (surface.reasons ?? []).find(item => item.kind === 'dependent-surface')
    const origin = reason?.via?.[0] ?? reason?.behavior ?? ''
    downstreamCopyGroups.set(origin, [...(downstreamCopyGroups.get(origin) ?? []), surface])
  }
  const downstreamCopy = [...downstreamCopyGroups.entries()].sort((a, b) => a[0].localeCompare(b[0]))

  return (
    <div style={{ marginTop: 4 }}>
      {view.status !== 'changed' && view.status !== 'clean' && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-medium)', marginTop: 8 }}>
          {view.status === 'loading' ? 'reading the locked range…' : view.message}
        </div>
      )}

      {surveyAreas.length > 0 && (
        <Band icon="ledger" label="survey areas to review" count={surveyAreas.length}>
          {surveyCoverage !== undefined && surveyCoverage.length > 0 && (
            <div style={{ ...mono, fontSize: fs(8.8), color: 'var(--ari-muted)', padding: '2px 0 4px' }}>
              coverage: {surveyCoverage}
            </div>
          )}
          {surveyAreas.map(area => (
            <div key={area.id} style={{ borderTop: '1px solid var(--ari-line)', padding: '6px 0' }}>
              <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', minWidth: 0 }}>
                <span style={{ fontSize: fs(11.4), fontWeight: 620, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
                  {area.title ?? area.id}
                </span>
                {area.status !== undefined && area.status.length > 0 && (
                  <span style={{
                    ...mono, fontSize: fs(8.6), flex: 'none',
                    color: area.status === 'covered' ? 'var(--ari-ok)'
                      : area.status === 'residual' ? 'var(--ari-medium)' : 'var(--ari-muted)',
                  }}>agent: {area.status}</span>
                )}
              </div>
              {area.note !== undefined && area.note.length > 0 && (
                <div style={{ fontSize: fs(10.4), color: 'var(--ari-body)', lineHeight: 1.5, paddingTop: 2 }}>
                  {area.note}
                </div>
              )}
              <ReviewControl item={area} disabledReason={reviewDisabledReason} onDisposition={onDisposition} />
            </div>
          ))}
        </Band>
      )}

      {requiredHits.length > 0 && (
        <Band icon="behavior" label="behaviors to review" count={requiredHits.length}>
          {anchoredHits.map(behavior => (
            <ReviewBehaviorRow
              key={behavior.id}
              behavior={behavior}
              reviewDisabledReason={reviewDisabledReason}
              onDisposition={onDisposition}
              onOpenBehavior={onOpenBehavior}
            />
          ))}
          {scopedBroad.map(([file, group]) => (
            <div key={file === '' ? '(scope)' : file}>
              <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', padding: '5px 0 1px', display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <span>in scope of {file === '' ? 'the changed files' : fileName(file)} · {group.length}</span>
                <GroupReviewControl
                  items={group.map(behavior => behavior.review_key ?? `behavior:${behavior.id}`)}
                  label={`in scope of ${file === '' ? 'the changed files' : fileName(file)}`}
                  disabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                />
              </div>
              {group.map(behavior => (
                <ReviewBehaviorRow
                  key={behavior.id}
                  behavior={behavior}
                  reviewDisabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                  onOpenBehavior={onOpenBehavior}
                />
              ))}
            </div>
          ))}
        </Band>
      )}

      {downstream.length > 0 && (
        <Band
          icon="edge"
          label="downstream, optional"
          count={downstream.reduce((total, [, group]) => total + group.length, 0)}
          action={<button
            onClick={() => setShowDownstream(value => !value)}
            aria-expanded={showDownstream}
            aria-label={showDownstream ? 'hide downstream review items' : 'show downstream review items'}
            style={toggleStyle}
          >{showDownstream ? 'hide' : 'show'}</button>}
        >
          <div style={{ ...noteStyle, padding: '4px 0 2px' }}>
            Returned only through a depends_on chain; answering them is optional.
          </div>
          {showDownstream ? downstream.map(([origin, group]) => (
            <div key={origin === '' ? '(root)' : origin}>
              <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', padding: '5px 0 1px', display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <span>downstream of {origin === '' ? 'the changed set' : titleOf(origin)} · {group.length}</span>
                <GroupReviewControl
                  items={group.map(behavior => behavior.review_key ?? `behavior:${behavior.id}`)}
                  label={`downstream of ${origin === '' ? 'the changed set' : titleOf(origin)}`}
                  disabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                />
              </div>
              {group.map(behavior => (
                <ReviewBehaviorRow
                  key={behavior.id}
                  behavior={behavior}
                  reviewDisabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                  onOpenBehavior={onOpenBehavior}
                />
              ))}
            </div>
          )) : (
            <div style={{ ...noteStyle, paddingTop: 3 }}>
              {downstream.flatMap(([, group]) => group).slice(0, 4).map(behavior => behavior.id).join(' · ')}
              {downstream.reduce((total, [, group]) => total + group.length, 0) > 4
                ? ` · +${downstream.reduce((total, [, group]) => total + group.length, 0) - 4} more`
                : ''}
            </div>
          )}
        </Band>
      )}

      {requiredSurfaces.length > 0 && (
        <Band icon="surface" label="user-facing text" count={requiredSurfaces.length}>
          {requiredSurfaces.map(surface => (
            <SurfaceRow
              key={surface.id}
              surface={surface}
              prefix={prefix}
              showReview
              reviewDisabledReason={reviewDisabledReason}
              onDisposition={onDisposition}
            />
          ))}
        </Band>
      )}

      {downstreamCopy.length > 0 && (
        <Band
          icon="surface"
          label="copy linked downstream, optional"
          count={downstreamCopy.reduce((total, [, group]) => total + group.length, 0)}
          action={<button
            onClick={() => setShowDownstreamCopy(value => !value)}
            aria-expanded={showDownstreamCopy}
            aria-label={showDownstreamCopy ? 'hide downstream copy' : 'show downstream copy'}
            style={toggleStyle}
          >{showDownstreamCopy ? 'hide' : 'show'}</button>}
        >
          <div style={{ ...noteStyle, padding: '4px 0 2px' }}>
            Linked through a downstream behavior, or returned on a file change that touched no key.
          </div>
          {showDownstreamCopy ? downstreamCopy.map(([origin, group]) => (
            <div key={origin === '' ? '(file)' : origin}>
              <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', padding: '5px 0 1px', display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <span>{origin === '' ? 'the file changed without touching a key' : `downstream of ${titleOf(origin)}`} · {group.length}</span>
                <GroupReviewControl
                  items={group.map(surface => surface.review_key ?? `surface:${surface.id}`)}
                  label={origin === '' ? 'copy for the changed file' : `copy downstream of ${titleOf(origin)}`}
                  disabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                />
              </div>
              {group.map(surface => (
                <SurfaceRow
                  key={surface.id}
                  surface={surface}
                  prefix={prefix}
                  showReview
                  reviewDisabledReason={reviewDisabledReason}
                  onDisposition={onDisposition}
                />
              ))}
            </div>
          )) : (
            <div style={{ ...noteStyle, paddingTop: 3 }}>
              {downstreamCopy.flatMap(([, group]) => group).slice(0, 4).map(surface => surface.id).join(' · ')}
              {downstreamCopy.reduce((total, [, group]) => total + group.length, 0) > 4
                ? ` · +${downstreamCopy.reduce((total, [, group]) => total + group.length, 0) - 4} more`
                : ''}
            </div>
          )}
        </Band>
      )}

      {missingSurfaces.length > 0 && (
        <Band icon="surface" label="text with no modeled surface" count={missingSurfaces.length} tone="warn">
          {missingSurfaces.map(surface => (
            <SurfaceRow
              key={surface.id}
              surface={surface}
              prefix={prefix}
              showReview
              reviewDisabledReason={reviewDisabledReason}
              onDisposition={onDisposition}
            />
          ))}
        </Band>
      )}

      {gaps.length > 0 && (
        <Band icon="file" label="model coverage gaps" count={gaps.length}>
          {gaps.slice(0, 12).map(gap => (
            <GapRow
              key={gap.path}
              gap={gap}
              prefix={prefix}
              showReview
              reviewDisabledReason={reviewDisabledReason}
              onDisposition={onDisposition}
            />
          ))}
          {gaps.length > 12 && (
            <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', paddingTop: 4 }}>+{gaps.length - 12} more</div>
          )}
        </Band>
      )}

      {review !== null && reviewDisabledReason !== undefined && (
        <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 8 }}>{reviewDisabledReason}</div>
      )}

      {hits.length > 0 && counts.direct + counts.surface + counts.broad + counts.indirect > 0 && (
        <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 8 }}>
          {CONFIDENCE_ORDER.filter(tier => counts[tier] > 0).map(tier => `${counts[tier]} ${CONFIDENCE_LABEL[tier]}`).join(' · ')}
        </div>
      )}
    </div>
  )
}

function ReportBar({ report, count }: { report: Report | null | undefined; count: number }) {
  if (report === null || report === undefined) {
    return <span style={{ ...mono, fontSize: fs(10.4), color: 'var(--ari-muted)' }}>no report selected</span>
  }
  return (
    <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
      <StatusPill status={report.status} small />
      <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', flex: 'none' }}>{report.id}</span>
      <span style={{ fontSize: fs(12), fontWeight: 600, color: 'var(--ari-title)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
        {report.title}
      </span>
      <span style={{ marginLeft: 'auto', ...mono, fontSize: fs(8.8), color: 'var(--ari-muted)', border: '1px solid var(--ari-line)', borderRadius: 5, padding: '0 5px', flex: 'none' }}>
        tasks {count}
      </span>
    </span>
  )
}

function ReportRail({ reports, selected, currentReportId, filter, onFilter, onSelect }: {
  reports: Report[]
  selected: string | null
  currentReportId?: string | null | undefined
  filter: string
  onFilter: (value: string) => void
  onSelect: (id: string) => void
}) {
  const query = filter.trim().toLowerCase()
  const matches = reportOrder(reports).filter(report => query.length === 0 || [
    report.id, report.title, report.status, report.base ?? '', report.head ?? '',
  ].join(' ').toLowerCase().includes(query))
  const group = (status: string) => matches.filter(report => report.status === status)
  const groups = [
    { key: 'waiting', label: 'waiting on you', items: group('in-progress') },
    { key: 'debt', label: 'model coverage debt', items: group('partial') },
    { key: 'history', label: 'history', items: matches.filter(report => report.status === 'done' || report.status === 'abandoned') },
    {
      key: 'other',
      label: 'other',
      items: matches.filter(report => !['in-progress', 'partial', 'done', 'abandoned'].includes(report.status)),
    },
  ]

  return (
    <div style={{ paddingTop: 4 }}>
      <input
        value={filter}
        onChange={event => onFilter(event.target.value)}
        onKeyDown={event => { if (event.key === 'Escape') onFilter('') }}
        placeholder="filter tasks"
        aria-label="Filter task reports"
        style={{
          width: '100%', boxSizing: 'border-box', padding: '4px 7px',
          background: 'transparent', border: '1px solid var(--ari-line)', borderRadius: 6,
          color: 'var(--ari-title)', fontSize: fs(10.4), outline: 'none', marginBottom: 6,
        }}
      />
      {matches.length === 0 && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '6px 0' }}>
          no report matches “{filter}”
        </div>
      )}
      {groups.filter(item => item.items.length > 0).map(item => (
        <div key={item.key} style={{ marginTop: item.key === 'waiting' ? 2 : 8 }}>
          <div style={{
            ...mono, fontSize: fs(8.8), fontWeight: 600, letterSpacing: '.12em', textTransform: 'uppercase',
            color: 'var(--ari-muted)', paddingBottom: 3, borderBottom: '1px solid var(--ari-line)',
          }}>{item.label} · {item.items.length}</div>
          {item.items.map(report => {
            const active = report.id === selected
            const residuals = report.summary?.residuals?.length ?? 0
            return (
              <button
                key={report.id}
                onClick={() => onSelect(report.id)}
                aria-current={active}
                title={`select ${report.id} and lock its range`}
                style={{
                  display: 'block', width: '100%', textAlign: 'left', cursor: 'pointer',
                  border: 'none', borderLeft: `2px solid ${active ? 'var(--ari-medium)' : 'transparent'}`,
                  background: active ? 'var(--ari-panel)' : 'transparent',
                  padding: '5px 0 5px 7px', transition: 'background 140ms, border-color 140ms', minWidth: 0,
                }}
              >
                <span style={{ display: 'flex', gap: 6, alignItems: 'baseline', minWidth: 0 }}>
                  <StatusPill status={report.status} small />
                  <span style={{ fontSize: fs(11.3), fontWeight: 600, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
                    {report.title}
                  </span>
                  {report.id === currentReportId && (
                    <span style={{
                      ...mono, fontSize: fs(8.4), color: 'var(--ari-low)', border: '1px solid var(--ari-low)',
                      borderRadius: 4, padding: '0 4px', flex: 'none',
                    }}>current</span>
                  )}
                </span>
                <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 1, ...clamp(1) }}>
                  {report.id}{report.base !== undefined ? ` · base ${report.base}` : ''}
                  {residuals > 0 ? ` · ${residuals} residual${residuals === 1 ? '' : 's'}` : ''}
                </span>
              </button>
            )
          })}
        </div>
      ))}
    </div>
  )
}

type ImpactTabProps = {
  changes: Impact | null
  view: ChangesView
  health?: Health | null | undefined
  report?: Report | null | undefined
  selection?: ReportSelection | null | undefined
  nodes?: NodeLite[] | undefined
  domains?: Domain[] | undefined
  decisions?: Decision[] | undefined
  reports?: Report[] | undefined
  selectedReport?: string | null | undefined
  currentReportId?: string | null | undefined
  prefix?: string | undefined
  onReport?: ((id: string) => void) | undefined
  onRetry?: (() => void) | undefined
  onDisposition?: ((input: DispositionInput) => Promise<void>) | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
  onOpenTask?: (() => void) | undefined
  /** Test seam: render the by-file rows expanded. */
  expandFiles?: boolean | undefined
  /** Test seam: force the by-file/by-signal view without localStorage. */
  initialView?: 'file' | 'signal' | undefined
}

/**
 * Changes is the uncommitted worktree only: a brief, then behavior statements
 * grouped by the file the reader edited (the signal tier is one toggle away)
 * and review surfaces. No disposition is written here (D-31/D-34).
 */
export function ChangesTab({ changes, view, health, report, nodes, domains, decisions, prefix, onRetry, onOpenBehavior, onOpenTask, expandFiles, initialView }: Omit<ImpactTabProps, 'selection' | 'reports' | 'selectedReport' | 'onReport' | 'onDisposition' | 'currentReportId'>) {
  const [showDerived, setShowDerived] = useState(false)
  const [showLinkedCopy, setShowLinkedCopy] = useState(false)
  const [viewChoice, setViewChoice] = useState<string | null>(() => initialView ?? readPreference('ariadne.changes.view'))
  const [domainFilter, setDomainFilter] = useState<string | null>(null)

  useEffect(() => {
    // A re-polled diff may drop the filtered domain entirely; never trap the list.
    if (domainFilter === null) return
    if (!domainLens(changes, domains).direct.some(domain => domain.id === domainFilter)) setDomainFilter(null)
  }, [changes, domains, domainFilter])

  if (view.status !== 'changed') {
    return (
      <div style={{ paddingTop: 4 }}>
        <StateLead view={view} onRetry={onRetry} />
        {view.clean && (
          <>
            <CurrentTask report={report} changes={changes} onOpenTask={onOpenTask} />
            {reportTail(view, health)}
          </>
        )}
      </div>
    )
  }

  const hits = changes?.behaviors ?? []
  const surfaces = (changes?.surfaces ?? []).filter(surface => surface.confidence !== 'indirect' || (surface.reasons ?? []).length > 0)
  const changedSurfaces = surfaces.filter(surfaceChanged)
  const linkedSurfaces = surfaces.filter(surface => !surfaceChanged(surface))
  const missingSurfaces = changes?.missing_surfaces ?? []
  const gaps = coverageGaps(changes)
  const near = changes?.findings_near?.filter(activeFinding) ?? []
  const outsideOther = changes?.unmodeled_other ?? []
  const modelFiles = changes?.model_files ?? []
  const facts = changeFacts(changes, view)
  const shared = sharedChangeFiles(changes, nodes)
  const staleMap = health?.stale ?? {}
  const staleHits = hits.filter(behavior => staleMap[behavior.id] !== undefined).length
  const review = changes?.review ?? null
  const currentTask = <CurrentTask report={report} changes={changes} onOpenTask={onOpenTask} />
  const behaviorById = new Map(hits.map(behavior => [behavior.id, behavior]))
  const checkFor = (surface: ImpactSurface) => {
    const related = (surface.behaviors ?? []).flatMap(id => behaviorById.get(id) ?? [])
    const rule = related.find(b => b.confidence === 'direct') ?? related[0]
    return rule && changeCheck(rule, surface, changes?.evidence, decisions).prompt
  }

  // D-50: by file is the default list once more than one behavior answers; the
  // signal tier stays behind the persisted toggle. The domain lens filters
  // both lists — a presentation lens only, it never touches the review set.
  const lens = domainLens(changes, domains)
  const scopedChanges = domainFilter === null || changes === null || changes === undefined
    ? changes
    : { ...changes, behaviors: hits.filter(behavior => domainOf(behavior.id) === domainFilter) }
  const fileView = impactFileGroups(scopedChanges, nodes)
  const mode: 'file' | 'signal' = viewChoice === 'file' || viewChoice === 'signal'
    ? viewChoice
    : (hits.length > 1 ? 'file' : 'signal')
  const pickView = (next: 'file' | 'signal') => {
    setViewChoice(next)
    writePreference('ariadne.changes.view', next)
  }

  const groups = impactGroups(scopedChanges)
  const evidenceGroups = groups.filter(group => group.confidence === 'direct' || group.confidence === 'surface')
  const scopeGroup = groups.find(group => group.confidence === 'broad')
  const derivedGroup = groups.find(group => group.confidence === 'indirect')
  const origins = derivedGroup === undefined ? [] : [...new Set(derivedGroup.behaviors.flatMap(behavior => {
    const origin = behaviorOrigin(behavior)
    if (origin === null) return []
    const kind = origin.kind.length > 0
      ? reasonLabel({ kind: origin.kind, confidence: origin.confidence })
      : origin.confidence
    return [`${origin.id} (${kind})`]
  }))]
  const derivedNote = origins.length > 0
    ? `Reachable only through ${origins.join(', ')}; not independently touched.`
    : 'Reachable only through the changed set; none is independently touched.'

  const noEvidence = facts.evidence === 0
  const noEvidenceParts: string[] = []
  if (facts.scope > 0) {
    noEvidenceParts.push(
      `${facts.scope} behavior${facts.scope === 1 ? '' : 's'} ${facts.scope === 1 ? 'names' : 'name'} a changed file only in declared scope`,
    )
  }
  if (facts.downstream > 0) {
    noEvidenceParts.push(`${facts.downstream} ${facts.downstream === 1 ? 'is' : 'are'} downstream`)
  }
  const noEvidenceSub = [
    noEvidenceParts.length > 0 ? `${noEvidenceParts.join('; ')}.` : '',
    facts.codeGaps > 0
      ? `${facts.codeGaps} changed code file${facts.codeGaps === 1 ? ' has' : 's have'} no behavior.`
      : '',
  ].filter(part => part.length > 0).join(' ').trim()

  const noteStyle = { ...mono, fontSize: fs(9), color: 'var(--ari-muted)', lineHeight: 1.55 }
  const toggleStyle = {
    border: 'none', background: 'transparent', color: 'var(--ari-muted)',
    cursor: 'pointer', fontSize: fs(9), padding: 0, textDecoration: 'underline', textUnderlineOffset: 2,
  } as const

  const behaviorBands = (
    <>
      {evidenceGroups.map(group => (
        <Band key={group.confidence} icon={GROUP_ICON[group.confidence]} label={group.label} count={group.behaviors.length}>
          {group.behaviors.map(behavior => (
            <BehaviorRow
              key={behavior.id}
              behavior={behavior}
              changes={changes!}
              prefix={prefix}
              onOpenBehavior={onOpenBehavior}
            />
          ))}
        </Band>
      ))}

      {scopeGroup !== undefined && (
        <Band icon={GROUP_ICON.broad} label={scopeGroup.label} count={scopeGroup.behaviors.length}>
          <div style={{ ...noteStyle, padding: '4px 0 2px' }}>
            File-level only: no claim, invariant, or failure-mode anchor overlaps the changed lines.
          </div>
          {scopeGroup.behaviors.map(behavior => (
            <CompactBehaviorRow key={behavior.id} behavior={behavior} prefix={prefix} onOpenBehavior={onOpenBehavior} />
          ))}
        </Band>
      )}

      {derivedGroup !== undefined && (
        <Band
          icon={GROUP_ICON.indirect}
          label={derivedGroup.label}
          count={derivedGroup.behaviors.length}
          action={<button
            onClick={() => setShowDerived(value => !value)}
            aria-expanded={showDerived}
            aria-label={showDerived ? 'hide downstream dependents' : 'show downstream dependents'}
            style={toggleStyle}
          >{showDerived ? 'hide' : 'show'}</button>}
        >
          <div style={{ ...noteStyle, padding: '4px 0 2px' }}>{derivedNote}</div>
          {showDerived ? derivedGroup.behaviors.map(behavior => (
            <CompactBehaviorRow key={behavior.id} behavior={behavior} prefix={prefix} onOpenBehavior={onOpenBehavior} />
          )) : (
            <div style={{ ...noteStyle, paddingTop: 3 }}>
              {derivedGroup.behaviors.slice(0, 4).map(behavior => behavior.id).join(' · ')}
              {derivedGroup.behaviors.length > 4 ? ` · +${derivedGroup.behaviors.length - 4} more` : ''}
            </div>
          )}
        </Band>
      )}
    </>
  )

  const gapsBand = gaps.length > 0 ? (
    <Band icon="file" label="code outside the model" count={gaps.length}>
      {gaps.slice(0, 12).map(gap => (
        <GapRow key={gap.path} gap={gap} changes={changes} prefix={prefix} showReview={false} />
      ))}
      {gaps.length > 12 && (
        <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', paddingTop: 4 }}>+{gaps.length - 12} more</div>
      )}
    </Band>
  ) : null

  const findingsBand = near.length > 0 ? (
    <Band icon="finding" label="findings near these lines" count={near.length}>
      {near.map(finding => <FindingRow key={finding.id} finding={finding} />)}
    </Band>
  ) : null

  const changedCopyBand = changedSurfaces.length > 0 ? (
    <Band icon="surface" label="copy that changed" count={changedSurfaces.length}>
      {changedSurfaces.map(surface => (
        <SurfaceRow
          key={surface.id}
          surface={surface}
          prefix={prefix}
          showReview={false}
          compactKeys
          checkText={checkFor(surface)}
        />
      ))}
    </Band>
  ) : null

  const missingBand = missingSurfaces.length > 0 ? (
    <Band icon="surface" label="text with no modeled surface" count={missingSurfaces.length} tone="warn">
      {missingSurfaces.map(surface => (
        <SurfaceRow key={surface.id} surface={surface} prefix={prefix} showReview={false} />
      ))}
    </Band>
  ) : null

  const linkedCopyBand = linkedSurfaces.length > 0 ? (
    <Band
      icon="surface"
      label="copy linked to a behavior"
      count={linkedSurfaces.length}
      action={<button
        onClick={() => setShowLinkedCopy(value => !value)}
        aria-expanded={showLinkedCopy}
        aria-label={showLinkedCopy ? 'hide linked copy' : 'show linked copy'}
        style={toggleStyle}
      >{showLinkedCopy ? 'hide' : 'show'}</button>}
    >
      <div style={{ ...noteStyle, padding: '4px 0 2px' }}>
        No copy file or key changed; these are returned because a behavior declares them.
      </div>
      {showLinkedCopy ? linkedSurfaces.map(surface => (
        <SurfaceRow
          key={surface.id}
          surface={surface}
          prefix={prefix}
          showReview={false}
          compact
          checkText={checkFor(surface)}
        />
      )) : (
        <div style={{ ...noteStyle, paddingTop: 3 }}>
          {linkedSurfaces.slice(0, 4).map(surface => surface.id).join(' · ')}
          {linkedSurfaces.length > 4 ? ` · +${linkedSurfaces.length - 4} more` : ''}
        </div>
      )}
    </Band>
  ) : null

  const behaviorSection = hits.length === 0 ? null : (
    <>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '5px 14px', alignItems: 'baseline', marginTop: 16 }}>
        <ChangesViewToggle mode={mode} onPick={pickView} />
        <DomainLensRow lens={lens} active={domainFilter} onPick={setDomainFilter} />
      </div>
      {mode === 'file' ? (
        <FileView
          view={fileView}
          changes={changes!}
          prefix={prefix}
          onOpenBehavior={onOpenBehavior}
          expandAll={expandFiles}
        />
      ) : (
        behaviorBands
      )}
    </>
  )

  return (
    <div style={{ paddingTop: 4 }}>
      {hits.length === 0 ? (
        <Lead
          tone="warn"
          kicker="BLIND SPOT"
          title="No modeled behavior covers this change"
          sub="The model has blind spots here — see the files below rather than assuming nothing changed."
        >
          <Facts facts={facts} shared={shared} />
          {currentTask}
        </Lead>
      ) : (
        <Lead
          tone={noEvidence && facts.codeGaps > 0 ? 'warn' : 'accent'}
          kicker="WORKTREE"
          title={noEvidence ? 'No anchored behavior changed' : `${facts.files} file${facts.files === 1 ? '' : 's'} changed in the worktree`}
          {...(noEvidence && noEvidenceSub.length > 0 ? { sub: noEvidenceSub } : {})}
        >
          {scopedChanges && <DirectEvidence impact={scopedChanges} decisions={decisions} onOpen={onOpenBehavior} />}
          <Facts facts={facts} shared={shared} />
          {currentTask}
        </Lead>
      )}

      {changes && <EvidenceIndex impact={changes} report={report} health={health} onOpen={onOpenBehavior} />}

      {facts.evidence > 0 ? (
        <>
          {behaviorSection}
          {findingsBand}
          {gapsBand}
        </>
      ) : (
        <>
          {gapsBand}
          {findingsBand}
          {behaviorSection}
        </>
      )}

      {changedCopyBand}
      {missingBand}
      {linkedCopyBand}

      {(outsideOther.length > 0 || modelFiles.length > 0) && (
        <div style={{ ...noteStyle, marginTop: 10 }}>
          {outsideOther.length > 0 && `${outsideOther.length} non-code file${outsideOther.length === 1 ? '' : 's'} changed outside the model. `}
          {modelFiles.length > 0 && `${modelFiles.length} model file${modelFiles.length === 1 ? '' : 's'} changed (the map itself, not a coverage gap).`}
        </div>
      )}

      {staleHits > 0 && (
        <div style={{ ...noteStyle, color: 'var(--ari-medium)', marginTop: 8 }}>
          {staleHits} returned behavior{staleHits === 1 ? ' is' : 's are'} stale against generated_at; that is model debt, independent of this diff.
        </div>
      )}

      {review !== null && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 12 }}>
          Review answers belong to a task. Open Tasks to answer {review.required_total - review.required_answered} owed
          {' '}item{review.required_total - review.required_answered === 1 ? '' : 's'}
          {review.optional_total - review.optional_answered > 0
            ? ` · ${review.optional_total - review.optional_answered} optional`
            : ''}.
        </div>
      )}
    </div>
  )
}

function reportTail(view: ChangesView, health: Health | null | undefined): ReactNode {
  const stale = Object.keys(health?.stale ?? {}).length
  const messages: string[] = []
  if (view.needsReview > 0) messages.push(`${view.needsReview} returned behavior${view.needsReview === 1 ? '' : 's'} still need review against the model.`)
  if (stale > 0) messages.push(`${stale} modeled behavior${stale === 1 ? '' : 's'} changed since their generated_at. The model is not reconciled.`)
  if (messages.length === 0) messages.push('No uncommitted changes. Task history is in Tasks.')
  return (
    <div style={{ fontSize: fs(11), color: 'var(--ari-body)', lineHeight: 1.55, marginTop: 6 }}>{messages.join(' ')}</div>
  )
}

/** Tasks is the report library: unfinished work and history, plus the selected range. */
export function TasksTab({
  changes, view, health, report, selection, nodes, reports, selectedReport, currentReportId, prefix,
  onReport, onRetry, onDisposition, onOpenBehavior,
}: ImpactTabProps) {
  const [filter, setFilter] = useState('')
  const list = reports ?? []
  const selected = selectedReport ?? report?.id ?? null
  const staleMap = health?.stale ?? {}
  const review = changes?.review ?? null
  const reviewDisabledReason = selected === null
    ? 'select a task report to record dispositions'
    : (view.status !== 'changed' && view.status !== 'clean') || view.staleData
      ? 'the diff must be current before recording dispositions'
      : undefined

  const detail = (wide: boolean) => (
    <div style={{ minWidth: 0, paddingTop: wide ? 6 : 2 }}>
      {report !== null && report !== undefined ? (
        <>
          <ReportBody
            report={report}
            changes={changes}
            nodes={nodes}
            prefix={prefix}
            selection={selection ?? changes?.report_selection ?? null}
            wide={wide}
            onOpenBehavior={onOpenBehavior}
          />
          {changes !== null
            && (changes.changed > 0 || (changes.survey?.areas ?? []).length > 0)
            && report.status !== 'done' && report.status !== 'abandoned' && (
            <ImpactReviewBands
              changes={changes}
              view={view}
              review={review}
              nodes={nodes}
              prefix={prefix}
              reviewDisabledReason={reviewDisabledReason}
              onDisposition={onDisposition}
              onOpenBehavior={onOpenBehavior}
            />
          )}
        </>
      ) : view.status === 'failed' || view.status === 'incomplete' ? (
        <StateLead view={view} onRetry={onRetry} />
      ) : (
        <div>
          {list.length === 0 ? (
            <Lead kicker="TASKS" title="No reports recorded" sub="A task report is the durable record of a range; this workspace has none yet." />
          ) : (
            <Lead kicker="TASKS" title="Select a report" sub="Open the list to pick the task range to read." />
          )}
        </div>
      )}
      {changes !== null && changes.changed === 0 && view.status === 'clean' && report !== undefined && report !== null && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 8 }}>
          No changes in the selected task range.
        </div>
      )}
    </div>
  )

  return (
    <div style={{ paddingTop: 4, display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <Split
        listAria="Task reports"
        count={list.length}
        storageKey="tasks"
        railWidth={208}
        resetKey={selected ?? undefined}
        bar={() => <ReportBar report={report} count={list.length} />}
        rail={(
          <ReportRail
            reports={list}
            selected={selected}
            currentReportId={currentReportId}
            filter={filter}
            onFilter={setFilter}
            onSelect={id => { if (id.length > 0) onReport?.(id) }}
          />
        )}
        detail={detail}
      />
    </div>
  )
}
