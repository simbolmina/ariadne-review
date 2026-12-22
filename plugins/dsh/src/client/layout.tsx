import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Anchor, Band, BandLead, Icon, Lead, Split, TextRow, clamp,
} from './bits.tsx'
import {
  CLAIM_BUDGET,
  CLAIM_KIND_MEANING,
  decisionMatches,
  decisionRegister,
  describeState,
  domainSections,
  filteredClaims,
  isClaimKind,
  mapNeighbors,
  scopeNote,
  scopePath,
  searchModel,
  shapeLedger,
  shortenPath,
  surfaceKeysLabel,
  surfaceLocaleLabel,
  walkMap,
} from './state.ts'
import type {
  Claim,
  ClaimKindValue,
  Decision,
  MapEntry,
  Model,
  Node,
  SurfaceDef,
  SurfaceHealth,
} from './state.ts'

const fs = (n: number) => `calc(var(--dsh-content-font-size, 14px) * ${(n / 14).toFixed(3)} * var(--ari-scale, 1))`
const mono = { fontFamily: 'var(--dsh-font-family-code, ui-monospace, Menlo, monospace)' } as const
const colorFor = (id: string) => `var(--ari-d${[...id].reduce((a, c) => a + c.charCodeAt(0), 0) % 6})`

const CLAIM_ICON: Record<ClaimKindValue, string> = {
  trigger: 'trigger', order: 'order', guard: 'guard', state: 'state',
  effect: 'effect', rule: 'rule', failure: 'failure', surface: 'surface', untyped: 'claim',
}

function domainColor(model: Model, id: string): string {
  const index = (model.domains ?? []).findIndex(domain => domain.id === id)
  return index >= 0 ? `var(--ari-d${index % 3})` : colorFor(id)
}

function nodeMeta(node: Node): string {
  const claims = (node.l1 ?? []).length
  const failures = (node.failure_modes ?? []).length
  const invariants = (node.invariants ?? []).length
  const budget = claims > CLAIM_BUDGET ? ` · over the ${CLAIM_BUDGET}-claim budget` : ''
  return `${claims} claims · ${failures} failures · ${invariants} invariant${invariants === 1 ? '' : 's'}${budget}`
}

