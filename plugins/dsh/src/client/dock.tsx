import React, { useCallback, useEffect, useRef, useState } from 'react'
import type { PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import { SessionContext, clamp } from './bits.tsx'
import { DecisionsTab, BehaviorTab } from './layout.tsx'
import { FindingsTab } from './findings.tsx'
import { ChangesTab, TasksTab } from './changes.tsx'
import type { DispositionInput } from './changes.tsx'
import { activeFinding, currentModel, deriveChangesView, staleBehaviorIds } from './state.ts'
import type { ApiFailure, FetchState, Health, Impact, Model, Scope } from './state.ts'

const fs = (n: number) => `calc(${n}px * var(--ari-scale, 1))`

class Boundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  override state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  override render() {
    if (this.state.error) {
      return (
        <pre style={{ margin: 12, padding: 10, fontSize: 10.5, whiteSpace: 'pre-wrap', color: 'var(--ari-high)', background: 'var(--ari-panel)', border: '1px solid var(--ari-line)', borderRadius: 6 }}>
          {String(this.state.error.stack ?? this.state.error.message)}
        </pre>
      )
    }
    return this.props.children
  }
}

const TOKENS: Record<string, string> = {
  '--ari-bg': 'var(--dsw-alias-bg-base, #ffffff)',
  '--ari-panel': 'var(--dsw-alias-bg-layer-1, #f6f7f9)',
  '--ari-line': 'var(--dsw-alias-border-l1, #e6e8ec)',
  '--ari-title': 'var(--dsw-alias-label-primary, #0f172a)',
  '--ari-body': 'var(--dsw-alias-label-secondary, #2f3a4a)',
  '--ari-dim': 'var(--dsw-alias-label-tertiary, #54606f)',
  '--ari-muted': 'var(--dsw-alias-label-caption, #75808f)',
  '--ari-num': 'var(--dsw-alias-label-dimmed, #a7b0bd)',
  '--ari-ok': 'var(--dsw-static-green-500, #15803d)',
  '--ari-medium': 'var(--dsw-static-amber-500, #b45309)',
  '--ari-high': 'var(--dsw-static-red-500, #be123c)',
  '--ari-low': 'var(--dsw-static-blue-500, #1d4ed8)',
  '--ari-d0': 'var(--dsw-alias-brand-primary, #2563eb)',
  '--ari-d1': 'var(--dsw-static-deepseek-500, #6d5ae6)',
  '--ari-d2': 'var(--dsw-static-blue-500, #1d4ed8)',
  '--ari-d3': 'var(--dsw-alias-brand-primary, #2563eb)',
  '--ari-d4': 'var(--dsw-static-deepseek-500, #6d5ae6)',
  '--ari-d5': 'var(--dsw-static-blue-500, #1d4ed8)',
}

type Poll<T> = FetchState<T> & { reload: () => void; replace: (data: T) => void }

/**
 * One poll per resource. Every run owns an AbortController and a generation
 * number: a response from an older session or scope can never overwrite a
 * newer one, and an interval tick never stacks on an in-flight request.
 */
function usePoll<T = unknown>(url: string | null, everyMs: number): Poll<T> {
  const [state, setState] = useState<FetchState<T>>({
    data: null, error: null, loaded: false, loading: url !== null,
  })
  const [nonce, setNonce] = useState(0)
  const urlRef = useRef<string | null>(url)
  const generation = useRef(0)
  const reload = useCallback(() => setNonce(value => value + 1), [])
  const replace = useCallback((data: T) => {
    setState({ data, error: null, loaded: true, loading: false })
  }, [])

  useEffect(() => {
    generation.current += 1
    const mine = generation.current
    if (urlRef.current !== url) {
      urlRef.current = url
      setState({ data: null, error: null, loaded: url === null, loading: url !== null })
    }
    if (url === null) return

    const controller = new AbortController()
    let cancelled = false
    let running = false

    const load = async () => {
      if (running || cancelled) return
      running = true
      try {
        const response = await fetch(url, {
          cache: 'no-store',
          credentials: 'same-origin',
          signal: controller.signal,
        })
        const body = await response.json().catch(() => null)
        if (cancelled || mine !== generation.current) return
        if (!response.ok) {
          const failure: ApiFailure = {
            message: (body as { message?: string } | null)?.message ?? `HTTP ${response.status}`,
            status: response.status,
            code: (body as { error?: string } | null)?.error,
            repo: (body as { repo?: string } | null)?.repo,
          }
          setState(previous => ({ data: previous.data, error: failure, loaded: true, loading: false }))
          return
        }
        if (body === null) {
          setState(previous => ({
            data: previous.data,
            error: { message: 'the server answered 200 with a non-JSON body', status: response.status },
            loaded: true,
            loading: false,
          }))
          return
        }
        setState({ data: body as T, error: null, loaded: true, loading: false })
      } catch (cause) {
        if (cancelled || controller.signal.aborted || mine !== generation.current) return
        setState(previous => ({
          data: previous.data,
          error: { message: cause instanceof Error ? cause.message : String(cause) },
          loaded: true,
          loading: false,
        }))
      } finally {
        running = false
      }
    }

    void load()
    const timer = setInterval(() => { void load() }, everyMs)
    return () => {
      cancelled = true
      controller.abort()
      clearInterval(timer)
    }
  }, [url, everyMs, nonce])

  return { ...state, reload, replace }
}

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div style={{ padding: '18px 2px', maxWidth: 460 }}>
      <div style={{ fontSize: fs(13.5), fontWeight: 600, color: 'var(--ari-title)' }}>{title}</div>
      <div style={{ fontSize: fs(11.4), color: 'var(--ari-body)', marginTop: 6, lineHeight: 1.6 }}>
        {children}
      </div>
    </div>
  )
}

