import React, { useCallback, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { CopyButton, ExcerptContext, SessionContext } from './bits.tsx'
import { ChangesTab, TasksTab } from './changes.tsx'
import { FindingsTab } from './findings.tsx'
import { BehaviorTab, DecisionsTab } from './layout.tsx'
import { activeFinding, currentModel, deriveChangesView } from './state.ts'
import type { AnchorExcerpt, Health, Impact, Model } from './state.ts'

interface SnapshotData {
  runtime?: string
  mode: 'worktree' | 'report'
  demo?: boolean
  revision: string
  captured_at: string
  refresh_command: string
  selected_report?: string | null
  model: Model
  health: Health | null
  changes: Impact
  task_changes?: Impact | null
  excerpts: Record<string, AnchorExcerpt>
}

const TOKENS: Record<string, string> = {
  '--ari-bg': '#ffffff',
  '--ari-panel': '#f6f7f9',
  '--ari-line': '#e6e8ec',
  '--ari-title': '#0f172a',
  '--ari-body': '#2f3a4a',
  '--ari-dim': '#54606f',
  '--ari-muted': '#75808f',
  '--ari-num': '#a7b0bd',
  '--ari-ok': '#15803d',
  '--ari-medium': '#b45309',
  '--ari-high': '#be123c',
  '--ari-low': '#1d4ed8',
  '--ari-d0': '#2563eb',
  '--ari-d1': '#6d5ae6',
  '--ari-d2': '#1d4ed8',
  '--ari-d3': '#2563eb',
  '--ari-d4': '#6d5ae6',
  '--ari-d5': '#1d4ed8',
}

type Tab = 'changes' | 'tasks' | 'behavior' | 'decisions' | 'findings'
const TABS: Tab[] = ['changes', 'tasks', 'behavior', 'decisions', 'findings']

function StandaloneApp({ snapshot }: { snapshot: SnapshotData }) {
  const [tab, setTab] = useState<Tab>(snapshot.mode === 'report' ? 'tasks' : 'changes')
  const [scale, setScale] = useState(1.05)
  const [requestedNode, setRequestedNode] = useState<string | null>(null)
  const [outsideReport, setOutsideReport] = useState<string | null>(null)

  const model = useMemo(() => currentModel(snapshot.model), [snapshot.model])
  const health = snapshot.health
  const reports = model.reports ?? []
  const embeddedReportId = snapshot.selected_report ?? snapshot.task_changes?.report ?? model.report?.id ?? null
  const activeReport = reports.find(r => r.id === embeddedReportId) ?? model.report ?? null

  const changesView = useMemo(
    () => deriveChangesView({
      sessionId: 'standalone',
      data: snapshot.changes,
      scope: snapshot.mode === 'report' ? 'task' : 'worktree',
      health,
    }),
    [snapshot.changes, snapshot.mode, health],
  )
  const taskImpact = snapshot.task_changes ?? (snapshot.mode === 'report' ? snapshot.changes : null)
  const taskView = useMemo(
    () => deriveChangesView({
      sessionId: 'standalone',
      data: taskImpact,
      scope: 'task',
      health,
    }),
    [taskImpact, health],
  )

  const openBehavior = useCallback((id: string) => {
    setRequestedNode(id)
    setTab('behavior')
  }, [])

  const selectReport = useCallback((id: string | null) => {
    if (id && id !== embeddedReportId) {
      setOutsideReport(id)
    } else {
      setOutsideReport(null)
    }
    setTab('tasks')
  }, [embeddedReportId])

  const openFindings = (model.findings ?? []).filter(activeFinding).length
  const openDecisions = (model.decisions ?? []).filter(d => d.status === 'open').length
  const noop = useCallback(() => {}, [])

  const tabLabel = (t: Tab): string => {
    if (t === 'changes') return 'Changes'
    if (t === 'tasks') return 'Tasks'
    if (t === 'behavior') return 'Behavior'
    if (t === 'decisions') return openDecisions > 0 ? `Decisions ${openDecisions}` : 'Decisions'
    return openFindings > 0 ? `Findings ${openFindings}` : 'Findings'
  }

  return (
    <SessionContext.Provider value={undefined}>
      <ExcerptContext.Provider value={snapshot.excerpts ?? {}}>
        <div style={{
          ...TOKENS as React.CSSProperties,
          ['--ari-scale' as string]: String(scale),
          background: 'var(--ari-bg)',
          color: 'var(--ari-body)',
          fontFamily: 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
          minHeight: '100vh',
          maxWidth: 960,
          margin: '0 auto',
          display: 'flex',
          flexDirection: 'column',
        }}>
          <header style={{
            padding: '10px 14px',
            borderBottom: '1px solid var(--ari-line)',
            background: 'var(--ari-panel)',
            display: 'flex',
            flexWrap: 'wrap',
            gap: '8px 14px',
            alignItems: 'center',
            fontSize: 12,
          }}>
            <strong style={{ color: 'var(--ari-title)', fontSize: 14 }}>
              Ariadne{snapshot.demo ? ' · Demo' : ''}
            </strong>
            <span style={{ color: 'var(--ari-dim)' }}>
              Revision: <code>{snapshot.revision}</code>
            </span>
            <span style={{ color: 'var(--ari-dim)' }}>
              Captured: <code>{snapshot.captured_at}</code>
            </span>
            <span style={{ color: 'var(--ari-muted)' }}>Read-only offline snapshot</span>
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
              <code style={{ fontSize: 11, color: 'var(--ari-dim)' }}>{snapshot.refresh_command}</code>
              <CopyButton label="Copy refresh" text={snapshot.refresh_command} />
              <button type="button" onClick={() => setScale(s => Math.max(0.85, +(s - 0.1).toFixed(2)))}
                style={{ border: '1px solid var(--ari-line)', background: '#fff', borderRadius: 4, padding: '2px 6px', cursor: 'pointer' }}>
                A−
              </button>
              <button type="button" onClick={() => setScale(s => Math.min(1.4, +(s + 0.1).toFixed(2)))}
                style={{ border: '1px solid var(--ari-line)', background: '#fff', borderRadius: 4, padding: '2px 6px', cursor: 'pointer' }}>
                A+
              </button>
            </div>
          </header>

          {snapshot.demo && (
            <div style={{
              padding: '8px 14px',
              background: '#eff6ff',
              borderBottom: '1px solid #bfdbfe',
              color: '#1e3a8a',
              fontSize: 12.5,
              lineHeight: 1.5,
            }}>
              <strong>Fictional reading-app demo.</strong> Links in <strong>Changes</strong> were discovered by Ariadne from the demo repository; answers in <strong>Tasks</strong> are a written example outcome. Copying a check never runs an agent.
            </div>
          )}

          <nav aria-label="Ariadne sections" style={{
            display: 'flex',
            gap: 4,
            padding: '8px 14px 0',
            borderBottom: '1px solid var(--ari-line)',
            flexWrap: 'wrap',
          }}>
            {TABS.map(t => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                aria-current={tab === t ? 'page' : undefined}
                style={{
                  border: 'none',
                  borderBottom: tab === t ? '2px solid var(--ari-d0)' : '2px solid transparent',
                  background: 'transparent',
                  color: tab === t ? 'var(--ari-title)' : 'var(--ari-dim)',
                  fontWeight: tab === t ? 600 : 400,
                  padding: '6px 10px',
                  cursor: 'pointer',
                  fontSize: 13,
                }}
              >
                {tabLabel(t)}
              </button>
            ))}
          </nav>

          {outsideReport && (
            <div role="status" style={{
              margin: '10px 14px 0',
              padding: '8px 10px',
              border: '1px solid var(--ari-medium)',
              borderRadius: 6,
              background: '#fffbeb',
              fontSize: 12.5,
              display: 'flex',
              flexWrap: 'wrap',
              gap: 8,
              alignItems: 'center',
            }}>
              <span>
                Report <strong>{outsideReport}</strong> is outside this snapshot. Open it with:
                {' '}<code>{`ariadne --repo . snapshot --report ${outsideReport}`}</code>
              </span>
              <CopyButton label="Copy command" text={`ariadne --repo . snapshot --report ${outsideReport}`} />
            </div>
          )}

          <main style={{ flex: 1, padding: '8px 14px 24px' }}>
            {tab === 'changes' && (
              <ChangesTab
                changes={snapshot.changes}
                view={changesView}
                health={health}
                report={activeReport}
                nodes={model.nodes}
                domains={model.domains}
                decisions={model.decisions}
                prefix={model.path_prefix}
                onRetry={noop}
                onOpenBehavior={openBehavior}
                onOpenTask={() => setTab('tasks')}
              />
            )}
            {tab === 'tasks' && (
              <>
                {snapshot.demo && (
                  <div style={{
                    margin: '6px 0 10px',
                    padding: '8px 10px',
                    border: '1px solid var(--ari-line)',
                    borderRadius: 6,
                    background: 'var(--ari-panel)',
                    fontSize: 12.5,
                    lineHeight: 1.5,
                  }}>
                    <strong>Example outcome.</strong> In this written example, the owner confirmed 30 days, the agent updated Settings, and a check on a phone is still pending.
                  </div>
                )}
                <TasksTab
                  changes={taskImpact}
                  view={taskView}
                  health={health}
                  report={activeReport}
                  selection={model.report_selection}
                  nodes={snapshot.model.nodes}
                  reports={reports}
                  selectedReport={embeddedReportId}
                  currentReportId={activeReport?.id ?? null}
                  prefix={model.path_prefix}
                  onReport={selectReport}
                  onRetry={noop}
                  onOpenBehavior={openBehavior}
                />
              </>
            )}
            {tab === 'behavior' && (
              <BehaviorTab
                model={model}
                prefix={model.path_prefix}
                stale={health?.stale ?? {}}
                pending={health?.pending ?? {}}
                surfaceState={health?.surface_state}
                initialNode={requestedNode}
                showDecisions={false}
              />
            )}
            {tab === 'decisions' && <DecisionsTab model={model} onOpenBehavior={openBehavior} />}
            {tab === 'findings' && <FindingsTab model={model} onReport={id => selectReport(id)} />}
          </main>
        </div>
      </ExcerptContext.Provider>
    </SessionContext.Provider>
  )
}

const rootEl = document.getElementById('ariadne-root')
const dataEl = document.getElementById('ariadne-snapshot')
if (rootEl && dataEl?.textContent) {
  const snapshot = JSON.parse(dataEl.textContent) as SnapshotData
  createRoot(rootEl).render(<StandaloneApp snapshot={snapshot} />)
}
