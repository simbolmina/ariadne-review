import { useMemo, useState } from 'react'
import { Anchor, Band, CopyButton, TextRow } from './bits.tsx'
import { findingHandoff, findingTriage } from './state.ts'
import type { Finding, Model, FindingScopeFilter, FindingStatusFilter } from './state.ts'

const fs = (n: number) => `calc(var(--dsh-content-font-size, 14px) * ${(n / 14).toFixed(3)} * var(--ari-scale, 1))`
const mono = { fontFamily: 'var(--dsh-font-family-code, ui-monospace, Menlo, monospace)' } as const

const SEVERITY_COLOR: Record<'high' | 'medium' | 'low', string> = {
  high: 'var(--ari-high)',
  medium: 'var(--ari-medium)',
  low: 'var(--ari-low)',
}

const SEVERITIES = ['high', 'medium', 'low'] as const

function FilterChip({ label, count, active, onClick }: {
  label: string
  count?: number | undefined
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      aria-pressed={active}
      style={{
        display: 'inline-flex', alignItems: 'baseline', gap: 4,
        ...mono, fontSize: fs(8.8), cursor: 'pointer', borderRadius: 5, padding: '1px 6px',
        border: `1px solid ${active ? 'var(--ari-line)' : 'transparent'}`,
        background: active ? 'var(--ari-panel)' : 'transparent',
        color: active ? 'var(--ari-title)' : 'var(--ari-muted)',
        transition: 'background 140ms, border-color 140ms',
      }}
    >
      {label}{count !== undefined ? ` ${count}` : ''}
    </button>
  )
}

export function FindingRow({ finding }: {
  finding: Omit<Finding, 'kind'> & { kind?: string; gap?: number }
}) {
  const { text, label, objection, suggestion } = findingHandoff(finding)
  const gap = finding.gap === undefined ? '' : finding.gap === 0 ? 'lines changed' : `${finding.gap} lines away`
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '8px 0', overflowWrap: 'anywhere', fontSize: fs(11), lineHeight: 1.55 }}>
      <div style={{ color: 'var(--ari-title)', fontWeight: 600 }}>{finding.text}</div>
      {objection && <div style={{ color: 'var(--ari-medium)' }}>{objection}</div>}
      {suggestion && <div>{suggestion}</div>}
      <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', margin: '4px 0' }}>
        {[finding.id, finding.kind, finding.scope, finding.status, gap].filter(Boolean).join(' · ')}
        <span style={{ color: SEVERITY_COLOR[finding.severity] }}> · {finding.severity}</span>
      </div>
      <CopyButton text={text} label={label} />
      {finding.nodes?.length ? <div>{finding.nodes.join(' · ')}</div> : null}
      <Anchor anchor={finding.anchor} />
    </div>
  )
}

type FindingsProps = { model: Pick<Model, 'findings' | 'reports'>; onReport?: (id: string) => void }

function Archive({ label, rows, hint, model, onReport }: FindingsProps & {
  label: string; rows: Finding[]; hint: string
}) {
  const [open, setOpen] = useState(false)
  if (!rows.length) return null
  return (
    <Band icon="archive" label={label} count={rows.length} action={
      <button aria-label={`${open ? 'Hide' : 'Show'} ${label}`} aria-expanded={open}
        onClick={() => setOpen(!open)} style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer' }}>
        {open ? 'hide' : 'show'}
      </button>
    }>
      {!open && <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{hint}</div>}
      {open && rows.map(row => {
        const id = row.fixed_by?.trim()
        const available = id && model.reports?.some(report => report.id === id)
        return <TextRow key={row.id} title={row.text} detail={row.resolution || label}
          meta={`${row.id} · ${row.kind}`}
          footer={available && onReport
            ? <button onClick={() => onReport(id)}>Open {id} in Tasks</button>
            : id ? `${id} unavailable` : undefined} />
      })}
    </Band>
  )
}

