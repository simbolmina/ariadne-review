import { useState } from 'react'
import { Anchor, CopyButton } from './bits.tsx'
import { changeCheck, formatRanges, manualQaState, surfaceChanged } from './state.ts'
import type { Decision, Health, Impact, Report, Wording, WorktreeEvidence } from './state.ts'

const compact = { fontSize: '0.88em', lineHeight: 1.55, overflowWrap: 'anywhere' } as const
const warning = { color: 'var(--ari-medium)' }
const link = { color: 'var(--ari-d0)', background: 'none', cursor: 'pointer', border: 0, padding: 0, font: 'inherit' }

function WordingRow({ row }: { row: Wording }) {
  return (
    <div style={{ margin: '5px 0' }}>
      <code>{row.key}</code>
      {row.value !== undefined && <div style={{ whiteSpace: 'pre-wrap', fontWeight: 600 }}>{row.value}</div>}
      {row.warning && <div style={warning}>{row.warning}</div>}
      <Anchor anchor={row.anchor} />
      {row.uses?.map((use, i) => <Anchor key={i} anchor={use} />)}
    </div>
  )
}

/** The check quotes only the first linked key. Remaining keys stay available in the pane. */
export function DirectEvidence({ impact, decisions, onOpen }: {
  impact: Impact; decisions?: Decision[]; onOpen?: (id: string) => void
}) {
  const [more, setMore] = useState(false)
  const data = impact.evidence
  if (!data) return null
  const rule = impact.behaviors.find(b => b.confidence === 'direct'
    && b.reasons.some(r => r.anchor && !r.optional_reason))
  if (!rule) return null
  const linked = impact.surfaces.filter(s => s.behaviors?.includes(rule.id))
  const surface = linked.find(s => data.wording[s.id]?.length) ?? linked[0]
  const rows = linked.flatMap(s => (data.wording[s.id] ?? []).map(row => ({ surface: s, row })))
  const first = rows[0]?.row
  const { reason, preview, relevant, prompt } = changeCheck(rule, surface, data, decisions)
  if (!reason) return null
  return (
    <div style={{ ...compact, marginTop: 6 }}>
      <button style={link} onClick={() => onOpen?.(rule.id)}>{rule.id}</button> · recorded {reason.kind}
      <div>{reason.text || rule.title}</div>
      {preview && <div style={{ whiteSpace: 'pre-wrap', margin: '4px 0', fontFamily: 'monospace' }}>
        {preview.before && <div style={{ color: 'var(--ari-high)' }}>− {preview.before}</div>}
        <div style={{ color: 'var(--ari-ok)' }}>+ {preview.after}</div>
      </div>}
      <Anchor anchor={reason.anchor} />
      {preview && preview.edit !== reason.anchor && <Anchor anchor={preview.edit} label={`Edit · ${preview.edit}`} />}
      {surface && <div style={{ marginTop: 6 }}>
        {surfaceChanged(surface) ? 'Changed screen or text' : 'Linked wording'} · {surface.title || surface.id}
        {first ? <WordingRow row={first} /> : <Anchor anchor={surface.file} />}
      </div>}
      {rows.length > 1 && <details onToggle={event => setMore(event.currentTarget.open)}>
        <summary>More linked text ({rows.length - 1})</summary>
        {more && rows.slice(1).map(({ surface, row }, i) => <div key={i}>{surface.id}<WordingRow row={row} /></div>)}
      </details>}
      {relevant.map(d => <div key={d.id}>
        <strong>{d.status === 'open' ? 'Open question' : 'Owner decision'} · {d.id}</strong> {d.text}
      </div>)}
      <CopyButton label="Copy check" text={prompt} />
    </div>
  )
}

// The host returns at most 30 lines per excerpt, including five lines of padding per side.
function FileEvidence({ path, entry, status, onOpen }: {
  path: string; entry: WorktreeEvidence['files'][string]; status: string; onOpen?: (id: string) => void
}) {
  const [open, setOpen] = useState(false)
  const context = entry.context ?? []
  return (
    <details onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>{path} · {status} {context.length > 0 && `· ${context.length} nearby`}</summary>
      {open && <>
        {entry.ranges.flatMap(([start, end]) => Array.from({ length: Math.ceil((end - start + 1) / 20) }, (_, i) => {
          const from = start + 20 * i
          return <Anchor key={from} anchor={`${path}:${from}-${Math.min(from + 19, end)}`} />
        }))}
        {entry.removed.length > 0 && <div>Removed from base · {formatRanges(entry.removed)}. No current lines.</div>}
        {!entry.ranges.length && status !== 'deleted' && <Anchor anchor={path} />}
        {context.map(item => <div key={item.behavior + item.kind} style={{ marginTop: 6 }}>
          <strong>Context · {item.kind} · {item.distance} lines away</strong>
          <div><button style={link} onClick={() => onOpen?.(item.behavior)}>{item.behavior}</button> {item.text}</div>
          <Anchor anchor={item.anchor} />
        </div>)}
      </>}
    </details>
  )
}

export function EvidenceIndex({ impact, health, report, onOpen }: {
  impact: Impact; health?: Health | null; report?: Report | null; onOpen?: (id: string) => void
}) {
  if (!impact.evidence) return null
  const files = Object.entries(impact.evidence.files)
  const outside = files.filter(([, entry]) => entry.outside)
  const qa = manualQaState(report)
  const review = impact.review
  return (
    <div style={{ ...compact, marginTop: 8 }}>
      {outside.length > 0 && <div style={warning}>Outside module coverage · {outside.map(([path]) => path).join(', ')}</div>}
      <details>
        <summary>Changed files ({files.length}) · lines and nearby context</summary>
        {files.map(([path, entry]) => <FileEvidence key={path} path={path} entry={entry}
          status={impact.files[path].status} onOpen={onOpen} />)}
      </details>
      <details>
        <summary>Checks, review and gaps</summary>
        <div>Model verification · {health ? `${health.errors.length} errors, ${health.warnings.length} warnings` : 'unavailable'}</div>
        <div>Required answers · {review ? `${review.required_answered} of ${review.required_total}` : 'no review recorded'}</div>
        <div>Unmapped · {impact.gaps?.length ?? 0} code files, {impact.missing_surfaces?.length ?? 0} text groups</div>
        {report?.summary?.verification?.length ? <div>Recorded checks · {report.id}
          {report.summary.verification.map((line, i) => <div key={i}>{line}</div>)}
        </div> : <div>No task checks recorded</div>}
        {report && <div>{report.id} · {qa.label}
          {qa.state === 'pending' && qa.steps.map((step, i) => <div key={i}>{step}</div>)}
        </div>}
      </details>
    </div>
  )
}