function Code({ children }: { children: React.ReactNode }) {
  return <code style={{ fontFamily: 'var(--dsh-font-family-code, ui-monospace, monospace)', fontSize: '0.95em' }}>{children}</code>
}

function RepoPath({ path }: { path: string }) {
  return (
    <p style={{
      margin: '7px 0 0', fontFamily: 'var(--dsh-font-family-code, ui-monospace, monospace)',
      fontSize: fs(10.2), color: 'var(--ari-muted)', wordBreak: 'break-all',
    }}>{path}</p>
  )
}

type Tab = 'changes' | 'tasks' | 'behavior' | 'decisions' | 'findings'
const TABS: Tab[] = ['changes', 'tasks', 'behavior', 'decisions', 'findings']

export function AriadneBody({ sessionId }: PropsRuntime<'sidebar.right.pane.tab'>) {
  const [tab, setTab] = useState<Tab>('changes')
  const [scale, setScale] = useState(() => Number(localStorage.getItem('ariadne.scale')) || 1.1)

  useEffect(() => { localStorage.setItem('ariadne.scale', String(scale)) }, [scale])

  const [requestedReport, setRequestedReport] = useState<string | null>(null)
  // Cross-tab navigation: Changes and Tasks can open the map on one behavior.
  const [requestedNode, setRequestedNode] = useState<string | null>(null)
  const openBehavior = useCallback((id: string) => {
    setRequestedNode(id)
    setTab('behavior')
  }, [])
  const session = sessionId === undefined ? null : `session=${encodeURIComponent(sessionId)}`
  const modelState = usePoll<Model>(session === null ? null : `/ariadne/model.json?${session}`, 20_000)
  const model: Model | null = React.useMemo(() => modelState.data && currentModel(modelState.data), [modelState.data])
  const healthState = usePoll<Health>(model !== null && session !== null ? `/ariadne/health.json?${session}` : null, 30_000)
  // A report is an explicit selection (OD-04), not an inference. The pane falls
  // back to the runtime's choice only until the developer picks one.
  const reports = model?.reports ?? []
  const selectedReport = requestedReport !== null && reports.some(report => report.id === requestedReport)
    ? requestedReport
    : model?.report?.id ?? null
  const report = reports.find(item => item.id === selectedReport) ?? model?.report ?? null
  // The current task stays pinned to the runtime's worktree selection; picking
  // an older report in Tasks must not rewrite what Changes calls current.
  const currentReport = model?.report ?? null
  const openCurrentTask = useCallback(() => {
    if (currentReport !== null) setRequestedReport(currentReport.id)
    setTab('tasks')
  }, [currentReport])
  // Changes is the uncommitted tree; Tasks is the selected report's locked
  // range. Only the active tab polls its own view.
  const scope: Scope = tab === 'tasks' ? 'task' : 'worktree'
  const activeChangesTab = tab === 'changes' || tab === 'tasks'
  const reportParam = tab === 'tasks' && selectedReport !== null
    ? `&report=${encodeURIComponent(selectedReport)}`
    : ''
  const changesState = usePoll<Impact>(
    activeChangesTab && model !== null && session !== null
      ? `/ariadne/changes.json?scope=${scope}${reportParam}&${session}`
      : null,
    3_000,
  )

  const submitDisposition = useCallback(async (input: DispositionInput): Promise<void> => {
    if (session === null) throw new Error('Ariadne needs a session to write a report.')
    if (selectedReport === null) throw new Error('Select a task report before recording a disposition.')
    const items = input.items ?? (input.item !== undefined && input.item.length > 0 ? [input.item] : [])
    if (items.length === 0) throw new Error('No review item was supplied.')
    const response = await fetch(`/ariadne/disposition.json?${session}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        report: selectedReport,
        scope: 'task',
        ...(input.items !== undefined ? { items: input.items } : { item: input.item }),
        status: input.status,
        note: input.note ?? '',
        clear: input.clear === true,
      }),
    })
    const body = await response.json().catch(() => null) as (Impact & { message?: string }) | null
    if (!response.ok) {
      throw new Error(body?.message ?? `the disposition request failed with HTTP ${response.status}`)
    }
    if (body !== null) changesState.replace(body)
    changesState.reload()
  }, [session, selectedReport, changesState.replace, changesState.reload])

  const health = healthState.data
  const view = deriveChangesView({
    sessionId,
    error: changesState.error,
    data: changesState.data,
    scope,
    health,
  })
  const modelFindings = (model?.findings ?? []).filter(activeFinding)
  const openDecisionCount = (model?.decisions ?? []).filter(decision => decision.status === 'open').length
  const modelError = modelState.error
  const healthFailed = healthState.error !== null
  const stale = staleBehaviorIds(health)

  const ctl = {
    border: '1px solid var(--ari-line)', background: 'var(--ari-panel)', color: 'var(--ari-dim)',
    borderRadius: 5, cursor: 'pointer', height: 20, fontSize: fs(10), lineHeight: 1,
  } as const

  const statusColor = health === null || health.status === 'ok'
    ? 'var(--ari-ok)'
    : health.status === 'needs-review' ? 'var(--ari-medium)' : 'var(--ari-high)'
  const statusText = health === null
    ? ''
    : health.status === 'ok' ? 'model current'
      : health.status === 'needs-review' ? `${stale.length} need review`
        : `${health.errors.length} model error${health.errors.length === 1 ? '' : 's'}`

  return (
    <SessionContext.Provider value={sessionId}>
    <div style={{
      ...TOKENS,
      '--ari-scale': String(scale),
      display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0,
      background: 'var(--ari-bg)', color: 'var(--ari-body)',
      fontFamily: 'var(--dsh-font-family-text, ui-sans-serif, system-ui)',
      fontSize: 'var(--dsh-content-font-size, 13px)',
      lineHeight: 1.55,
    } as React.CSSProperties}>
      <div style={{ display: 'flex', gap: 5, rowGap: 4, padding: '11px 12px 9px', alignItems: 'center', flexWrap: 'wrap' }}>
        {model === null
          ? <span style={{ fontSize: fs(12.5), fontWeight: 600, color: 'var(--ari-title)' }}>Ariadne</span>
          : TABS.map(kind => (
            <button
              key={kind}
              onClick={() => setTab(kind)}
              style={{
                border: 'none', borderRadius: 6, padding: '4px 8px', cursor: 'pointer', fontSize: fs(12),
                background: tab === kind ? 'var(--ari-panel)' : 'transparent',
                color: tab === kind ? 'var(--ari-title)' : 'var(--ari-muted)',
                fontWeight: tab === kind ? 600 : 400,
              }}
            >{kind === 'changes' ? 'Changes'
              : kind === 'tasks' ? 'Tasks'
                : kind === 'behavior' ? 'Behavior'
                  : kind === 'decisions' ? `Decisions${openDecisionCount ? ` ${openDecisionCount}` : ''}`
                    : `Findings${modelFindings.length ? ` ${modelFindings.length}` : ''}`}</button>
          ))}
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 3, alignItems: 'center' }}>
          <button onClick={() => setScale(value => Math.max(0.9, Math.round((value - 0.1) * 10) / 10))} title="smaller text" style={{ ...ctl, width: 22 }}>A-</button>
          <button onClick={() => setScale(value => Math.min(1.5, Math.round((value + 0.1) * 10) / 10))} title="larger text" style={{ ...ctl, width: 22 }}>A+</button>
        </span>
      </div>

      {model?.repo && (
        <div style={{ padding: '0 12px 6px' }}>
          <div title={model.repo} style={{
            fontSize: fs(9.4), color: 'var(--ari-muted)',
            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}>{model.repo}</div>
          <div style={{ display: 'flex', gap: 8, marginTop: 2, fontSize: fs(9.2), color: 'var(--ari-muted)' }}>
            {statusText && (
              <span title={health?.errors?.slice(0, 3).join('\n') || 'structural verification'} style={{ color: statusColor }}>
                ● {statusText}
              </span>
            )}
            {health !== null && (
              <span title={health.unmodeled.length > 0 ? `${health.unmodeled.length} files under coverage roots have no node` : 'every file under the coverage roots is modeled'}>
                {model?.nodes?.length ?? 0} behaviors · {health.claims} claims
                {' · '}{health.modeled_files}/{health.coverage_files} files modeled
              </span>
            )}
            {health !== null && health.warnings.length > 0 && (
              <span title={health.warnings.slice(0, 6).join('\n')} style={{ color: 'var(--ari-medium)' }}>
                {health.warnings.length} warning{health.warnings.length === 1 ? '' : 's'}
              </span>
            )}
            {healthFailed && <span style={{ color: 'var(--ari-medium)' }}>{health === null ? 'health unavailable' : 'health refresh failed'}</span>}
          </div>
        </div>
      )}

      {modelError !== null && model !== null && (
        <div style={{
          margin: '0 12px 8px', padding: '5px 8px', fontSize: fs(10),
          color: 'var(--ari-medium)', background: 'var(--ari-panel)',
          border: '1px solid var(--ari-line)', borderRadius: 5,
          display: 'flex', gap: 8, alignItems: 'center',
        }}>
          <span style={{ ...clamp(2) }}>model refresh failed: {modelError.message}</span>
          <button onClick={modelState.reload} style={{ ...ctl, marginLeft: 'auto', padding: '2px 7px' }}>retry</button>
        </div>
      )}

      <div style={{
        flex: 1,
        // A split owns its own scrollers; wrapping it in the page scroller would
        // make both sides scroll the pane instead of themselves.
        overflow: tab === 'tasks' || tab === 'behavior' ? 'hidden' : 'auto',
        display: 'flex', flexDirection: 'column',
        padding: '0 12px 16px', minHeight: 0,
      }}>
        <Boundary>
          {sessionId === undefined ? (
            <Empty title="No session">
              Ariadne needs a session to know which workspace to read.
            </Empty>
          ) : modelError?.code === 'no-model' ? (
            <Empty title="No Ariadne model in this workspace">
              <p style={{ margin: 0 }}>
                The pane reads <Code>system/</Code> from the workspace of this session.
              </p>
              {modelError.repo && <RepoPath path={modelError.repo} />}
              <p style={{ margin: '8px 0 0', color: 'var(--ari-muted)' }}>
                Open a session in a repo that already has a model, or ask the agent to
                map this one with the <Code>ariadne</Code> skill.
              </p>
            </Empty>
          ) : modelError?.code === 'no-workspace' ? (
            <Empty title="This session has no workspace">
              <p style={{ margin: 0 }}>Ariadne reads a repository; open a session inside one.</p>
            </Empty>
          ) : modelError !== null && model === null ? (
            <Empty title="Ariadne could not read this workspace">
              <p style={{ margin: 0 }}>{modelError.message}</p>
              {modelError.repo && <RepoPath path={modelError.repo} />}
              <button onClick={modelState.reload} style={{ ...ctl, marginTop: 9, height: 24, padding: '3px 10px' }}>retry</button>
            </Empty>
          ) : model === null ? (
            <Empty title="Reading the model…">
              <p style={{ margin: 0, color: 'var(--ari-muted)' }}>runtime reads <Code>system/</Code></p>
            </Empty>
          ) : (
            <>
              {tab === 'changes' && (
                <ChangesTab
                  changes={changesState.data}
                  view={view}
                  health={health}
                  report={currentReport}
                  nodes={model.nodes}
                  domains={model.domains}
                  decisions={model.decisions}
                  prefix={model.path_prefix}
                  onRetry={changesState.reload}
                  onOpenBehavior={openBehavior}
                  onOpenTask={openCurrentTask}
                />
              )}
              {tab === 'tasks' && (
                <TasksTab
                  changes={changesState.data}
                  view={view}
                  health={health}
                  report={report}
                  selection={model.report_selection}
                  nodes={modelState.data?.nodes}
                  reports={reports}
                  selectedReport={selectedReport}
                  currentReportId={currentReport?.id ?? null}
                  prefix={model.path_prefix}
                  onReport={setRequestedReport}
                  onRetry={changesState.reload}
                  onDisposition={submitDisposition}
                  onOpenBehavior={openBehavior}
                />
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
              {tab === 'findings' && <FindingsTab model={model} onReport={id => {
                setRequestedReport(id)
                setTab('tasks')
              }} />}
            </>
          )}
        </Boundary>
      </div>
    </div>
    </SessionContext.Provider>
  )
}

export function AriadneTitle() {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
        <path d="M4 20c6-2 4-9 9-9s5 5 7 3" strokeLinecap="round" />
        <circle cx="4" cy="20" r="1.6" fill="currentColor" stroke="none" />
      </svg>
      Ariadne
    </span>
  )
}

export function AriadneIcon({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d="M4 20c6-2 4-9 9-9s5 5 7 3" strokeLinecap="round" />
      <circle cx="4" cy="20" r="1.6" fill="currentColor" stroke="none" />
    </svg>
  )
}