function Chip({ children, color, title }: { children: ReactNode; color?: string | undefined; title?: string | undefined }) {
  return (
    <span title={title} style={{
      ...mono, fontSize: fs(9.2), color: color ?? 'var(--ari-dim)', background: 'var(--ari-panel)',
      border: '1px solid var(--ari-line)', borderRadius: 5, padding: '1px 5px',
      maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
    }}>{children}</span>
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

function MapRow({ entry, active, stale, pending, onSelect }: {
  entry: MapEntry
  active: boolean
  stale?: string[] | undefined
  pending?: string[] | undefined
  onSelect: (id: string) => void
}) {
  return (
    <button
      onClick={() => onSelect(entry.node.id)}
      aria-current={active}
      title={`${entry.node.id}\n${entry.node.title}`}
      style={{
        display: 'block', width: '100%', textAlign: 'left', cursor: 'pointer',
        border: 'none', borderLeft: `2px solid ${active ? 'var(--ari-medium)' : 'transparent'}`,
        background: active ? 'var(--ari-panel)' : 'transparent',
        padding: `4px 0 4px ${entry.parent === undefined ? 5 : 15}px`,
        transition: 'background 140ms, border-color 140ms', minWidth: 0,
      }}
    >
      <span style={{ display: 'flex', gap: 5, alignItems: 'baseline', minWidth: 0 }}>
        <span style={{ fontSize: fs(11.3), fontWeight: 600, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
          {entry.node.title}
        </span>
        {stale !== undefined && (
          <span title={stale.slice(0, 4).join('\n')} style={{
            width: 4, height: 4, borderRadius: 2, background: 'var(--ari-medium)', flex: 'none', marginTop: 5,
          }} />
        )}
        {pending !== undefined && pending.length > 0 && (
          <span
            title={`Reviewed in the worktree; stamp after the commit:\n${pending.slice(0, 4).join('\n')}`}
            style={{
              ...mono, fontSize: fs(8.2), color: 'var(--ari-medium)', border: '1px solid var(--ari-line)',
              borderRadius: 4, padding: '0 3px', flex: 'none', marginTop: 1,
            }}
          >stamp</span>
        )}
      </span>
      <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', ...clamp(1) }}>
        {nodeMeta(entry.node)}
      </span>
    </button>
  )
}

function MapRail({ model, entries, query, onQuery, selected, onSelect, stale, pending }: {
  model: Model
  entries: MapEntry[]
  query: string
  onQuery: (value: string) => void
  selected: string | null
  onSelect: (id: string) => void
  stale?: Record<string, string[]> | undefined
  pending?: Record<string, string[]> | undefined
}) {
  const searching = query.trim().length > 0
  const hits = useMemo(() => searchModel(model, query), [model, query])
  const matched = useMemo(() => {
    if (!searching) return []
    const ids = new Set([...hits.flows, ...hits.components].map(node => node.id))
    return entries.filter(entry => ids.has(entry.node.id))
  }, [entries, hits.components, hits.flows, searching])
  const sections = useMemo(() => domainSections(model), [model])

  const input = (
    <input
      value={query}
      onChange={event => onQuery(event.target.value)}
      onKeyDown={event => {
        if (event.key === 'Escape') onQuery('')
        if (event.key === 'Enter' && matched[0] !== undefined) onSelect(matched[0].node.id)
      }}
      placeholder="search behaviors"
      aria-label="Search the model"
      style={{
        width: '100%', boxSizing: 'border-box', padding: '4px 7px', marginTop: 5, marginBottom: 4,
        background: 'transparent', border: '1px solid var(--ari-line)', borderRadius: 6,
        color: 'var(--ari-title)', fontSize: fs(10.4), outline: 'none',
      }}
    />
  )

  if (searching) {
    return (
      <div style={{ paddingTop: 2 }}>
        {input}
        <div style={{
          ...mono, fontSize: fs(8.8), fontWeight: 600, letterSpacing: '.12em', textTransform: 'uppercase',
          color: 'var(--ari-muted)', paddingBottom: 3, borderBottom: '1px solid var(--ari-line)',
        }}>{matched.length} matching line{matched.length === 1 ? '' : 's'}</div>
        {matched.length === 0 ? (
          <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '7px 0' }}>
            no behavior matches “{query}”
          </div>
        ) : matched.map(entry => (
          <MapRow
            key={entry.node.id}
            entry={entry}
            active={entry.node.id === selected}
            stale={stale?.[entry.node.id]}
            pending={pending?.[entry.node.id]}
            onSelect={onSelect}
          />
        ))}
      </div>
    )
  }

  return (
    <div style={{ paddingTop: 2 }}>
      {input}
      {sections.map(section => {
        const list = entries.filter(entry => entry.domain.id === section.domain.id)
        const groups: { key: string; title?: string; entries: MapEntry[] }[] = []
        for (const entry of list) {
          const key = entry.group?.id ?? ''
          const last = groups[groups.length - 1]
          if (last !== undefined && last.key === key) last.entries.push(entry)
          else groups.push({ key, ...(entry.group?.title === undefined ? {} : { title: entry.group.title }), entries: [entry] })
        }
        const color = domainColor(model, section.domain.id)
        return (
          <div key={section.domain.id} style={{ marginTop: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, paddingBottom: 2 }}>
              <span style={{ width: 4, height: 4, borderRadius: 2, background: section.painted ? color : 'var(--ari-line)', flex: 'none' }} />
              <span style={{
                ...mono, fontSize: fs(9.2), fontWeight: 600, letterSpacing: '.12em',
                textTransform: 'uppercase', color: section.painted ? 'var(--ari-title)' : 'var(--ari-muted)',
              }} title={section.domain.title}>{section.domain.id}</span>
              <span style={{ marginLeft: 'auto', ...mono, fontSize: fs(8.8), color: 'var(--ari-muted)' }}>
                {list.length}
              </span>
            </div>
            {!section.painted && (
              <div style={{
                margin: '3px 0 5px 10px', padding: '4px 7px', border: '1px dashed var(--ari-line)',
                borderRadius: 5, ...mono, fontSize: fs(8.8), color: 'var(--ari-muted)', lineHeight: 1.5,
              }}>declared, no behaviors yet</div>
            )}
            {groups.map(group => (
              <div key={`${section.domain.id}-${group.key}`}>
                {group.title !== undefined && (
                  <div style={{
                    ...mono, fontSize: fs(8.6), letterSpacing: '.1em', textTransform: 'uppercase',
                    color: 'var(--ari-muted)', padding: '4px 0 1px 10px',
                  }}>{group.title} · {group.entries.length}</div>
                )}
                {group.entries.map(entry => (
                  <MapRow
                    key={entry.node.id}
                    entry={entry}
                    active={entry.node.id === selected}
                    stale={stale?.[entry.node.id]}
                    pending={pending?.[entry.node.id]}
                    onSelect={onSelect}
                  />
                ))}
              </div>
            ))}
          </div>
        )
      })}
    </div>
  )
}

function BehaviorBar({ entry }: { entry: MapEntry | undefined }) {
  if (entry === undefined) {
    return <span style={{ ...mono, fontSize: fs(10.4), color: 'var(--ari-muted)' }}>no behavior selected</span>
  }
  const crumb = [entry.domain.title, entry.group?.title].filter(value => value !== undefined && value !== '').join(' / ')
  return (
    <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
      {crumb.length > 0 && (
        <span style={{
          ...mono, fontSize: fs(8.8), letterSpacing: '.08em', textTransform: 'uppercase',
          color: 'var(--ari-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{crumb}</span>
      )}
      <span style={{ fontSize: fs(11.8), fontWeight: 600, color: 'var(--ari-title)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {entry.node.title}
      </span>
    </span>
  )
}

function SurfaceCard({ surface, prefix, state }: {
  surface: SurfaceDef
  prefix?: string | undefined
  state?: SurfaceHealth | undefined
}) {
  const missing = new Set(state?.missing ?? [])
  return (
    <div style={{ borderTop: '1px solid var(--ari-line)', padding: '7px 0', minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'baseline', flexWrap: 'wrap' }}>
        <span style={{ fontSize: fs(11.2), fontWeight: 620, color: 'var(--ari-title)', ...clamp(1), minWidth: 0 }}>
          {surface.title ?? surface.id}
        </span>
        <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{surface.id}</span>
        {surface.kind !== undefined && <Chip>{surface.kind}</Chip>}
        <span style={{
          marginLeft: 'auto', ...mono, fontSize: fs(9),
          color: (state?.missing.length ?? 0) > 0 ? 'var(--ari-high)' : 'var(--ari-muted)', flex: 'none',
        }}>{surfaceLocaleLabel(surface, state)}</span>
      </div>
      {surface.file !== undefined && (
        <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 1, ...clamp(1) }}>
          {shortenPath(surface.file, prefix)}
        </div>
      )}
      {(surface.keys ?? []).length > 0 && (
        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 3 }}>
          <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginRight: 2 }}>{surfaceKeysLabel(surface, state)}</span>
          {(surface.keys ?? []).map(key => (
            <span key={key} title={missing.has(key) ? 'not found in the base strings file' : key} style={{
              ...mono, fontSize: fs(9),
              color: missing.has(key) ? 'var(--ari-high)' : 'var(--ari-muted)',
              border: `1px solid ${missing.has(key) ? 'var(--ari-high)' : 'var(--ari-line)'}`,
              borderRadius: 4, padding: '0 4px',
            }}>{key}</span>
          ))}
        </div>
      )}
      {surface.note !== undefined && (
        <div style={{ fontSize: fs(10.2), color: 'var(--ari-dim)', marginTop: 3, lineHeight: 1.5, ...clamp(2) }}>{surface.note}</div>
      )}
    </div>
  )
}