export function FindingsTab({ model, onReport }: FindingsProps) {
  const [status, setStatus] = useState<FindingStatusFilter>('all')
  const [kind, setKind] = useState<string | null>(null)
  const [scope, setScope] = useState<FindingScopeFilter>('all')
  const triage = useMemo(
    () => findingTriage(model.findings, { status, kind, scope }),
    [model.findings, status, kind, scope],
  )
  const severityTotal = triage.severity.high + triage.severity.medium + triage.severity.low
  const kinds = kind !== null && !triage.kinds.some(item => item.kind === kind)
    ? [...triage.kinds, { kind, count: 0 }]
    : triage.kinds
  const scopes = scope !== 'all' && !triage.scopes.some(item => item.scope === scope)
    ? [...triage.scopes, { scope, count: 0 }]
    : triage.scopes
  const showScopes = scopes.some(item => item.scope !== 'unscoped')

  if ((model.findings ?? []).length === 0) {
    return <div style={{ color: 'var(--ari-muted)', fontSize: fs(11.4), padding: '16px 2px' }}>No findings recorded.</div>
  }

  return (
    <div style={{ paddingTop: 4 }}>
      {severityTotal > 0 && (
        <div style={{ marginTop: 8 }}>
          <div style={{ display: 'flex', gap: 1, height: 5, borderRadius: 2, overflow: 'hidden' }}>
            {SEVERITIES.map(severity => {
              const count = triage.severity[severity]
              return count > 0 ? (
                <span key={severity} title={`${severity} ${count}`} style={{ flexGrow: count, flexBasis: 0, background: SEVERITY_COLOR[severity] }} />
              ) : null
            })}
          </div>
          <div style={{ display: 'flex', gap: 10, marginTop: 4 }}>
            {SEVERITIES.map(severity => (
              <span key={severity} style={{ ...mono, fontSize: fs(8.8), color: SEVERITY_COLOR[severity] }}>
                {severity} {triage.severity[severity]}
              </span>
            ))}
          </div>
        </div>
      )}

      <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', marginTop: 14 }}>
        {(['all', 'open', 'confirmed'] as const).map(value => (
          <FilterChip
            key={value}
            label={value}
            count={triage.status[value]}
            active={status === value}
            onClick={() => setStatus(value)}
          />
        ))}
      </div>
      {kinds.length > 0 && (
        <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', marginTop: 3 }}>
          <FilterChip label="all kinds" active={kind === null} onClick={() => setKind(null)} />
          {kinds.map(item => (
            <FilterChip
              key={item.kind}
              label={item.kind}
              count={item.count}
              active={kind === item.kind}
              onClick={() => setKind(kind === item.kind ? null : item.kind)}
            />
          ))}
        </div>
      )}

      {showScopes && (
        <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', marginTop: 3 }}>
          <FilterChip label="all scopes" active={scope === 'all'} onClick={() => setScope('all')} />
          {scopes.map(item => (
            <FilterChip
              key={item.scope}
              label={item.scope === 'model' ? 'model debt' : item.scope}
              count={item.count}
              active={scope === item.scope}
              onClick={() => setScope(scope === item.scope ? 'all' : item.scope as FindingScopeFilter)}
            />
          ))}
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        {triage.live.length === 0 ? (
          <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '8px 0' }}>
            No findings in this triage queue.
          </div>
        ) : triage.live.map(finding => (
          <FindingRow key={finding.id} finding={finding} />
        ))}
      </div>

      <Archive label="fixed" rows={triage.fixed} model={model} onReport={onReport}
        hint="resolved, not part of the triage queue" />
      <Archive label="corrected" rows={triage.corrected} model={model} onReport={onReport}
        hint="the finding was wrong; the model changed" />
      <Archive label="dismissed" rows={triage.dismissed} model={model} onReport={onReport}
        hint="archived, not part of the triage queue" />
    </div>
  )
}