function ClaimRow({ claim, index, prefix }: { claim: Claim; index: number; prefix?: string | undefined }) {
  const kind: ClaimKindValue = isClaimKind(claim.kind) ? claim.kind : 'untyped'
  return (
    <div style={{ display: 'flex', gap: 10, padding: '8px 0', borderTop: '1px solid var(--ari-line)', minWidth: 0 }}>
      <span style={{
        ...mono, fontSize: fs(9.6), color: 'var(--ari-num)', flex: 'none',
        width: 18, textAlign: 'right', lineHeight: 1.8,
      }}>{String(index + 1).padStart(2, '0')}</span>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ fontSize: fs(11.6), lineHeight: 1.65, color: 'var(--ari-body)' }}>
          {kind !== 'untyped' && (
            <span title={CLAIM_KIND_MEANING[kind]} style={{ display: 'inline-flex', verticalAlign: '-2px', marginRight: 5, color: 'var(--ari-muted)' }}>
              <Icon name={CLAIM_ICON[kind]} size={10} />
            </span>
          )}
          {claim.claim}
          {claim.anchor !== undefined && claim.anchor.length > 0 && (
            <Anchor anchor={claim.anchor} inline label={shortenPath(claim.anchor, prefix)} />
          )}
        </div>
      </div>
    </div>
  )
}

function NodeDetail({ entry, entries, model, prefix, surfaceState, stale, pending, wide, onSelect }: {
  entry: MapEntry
  entries: MapEntry[]
  model: Model
  prefix?: string | undefined
  surfaceState?: Record<string, SurfaceHealth> | undefined
  stale?: string[] | undefined
  pending?: string[] | undefined
  wide?: boolean | undefined
  onSelect: (id: string) => void
}) {
  const [isolate, setIsolate] = useState<ClaimKindValue | null>(null)
  const node = entry.node
  const claims = node.l1 ?? []
  const ledger = shapeLedger(node)
  const visible = filteredClaims(claims, isolate)
  const failures = node.failure_modes ?? []
  const invariants = node.invariants ?? []
  const state = describeState(node.state)
  const dependencies = node.depends_on ?? []
  const surfaces = model.surfaces ?? {}
  const nodeSurfaces = (node.surfaces ?? []).map(id => surfaces[id] ?? { id })
  const files = node.files ?? []
  const byId = new Map((model.nodes ?? []).map(item => [item.id, item]))
  const color = domainColor(model, entry.domain.id)
  const { previous, next } = mapNeighbors(entries, node.id)
  const crumb = [entry.domain.title, entry.group?.title].filter(value => value !== undefined && value !== '').join(' / ')

  return (
    <div style={{ minWidth: 0, paddingBottom: 12 }}>
      <div style={{ marginTop: 2 }}>
        {wide !== false && crumb.length > 0 && (
          <div style={{
            ...mono, fontSize: fs(9), letterSpacing: '.08em', textTransform: 'uppercase',
            color: 'var(--ari-muted)', ...clamp(1),
          }}>{crumb}</div>
        )}
        {wide !== false && (
          <div style={{ fontSize: fs(15.2), fontWeight: 650, color: 'var(--ari-title)', lineHeight: 1.4, ...clamp(2), marginTop: 1 }}>
            {node.title}
          </div>
        )}
        <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 2, ...clamp(2) }}>
          {node.id} · {nodeMeta(node)}
        </div>
      </div>

      <div style={{
        fontSize: fs(12), lineHeight: 1.65, color: 'var(--ari-body)',
        borderLeft: `2px solid ${color}`, padding: '1px 0 1px 10px', marginTop: 12,
      }}>{node.l0}</div>

      {pending !== undefined && pending.length > 0 && (
        <Band icon="archive" label="pending stamp" count="reviewed" tone="ok">
          <div style={{ fontSize: fs(10.4), color: 'var(--ari-body)', lineHeight: 1.55, padding: '5px 0 2px' }}>
            Reviewed in the worktree. After the commit, run <code>ariadne stamp {node.id}</code>.
          </div>
          {pending.slice(0, 4).map(path => (
            <div key={path} style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{shortenPath(path, prefix)}</div>
          ))}
        </Band>
      )}

      {stale !== undefined && stale.length > 0 && (
        <Band icon="finding" label="needs review" count={stale.length} tone="warn">
          <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-medium)', padding: '5px 0 2px' }}>
            {stale.length} file{stale.length === 1 ? '' : 's'} changed since {node.generated_at ?? 'generated_at'}
          </div>
          {stale.slice(0, 4).map(path => (
            <div key={path} style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)' }}>{shortenPath(path, prefix)}</div>
          ))}
        </Band>
      )}

      {ledger.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 16 }}>
          {ledger.map(item => {
            const active = isolate === item.kind
            const meaning = item.kind === 'untyped' ? 'claim has no declared kind' : CLAIM_KIND_MEANING[item.kind]
            return (
              <button
                key={item.kind}
                onClick={() => setIsolate(active ? null : item.kind)}
                aria-pressed={active}
                title={meaning}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 4, minHeight: 21,
                  ...mono, fontSize: fs(9),
                  color: active ? 'var(--ari-title)' : 'var(--ari-muted)',
                  border: `1px solid ${active ? 'var(--ari-line)' : 'transparent'}`,
                  background: active ? 'var(--ari-panel)' : 'transparent',
                  borderRadius: 5, padding: '1px 5px', cursor: 'pointer',
                  transition: 'background 140ms, border-color 140ms',
                }}
              >
                <Icon name={CLAIM_ICON[item.kind]} size={10} />
                {item.kind} {item.count}
              </button>
            )
          })}
        </div>
      )}

      <Band
        icon="ledger"
        label="claims"
        count={`${visible.length} of ${claims.length}`}
        action={isolate === null ? undefined : (
          <button
            onClick={() => setIsolate(null)}
            style={{
              border: 'none', background: 'transparent', color: 'var(--ari-muted)',
              cursor: 'pointer', ...mono, fontSize: fs(8.8), padding: 0,
            }}
          >reset</button>
        )}
      >
        {visible.length === 0 ? (
          <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '7px 0' }}>
            no claim is typed {isolate}
          </div>
        ) : visible.map(item => (
          <ClaimRow key={item.index} claim={item.claim} index={item.index} prefix={prefix} />
        ))}
      </Band>

      {failures.length > 0 && (
        <Band icon="failure" label="failure modes" count={failures.length} tone="warn">
          {failures.map((failure, index) => {
            const anchors = [failure.anchor, ...(failure.anchors ?? [])]
              .filter((value): value is string => typeof value === 'string' && value.length > 0)
            return (
              <TextRow
                key={index}
                icon="failure"
                tone="warn"
                title={failure.text}
                footer={anchors.length > 0
                  ? <span style={{ display: 'inline-flex', gap: 5, flexWrap: 'wrap' }}>
                      {anchors.map(anchor => <Anchor key={anchor} anchor={anchor} />)}
                    </span>
                  : undefined}
              />
            )
          })}
        </Band>
      )}

      {invariants.length > 0 && (
        <Band icon="invariant" label="invariants" count={invariants.length} tone="ok">
          {invariants.map((invariant, index) => {
            const anchors = [invariant.anchor, ...(invariant.anchors ?? [])]
              .filter((value): value is string => typeof value === 'string' && value.length > 0)
            return (
              <TextRow
                key={index}
                icon="invariant"
                tone="ok"
                title={invariant.text}
                meta={(
                  <span style={{ display: 'inline-flex', gap: 5, flexWrap: 'wrap', alignItems: 'center' }}>
                    <Chip title="where this invariant comes from">{invariant.source ?? 'code'}</Chip>
                    {anchors.map(anchor => <Anchor key={anchor} anchor={anchor} />)}
                  </span>
                )}
              />
            )
          })}
        </Band>
      )}

      {state.length > 0 && (
        <Band icon="state" label="state" count={state.length}>
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', paddingTop: 5 }}>
            {state.map(item => <Chip key={item.key} title={`${item.key}: ${item.value}`}>{item.key} · {item.value}</Chip>)}
          </div>
        </Band>
      )}

      {dependencies.length > 0 && (
        <Band icon="edge" label="depends on" count={dependencies.length}>
          {dependencies.map(id => {
            const target = byId.get(id)
            return (
              <div key={id} style={{ display: 'flex', gap: 7, alignItems: 'baseline', padding: '4px 0', borderTop: '1px solid var(--ari-line)' }}>
                <Icon name="edge" size={10} color="var(--ari-muted)" />
                <span style={{ fontSize: fs(11.2), color: 'var(--ari-body)', ...clamp(1), minWidth: 0 }}>
                  {target?.title ?? id}
                </span>
                <span style={{ marginLeft: 'auto', flex: 'none' }}>
                  {target === undefined
                    ? <span style={{ ...mono, fontSize: fs(9), color: 'var(--ari-medium)' }}>{id} · not in this model</span>
                    : <NodeLink id={id} onOpen={onSelect} />}
                </span>
              </div>
            )
          })}
        </Band>
      )}

      {nodeSurfaces.length > 0 && (
        <Band icon="surface" label="user-facing text it describes" count={nodeSurfaces.length}>
          {nodeSurfaces.map(surface => (
            <SurfaceCard key={surface.id} surface={surface} prefix={prefix} state={surfaceState?.[surface.id]} />
          ))}
        </Band>
      )}

      {files.length > 0 && (
        <details style={{ marginTop: 16 }}>
          <summary style={{ cursor: 'pointer', ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)' }}>
            files · {files.length}
          </summary>
          {files.map((entry, index) => {
            const note = scopeNote(entry)
            const path = shortenPath(scopePath(entry), prefix)
            return (
              <div key={`${path}-${index}`} style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', marginTop: 3, ...clamp(1) }}>
                {path}{note ? ` — ${note}` : ''}
              </div>
            )
          })}
        </details>
      )}

      {(previous !== null || next !== null) && (
        <div style={{ display: 'flex', gap: 8, marginTop: 20, borderTop: '1px solid var(--ari-line)', paddingTop: 6 }}>
          {previous !== null && (
            <StepButton direction="previous" entry={previous} onSelect={onSelect} />
          )}
          {next !== null && (
            <span style={{ marginLeft: 'auto' }}><StepButton direction="next" entry={next} onSelect={onSelect} /></span>
          )}
        </div>
      )}
    </div>
  )
}

function StepButton({ direction, entry, onSelect }: {
  direction: 'previous' | 'next'
  entry: MapEntry
  onSelect: (id: string) => void
}) {
  return (
    <button
      onClick={() => onSelect(entry.node.id)}
      title={entry.node.id}
      style={{
        border: 'none', background: 'transparent', padding: 0, cursor: 'pointer',
        textAlign: direction === 'previous' ? 'left' : 'right', maxWidth: '46%',
      }}
    >
      <span style={{ ...mono, fontSize: fs(8.8), color: 'var(--ari-muted)', display: 'block' }}>
        {direction === 'previous' ? '← previous' : 'next →'}
      </span>
      <span style={{ fontSize: fs(10.6), color: 'var(--ari-body)', ...clamp(1) }}>
        {entry.node.title}
      </span>
    </button>
  )
}

/**
 * Behavior is a map (rail) plus one node (detail), not an accordion. The detail
 * reads top to bottom as a typed claim spine, and the footer steps through the
 * same order the rail displays.
 */
export function BehaviorTab({ model, prefix, stale, pending, surfaceState, initialQuery, initialNode }: {
  model: Model
  prefix?: string | undefined
  stale?: Record<string, string[]> | undefined
  pending?: Record<string, string[]> | undefined
  surfaceState?: Record<string, SurfaceHealth> | undefined
  initialQuery?: string | undefined
  /** Kept for render fixtures; the pipeline no longer expands in place. */
  initialOpen?: string[] | undefined
  initialNode?: string | null | undefined
  showDecisions?: boolean | undefined
}) {
  const entries = useMemo(() => walkMap(model), [model])
  const [query, setQuery] = useState(initialQuery ?? '')
  const [selected, setSelected] = useState<string | null>(() => {
    if (initialNode !== null && initialNode !== undefined && initialNode.length > 0) return initialNode
    if (typeof localStorage !== 'undefined') {
      try {
        const stored = localStorage.getItem('ariadne.behavior.node')
        if (stored !== null && stored.length > 0 && model.nodes?.some(node => node.id === stored) === true) return stored
      } catch {
        /* a host without storage falls back to the first painted flow */
      }
    }
    const first = entries.find(entry => entry.node.level !== 'component') ?? entries[0]
    return first?.node.id ?? null
  })

  useEffect(() => {
    if (initialNode !== null && initialNode !== undefined && initialNode.length > 0) setSelected(initialNode)
  }, [initialNode])

  useEffect(() => {
    if (selected === null) return
    try {
      localStorage.setItem('ariadne.behavior.node', selected)
    } catch {
      /* a host without storage still works */
    }
  }, [selected])

  const entry = entries.find(item => item.node.id === selected) ?? entries[0]
  const select = (id: string) => setSelected(id)

  return (
    <div style={{ paddingTop: 4, display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <Split
        listAria="Behavior map"
        count={entries.length}
        storageKey="behavior"
        railWidth={236}
        resetKey={entry?.node.id}
        bar={() => <BehaviorBar entry={entry} />}
        rail={(
          <MapRail
            model={model}
            entries={entries}
            query={query}
            onQuery={setQuery}
            selected={entry?.node.id ?? null}
            onSelect={select}
            stale={stale}
            pending={pending}
          />
        )}
        detail={(wide) => entry === undefined ? (
          <div style={{ ...mono, fontSize: fs(9.6), color: 'var(--ari-muted)', padding: '16px 0' }}>
            No behavior node is painted in this model.
          </div>
        ) : (
          <div key={entry.node.id} style={{ paddingTop: wide ? 6 : 2 }}>
            <NodeDetail
              entry={entry}
              entries={entries}
              model={model}
              prefix={prefix}
              surfaceState={surfaceState}
              stale={stale?.[entry.node.id]}
              pending={pending?.[entry.node.id]}
              wide={wide}
              onSelect={select}
            />
          </div>
        )}
      />
    </div>
  )
}

function DecisionLead({ decision, nodeTitle, domainTitle }: {
  decision: Decision
  nodeTitle: (id: string) => string
  domainTitle: (id: string) => string
}) {
  const nodes = decision.nodes ?? []
  const blocked = nodes.length > 0
    ? `blocks ${nodes.map(id => nodeTitle(id)).join(' · ')}`
    : undefined
  const meta = [
    decision.id,
    decision.domain !== undefined ? domainTitle(decision.domain) : undefined,
    decision.source ?? 'agent',
    decision.date,
  ].filter(value => value !== undefined && value !== '').join(' · ')
  return (
    <Lead
      kicker="Awaiting an answer"
      title={decision.text}
      {...(blocked === undefined ? {} : { sub: blocked })}
      copyText={[`${decision.id}: ${decision.text}`, nodes.join(', '),
        'Ask the owner. Record only their answer as decided with source owner in system/decisions.yaml.',
      ].filter(Boolean).join('\n')}
      copyLabel="Copy question"
    >
      <div style={{ ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 6 }}>{meta}</div>
    </Lead>
  )
}

function RegisterRow({ decision, nodeTitle, onOpenBehavior }: {
  decision: Decision
  nodeTitle: (id: string) => string
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  const [open, setOpen] = useState(false)
  const superseded = decision.status === 'superseded'
  const nodes = decision.nodes ?? []
  const meta = [
    decision.source ?? 'agent',
    decision.date,
    nodes.length > 0 ? `${nodes.length} node${nodes.length === 1 ? '' : 's'}` : undefined,
    superseded ? 'superseded' : undefined,
  ].filter(value => value !== undefined && value !== '').join(' · ')
  return (
    <div style={{
      display: 'grid', gridTemplateColumns: '36px minmax(0, 1fr)', gap: 8,
      borderTop: '1px solid var(--ari-line)', padding: '7px 0', opacity: superseded ? 0.65 : 1,
    }}>
      <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-num)', lineHeight: 1.6 }}>{decision.id}</span>
      <div style={{ minWidth: 0 }}>
        <button
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          style={{
            width: '100%', border: 'none', background: 'transparent', padding: 0, textAlign: 'left',
            cursor: 'pointer', color: 'inherit', font: 'inherit',
          }}
        >
          <span style={{
            display: 'block', fontSize: fs(11.6), lineHeight: 1.55,
            color: superseded ? 'var(--ari-muted)' : 'var(--ari-body)', ...(open ? {} : clamp(2)),
          }}>{decision.text}</span>
          <span style={{ display: 'block', ...mono, fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 2 }}>{meta}</span>
        </button>
        {open && decision.rationale !== undefined && decision.rationale.length > 0 && (
          <blockquote style={{
            margin: '6px 0 0', padding: '1px 0 1px 9px', borderLeft: '2px solid var(--ari-line)',
            fontSize: fs(10.8), lineHeight: 1.6, color: 'var(--ari-dim)',
          }}>{decision.rationale}</blockquote>
        )}
        {open && nodes.length > 0 && (
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 5 }}>
            {nodes.map(id => (
              <NodeLink key={id} id={id} label={nodeTitle(id)} onOpen={onOpenBehavior} />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/**
 * Decisions are a register: at most three open questions are the tier-1
 * surfaces, then rulings grouped by domain. There is no "original question";
 * `text` is the ruling and `rationale` is the owner's words.
 */
export function DecisionsTab({ model, initialQuery, onOpenBehavior }: {
  model: Model
  initialQuery?: string | undefined
  onOpenBehavior?: ((id: string) => void) | undefined
}) {
  const [query, setQuery] = useState(initialQuery ?? '')
  const [showAllOpen, setShowAllOpen] = useState(false)
  const decisions = model.decisions ?? []
  const register = useMemo(() => decisionRegister(decisions), [decisions])
  const byId = useMemo(() => new Map((model.nodes ?? []).map(node => [node.id, node])), [model])
  const nodeTitle = (id: string) => byId.get(id)?.title ?? id
  const domainTitle = (id: string) => (model.domains ?? []).find(domain => domain.id === id)?.title ?? id
  const searching = query.trim().length > 0
  const matches = useMemo(() => decisions.filter(decision => decisionMatches(decision, query)), [decisions, query])
  const declared = (model.domains ?? []).map(domain => domain.id)

  const groupOrder = (id: string) => {
    const index = declared.indexOf(id)
    if (index >= 0) return index
    return id === '' ? 1000 : 500
  }
  const groups = [...register.decided].sort((a, b) => groupOrder(a.domain) - groupOrder(b.domain))
  const open = register.open
  // Three questions at most are tier-1; the rest stay behind one toggle.
  const visibleOpen = open.slice(0, 3)
  const hiddenOpen = Math.max(0, open.length - 3)

  return (
    <div style={{ paddingTop: 4 }}>
      <input
        value={query}
        onChange={event => setQuery(event.target.value)}
        onKeyDown={event => { if (event.key === 'Escape') setQuery('') }}
        placeholder="search decisions"
        aria-label="Search decisions"
        style={{
          width: '100%', boxSizing: 'border-box', padding: '7px 9px', marginTop: 6,
          background: 'var(--ari-panel)', border: '1px solid var(--ari-line)', borderRadius: 7,
          color: 'var(--ari-title)', fontSize: fs(11.4), outline: 'none',
        }}
      />

      {decisions.length === 0 ? (
        <div style={{ padding: '16px 2px', ...mono, fontSize: fs(9.6), color: 'var(--ari-muted)' }}>
          No decisions recorded.
        </div>
      ) : searching ? (
        <Band icon="decision" label="decisions" count={matches.length}>
          {matches.length === 0 ? (
            <div style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', padding: '7px 0' }}>Nothing matches.</div>
          ) : matches.map(decision => (
            <RegisterRow key={decision.id} decision={decision} nodeTitle={nodeTitle} onOpenBehavior={onOpenBehavior} />
          ))}
        </Band>
      ) : (
        <>
          {visibleOpen.map(decision => (
            <DecisionLead key={decision.id} decision={decision} nodeTitle={nodeTitle} domainTitle={domainTitle} />
          ))}
          {hiddenOpen > 0 && (
            <div style={{ marginTop: 18 }}>
              <BandLead
                icon="question"
                label="more open questions"
                count={hiddenOpen}
                action={(
                  <button
                    onClick={() => setShowAllOpen(!showAllOpen)}
                    style={{
                      border: 'none', background: 'transparent', color: 'var(--ari-muted)',
                      cursor: 'pointer', ...mono, fontSize: fs(8.8), padding: 0,
                    }}
                  >{showAllOpen ? 'show fewer' : `show ${hiddenOpen} more`}</button>
                )}
              />
              {showAllOpen && open.slice(3).map(decision => (
                <RegisterRow key={decision.id} decision={decision} nodeTitle={nodeTitle} onOpenBehavior={onOpenBehavior} />
              ))}
            </div>
          )}

          {groups.map(group => (
            <Band
              key={group.domain === '' ? '__unassigned' : group.domain}
              icon="decision"
              label={group.domain === '' ? 'unassigned' : domainTitle(group.domain)}
              count={group.decisions.length}
            >
              {group.decisions.map(decision => (
                <RegisterRow key={decision.id} decision={decision} nodeTitle={nodeTitle} onOpenBehavior={onOpenBehavior} />
              ))}
            </Band>
          ))}

          {register.superseded.length > 0 && (
            <Band icon="archive" label="superseded" count={register.superseded.length}>
              {register.superseded.map(decision => (
                <RegisterRow key={decision.id} decision={decision} nodeTitle={nodeTitle} onOpenBehavior={onOpenBehavior} />
              ))}
            </Band>
          )}

          {groups.length === 0 && register.superseded.length === 0 && (
            <div style={{ padding: '16px 2px', ...mono, fontSize: fs(9.6), color: 'var(--ari-muted)' }}>
              No decided decisions.
            </div>
          )}
        </>
      )}
    </div>
  )
}
