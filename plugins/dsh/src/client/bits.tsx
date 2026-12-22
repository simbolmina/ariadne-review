import { createContext, useCallback, useContext, useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { AnchorExcerpt } from './state.ts'

const fs = (n: number) => `calc(var(--dsh-content-font-size, 14px) * ${(n / 14).toFixed(3)} * var(--ari-scale, 1))`
const mono = { fontFamily: 'var(--dsh-font-family-code, ui-monospace, Menlo, monospace)' } as const

/** The active session, so an anchor can ask the host for its own excerpt. */
export const SessionContext = createContext<string | undefined>(undefined)

/** Embedded anchor excerpts for the offline standalone viewer (disables network fetches). */
export const ExcerptContext = createContext<Record<string, AnchorExcerpt> | null>(null)

const PATHS: Record<string, React.ReactNode> = {
  flow: <><path d="M12 3 3 8l9 5 9-5-9-5Z" /><path d="m3 13 9 5 9-5" /></>,
  component: <><path d="M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Z" /><path d="M4 7.5 12 12l8-4.5M12 12v9" /></>,
  claim: <><circle cx="6" cy="12" r="1.8" /><path d="M10 12h10" /></>,
  invariant: <path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6l7-3Z" />,
  surface: <path d="M4 5h16v11H8l-4 3V5Z" />,
  finding: <><path d="M12 3 2 21h20L12 3Z" /><path d="M12 9v5M12 17h.01" /></>,
  anchor: <><path d="m8 8-4 4 4 4M16 8l4 4-4 4" /></>,
  domain: <><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></>,
  decision: <><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></>,
  question: <><circle cx="12" cy="12" r="9" /><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01" /></>,
  arrow: <><path d="M4 12h15M14 7l5 5-5 5" /></>,
  change: <><path d="M4 7h10M4 17h16" /><circle cx="17" cy="7" r="2" /><circle cx="8" cy="17" r="2" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" /></>,
  moon: <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a7 7 0 1 0 10.5 10.5Z" />,
  // The eight claim kinds.
  trigger: <path d="M13 3 6.5 13H11l-1 8 7.5-10.5H13L14 3Z" />,
  order: <path d="M4 7h12M4 12h12M4 17h7" />,
  guard: <path d="M12 3.2 19 6v6c0 4.1-3 7.2-7 9-4-1.8-7-4.9-7-9V6l7-2.8Z" />,
  state: <><path d="M4 6.6c0-1.5 3.3-2.6 8-2.6s8 1.1 8 2.6-3.3 2.6-8 2.6S4 8.1 4 6.6Z" /><path d="M4 6.6v10.8c0 1.5 3.3 2.6 8 2.6s8-1.1 8-2.6V6.6" /></>,
  effect: <><path d="M10 5.5H6A1.5 1.5 0 0 0 4.5 7v11A1.5 1.5 0 0 0 6 19.5h11A1.5 1.5 0 0 0 18.5 18v-4" /><path d="M14 4h6v6" /><path d="M20 4l-8.5 8.5" /></>,
  rule: <path d="M9.5 3.5 7.5 20.5M16.5 3.5l-2 17M3.5 9h17M3 15h17" />,
  failure: <><path d="M12 3 2.5 21h19L12 3Z" /><path d="M12 9.5v4.5M12 17.5h.01" /></>,
  edge: <><path d="M9.8 14.2 14.2 9.8" /><path d="M11.6 7.6 13 6.2a3.9 3.9 0 0 1 5.5 5.5l-1.4 1.4" /><path d="M12.4 16.4 11 17.8a3.9 3.9 0 0 1-5.5-5.5l1.4-1.4" /></>,
  file: <><path d="M6 3.5h7l5 5v12H6v-17Z" /><path d="M13 3.5v5h5" /></>,
  archive: <><rect x="3.5" y="4.5" width="17" height="4" rx="1" /><path d="M5 8.5v10.5h14V8.5M10 12.5h4" /></>,
  ledger: <path d="M4 5h16M4 10h10M4 15h13M4 20h7" />,
}

export function Icon({ name, size = 12, color = 'currentColor' }: { name: string; size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color}
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
      style={{ flex: 'none', marginTop: 1 }}>
      {PATHS[name] ?? PATHS.claim}
    </svg>
  )
}

async function writeClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    /* fall through to the legacy path */
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    area.style.opacity = '0'
    document.body.appendChild(area)
    try {
      area.select()
      return document.execCommand('copy')
    } finally {
      area.remove()
    }
  } catch {
    return false
  }
}

export function Anchor({ anchor, label, inline = false }: {
  anchor?: string | undefined
  /** Shortened path for an inline citation tail; the raw anchor stays the tooltip. */
  label?: string | undefined
  inline?: boolean | undefined
}) {
  const sessionId = useContext(SessionContext)
  const excerpts = useContext(ExcerptContext)
  const [open, setOpen] = useState(false)
  const loadedFor = useRef<string | null>(null)
  const [result, setResult] = useState<{
    status: 'idle' | 'loading' | 'ok' | 'fail'
    data?: AnchorExcerpt
    error?: string
  }>({ status: 'idle' })

  useEffect(() => {
    if (!open || anchor === undefined) return
    if (excerpts !== null) {
      const embedded = excerpts[anchor]
      setResult({
        status: 'ok',
        data: embedded ?? {
          exists: false,
          error: 'excerpt not included in this offline snapshot',
          path: anchor,
          start: null,
          end: null,
          low: 0,
          high: 0,
          total_lines: 0,
          lines: [],
        },
      })
      return
    }
    const key = `${sessionId ?? ''}\u0000${anchor}`
    if (loadedFor.current === key) return
    loadedFor.current = key
    const query = new URLSearchParams({ anchor })
    if (sessionId !== undefined) query.set('session', sessionId)
    let cancelled = false
    let finished = false
    setResult({ status: 'loading' })
    fetch(`/ariadne/anchor.json?${query.toString()}`, {
      cache: 'no-store',
      credentials: 'same-origin',
    })
      .then(async response => {
        const body = await response.json().catch(() => null) as (AnchorExcerpt & { message?: string }) | null
        if (!response.ok) {
          if (typeof body?.message === 'string' && body.message.length > 0) throw new Error(body.message)
          if (response.status === 404) throw new Error('this host does not serve anchor excerpts; reload the Ariadne plugin')
          throw new Error(`HTTP ${response.status}`)
        }
        if (body === null) throw new Error('the server answered with a non-JSON body')
        finished = true
        if (!cancelled) setResult({ status: 'ok', data: body })
      })
      .catch(cause => {
        finished = true
        if (cancelled) return
        setResult({ status: 'fail', error: cause instanceof Error ? cause.message : String(cause) })
      })
    return () => {
      cancelled = true
      // A closed panel before the answer arrived should retry on reopen; a
      // completed answer stays cached.
      if (!finished) loadedFor.current = null
    }
  }, [open, anchor, sessionId, excerpts])

  if (!anchor) return null

  const data = result.data
  const header = data?.exists
    ? `${data.path}:${data.start ?? 1}${data.end !== null && data.end !== data.start ? `-${data.end}` : ''}`
    : anchor

  return (
    <div style={inline
      ? { display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-start', verticalAlign: '-2px', marginLeft: 5, maxWidth: '100%' }
      : { marginTop: 5 }}>
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        title={anchor}
        style={{
          ...mono,
          fontSize: inline ? fs(9) : fs(10.1), lineHeight: 1.5,
          color: open ? 'var(--ari-title)' : 'var(--ari-muted)',
          background: inline ? 'transparent' : 'var(--ari-panel)',
          border: inline ? 'none' : '1px solid var(--ari-line)', borderRadius: 5,
          padding: inline ? 0 : '2px 6px', cursor: 'pointer', maxWidth: '100%',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          display: 'inline-flex', gap: 4, alignItems: 'center',
          textDecoration: inline ? 'underline' : 'none', textUnderlineOffset: 2,
        }}
      >
        <Icon name="anchor" size={inline ? 9 : 10} />
        {open ? header : (label ?? anchor)}
      </button>

      {open && (
        <div style={{
          border: '1px solid var(--ari-line)', borderRadius: 6, background: 'var(--ari-panel)',
          padding: '7px 8px', marginTop: 4,
          ...(inline ? { minWidth: 240, maxWidth: 360, marginLeft: -12, position: 'relative', zIndex: 10 } : {}),
        }}>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 4 }}>
            <span style={{ ...mono, fontSize: fs(9.4), color: 'var(--ari-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {data?.total_lines ? `${data.path} · ${data.total_lines} lines` : anchor}
            </span>
            <CopyButton text={anchor} label="Copy anchor" />
          </div>

          {result.status === 'loading' && (
            <div style={{ fontSize: fs(10), color: 'var(--ari-muted)' }}>reading lines…</div>
          )}
          {result.status === 'fail' && (
            <div style={{ fontSize: fs(10), color: 'var(--ari-high)' }}>could not read this anchor: {result.error}</div>
          )}
          {result.status === 'ok' && data !== undefined && !data.exists && (
            <div style={{ fontSize: fs(10), color: 'var(--ari-high)' }}>{data.error ?? 'this anchor does not resolve'}</div>
          )}
          {result.status === 'ok' && data !== undefined && data.exists && data.error !== null && (
            <div style={{ fontSize: fs(10), color: 'var(--ari-high)' }}>{data.error}</div>
          )}
          {result.status === 'ok' && data !== undefined && data.exists && data.error === null && (
            <div style={{ overflowX: 'auto' }}>
              {data.lines.map(line => (
                <div key={line.number} style={{
                  display: 'flex', gap: 8, padding: '0 4px',
                  background: line.hit ? 'color-mix(in srgb, var(--ari-medium) 12%, transparent)' : 'transparent',
                  borderRadius: 3,
                }}>
                  <span style={{ ...mono, fontSize: fs(9.4), color: 'var(--ari-num)', minWidth: 30, textAlign: 'right', flex: 'none' }}>
                    {line.number}
                  </span>
                  <span style={{ ...mono, fontSize: fs(10), color: 'var(--ari-body)', whiteSpace: 'pre' }}>
                    {line.text.length > 0 ? line.text : ' '}
                  </span>
                </div>
              ))}
            </div>
          )}
          {result.status === 'ok' && data !== undefined && data.low > 0 && (
            <div style={{ fontSize: fs(9), color: 'var(--ari-muted)', marginTop: 3 }}>
              lines {data.low}-{data.high} of {data.total_lines}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export const clamp = (n: number) => ({
  display: '-webkit-box' as const, WebkitLineClamp: n, WebkitBoxOrient: 'vertical' as const,
  overflow: 'hidden',
})

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const area = useRef<HTMLTextAreaElement>(null)
  const copy = async () => {
    const ok = await writeClipboard(text)
    setCopied(ok)
    if (ok) {
      setTimeout(() => setCopied(false), 1600)
    } else if (dialog.current && area.current) {
      area.current.value = text
      dialog.current.showModal()
      area.current.select()
    }
  }
  return (
    <>
      <button type="button" onClick={copy} aria-live="polite" style={{
        border: '1px solid var(--ari-line)', background: 'var(--ari-panel)',
        color: copied ? 'var(--ari-ok)' : 'var(--ari-dim)', marginLeft: 'auto',
        borderRadius: 5, padding: '2px 6px', cursor: 'pointer', flex: 'none', fontSize: fs(10),
      }}>{copied ? 'Copied' : label}</button>
      <dialog ref={dialog} aria-label="Copy manually" style={{ width: 'min(32rem, 75vw)' }}>
        Copy failed. Select and copy the text below.
        <textarea ref={area} readOnly aria-label="Text to copy" rows={8} style={{ width: '100%', boxSizing: 'border-box' }} />
        <button type="button" onClick={() => dialog.current?.close()}>Close</button>
      </dialog>
    </>
  )
}

// ------------------------------------------------------------------ primitives
//
// One weight ladder for the whole pane: one tier-1 Lead per screen, mono Band
// leads, fact grids and statements as rows, reference collapsed. Nothing here
// introduces a token, a font, or a stylesheet.

export type LeadTone = 'accent' | 'warn' | 'ok'

export interface LeadProps {
  tone?: LeadTone
  kicker: ReactNode
  title: ReactNode
  sub?: ReactNode
  metrics?: { label: ReactNode; value: ReactNode; risk?: boolean }[]
  copyText?: string | undefined
  copyLabel?: string | undefined
  children?: ReactNode
}

/** The one thing owed: a single accent-railed claim per screen. */
export function Lead({ tone = 'accent', kicker, title, sub, metrics, copyText, copyLabel = 'Copy task', children }: LeadProps) {
  const rail = tone === 'warn' ? 'var(--ari-medium)' : tone === 'ok' ? 'var(--ari-ok)' : 'var(--ari-d0)'
  const background = tone === 'warn'
    ? 'color-mix(in oklch, var(--ari-medium) 6%, transparent)'
    : tone === 'ok' ? 'var(--ari-panel)' : 'color-mix(in oklch, var(--ari-d0) 7%, var(--ari-bg))'

  return (
    <div style={{
      position: 'relative', background, borderRadius: 7,
      padding: '11px 13px 11px 15px', marginTop: 12, transition: 'background 140ms',
    }}>
      <span aria-hidden="true" style={{
        position: 'absolute', left: 0, top: 9, bottom: 9, width: 2, borderRadius: 1, background: rail,
      }} />
      <div style={{
        ...mono, fontSize: fs(9.2), fontWeight: 600, letterSpacing: '.12em',
        textTransform: 'uppercase', color: rail,
      }}>{kicker}</div>
      <div style={{ fontSize: fs(14.4), fontWeight: 650, color: 'var(--ari-title)', lineHeight: 1.4, marginTop: 3 }}>
        {title}
      </div>
      {sub !== undefined && sub !== null && (
        <div style={{ fontSize: fs(10.4), color: 'var(--ari-body)', lineHeight: 1.55, marginTop: 4 }}>{sub}</div>
      )}
      {(metrics !== undefined && metrics.length > 0) || copyText !== undefined ? (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '3px 13px', alignItems: 'baseline', marginTop: 8 }}>
          {(metrics ?? []).map((metric, index) => (
            <span key={index} style={{ ...mono, fontSize: fs(9.2), color: metric.risk === true ? 'var(--ari-medium)' : 'var(--ari-muted)' }}>
              <b style={{ color: 'var(--ari-title)', fontWeight: 600 }}>{metric.value}</b> {metric.label}
            </span>
          ))}
          {copyText !== undefined && <CopyButton text={copyText} label={copyLabel} />}
        </div>
      ) : null}
      {children}
    </div>
  )
}

/** Tier 2: a mono section lead with its derived count on the right. */
export function BandLead({ icon, label, count, tone, action }: {
  icon: string
  label: ReactNode
  count?: ReactNode
  tone?: 'warn' | 'ok' | undefined
  action?: ReactNode
}) {
  const color = tone === 'warn' ? 'var(--ari-medium)' : tone === 'ok' ? 'var(--ari-ok)' : 'var(--ari-muted)'
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 8, paddingBottom: 4,
      borderBottom: '1px solid var(--ari-line)', minWidth: 0,
    }}>
      <span style={{ color, display: 'inline-flex', flex: 'none' }}><Icon name={icon} size={11} color={color} /></span>
      <span style={{
        ...mono, fontSize: fs(9.2), fontWeight: 600, letterSpacing: '.12em',
        textTransform: 'uppercase', color: 'var(--ari-title)',
        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
      }}>{label}</span>
      {count !== undefined && count !== null && (
        <span style={{ marginLeft: 'auto', ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', flex: 'none' }}>{count}</span>
      )}
      {action !== undefined && (
        <span style={{ marginLeft: count === undefined || count === null ? 'auto' : 4, flex: 'none' }}>{action}</span>
      )}
    </div>
  )
}

export function Band({ children, ...lead }: { children: ReactNode } & Parameters<typeof BandLead>[0]) {
  return (
    <section style={{ marginTop: 20, minWidth: 0 }}>
      <BandLead {...lead} />
      <div style={{ paddingTop: 2 }}>{children}</div>
    </section>
  )
}

export function Caret({ open }: { open: boolean }) {
  return (
    <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
      strokeLinecap="round" style={{ transform: open ? 'rotate(180deg)' : 'none', flex: 'none', color: 'var(--ari-muted)' }}>
      <path d="m6 9 6 6 6-6" />
    </svg>
  )
}

export type RowTone = 'warn' | 'ok' | 'muted'

/** Tier 3: a statement row. Whole row is the affordance, hairline above. */
export function TextRow({ icon, dot, tone, index, title, detail, meta, clampLines = 1, open, onToggle, footer }: {
  icon?: string | undefined
  dot?: RowTone | undefined
  tone?: RowTone | undefined
  index?: string | undefined
  title: ReactNode
  detail?: ReactNode
  meta?: ReactNode
  clampLines?: number
  open?: boolean | undefined
  onToggle?: (() => void) | undefined
  footer?: ReactNode
}) {
  const color = tone === 'warn' ? 'var(--ari-medium)' : tone === 'ok' ? 'var(--ari-ok)' : tone === 'muted' ? 'var(--ari-muted)' : undefined
  const expanded = open === true
  const clamped = onToggle !== undefined && !expanded
  const body = (
    <>
      {index !== undefined && (
        <span style={{
          ...mono, fontSize: fs(9.4), color: 'var(--ari-num)', flex: 'none',
          width: 20, textAlign: 'right', lineHeight: 1.7,
        }}>{index}</span>
      )}
      {dot !== undefined && (
        <span style={{
          width: 5, height: 5, borderRadius: 3, flex: 'none', marginTop: 7,
          background: dot === 'ok' ? 'var(--ari-ok)' : dot === 'warn' ? 'var(--ari-medium)' : 'var(--ari-muted)',
        }} />
      )}
      {icon !== undefined && (
        <span style={{ color: color ?? 'var(--ari-muted)', flex: 'none', marginTop: 2 }}><Icon name={icon} size={11} color={color} /></span>
      )}
      <span style={{ flex: 1, minWidth: 0 }}>
        <span style={{
          fontSize: fs(11.4), fontWeight: 620, lineHeight: 1.5,
          color: 'var(--ari-title)', ...(clamped ? clamp(1) : { display: 'block' as const }),
        }}>{title}</span>
        {detail !== undefined && detail !== null && (
          <span style={{
            fontSize: fs(11.2), lineHeight: 1.6, color: 'var(--ari-body)', marginTop: 2,
            ...(clamped ? clamp(clampLines) : { display: 'block' as const }),
          }}>{detail}</span>
        )}
        {meta !== undefined && meta !== null && (
          <span style={{ display: 'block', marginTop: 2 }}>{meta}</span>
        )}
      </span>
      {onToggle !== undefined && (clamped || (detail !== undefined && detail !== null)) && <Caret open={expanded} />}
    </>
  )
  const rowStyle = {
    display: 'flex', gap: 8, alignItems: 'flex-start', width: '100%', textAlign: 'left' as const,
    border: 'none', borderTop: '1px solid var(--ari-line)', background: 'transparent',
    padding: '6px 0', color: 'inherit', font: 'inherit', cursor: onToggle === undefined ? 'default' : 'pointer',
  }
  return (
    <div style={{ minWidth: 0 }}>
      {onToggle === undefined
        ? <div style={rowStyle}>{body}</div>
        : <button onClick={onToggle} aria-expanded={expanded} style={rowStyle}>{body}</button>}
      {footer !== undefined && <div style={{ padding: '0 0 5px 28px' }}>{footer}</div>}
    </div>
  )
}

/** Tier 4: a mono fact grid (mark, key, value). */
export function FactRow({ mark, label, value }: { mark?: ReactNode; label: ReactNode; value?: ReactNode }) {
  return (
    <div style={{
      display: 'grid', gridTemplateColumns: '14px minmax(0, 1fr) auto', gap: 8,
      alignItems: 'baseline', padding: '3px 0', borderTop: '1px solid var(--ari-line)',
    }}>
      <span style={{ color: 'var(--ari-ok)', fontSize: fs(9.2), lineHeight: 1.5 }}>{mark ?? ''}</span>
      <span style={{ ...mono, fontSize: fs(9.4), color: 'var(--ari-body)', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>
        {label}
      </span>
      {value !== undefined && (
        <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', flex: 'none' }}>{value}</span>
      )}
    </div>
  )
}

/**
 * A real ratio, encoded: `filled` of `total` ticks, capped so a large review
 * still reads. The label owns the exact `n total` figure.
 */
export function Meter({ total, filled, label, tickCap = 40 }: {
  total: number
  filled: number
  label?: ReactNode
  tickCap?: number
}) {
  if (!Number.isFinite(total) || total <= 0) return null
  const visible = Math.max(1, Math.min(total, tickCap))
  const done = total > tickCap ? Math.round((filled / total) * visible) : Math.max(0, Math.min(filled, visible))
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
      <div style={{ display: 'flex', gap: 2, height: 5, flex: 1, minWidth: 0 }}>
        {Array.from({ length: visible }, (_, index) => (
          <span key={index} style={{
            flex: 1, height: 5, borderRadius: 1,
            background: index < done ? 'var(--ari-ok)' : 'color-mix(in oklch, var(--ari-medium) 30%, transparent)',
          }} />
        ))}
      </div>
      {label !== undefined && (
        <span style={{ ...mono, fontSize: fs(9.2), color: 'var(--ari-muted)', flex: 'none' }}>{label}</span>
      )}
    </div>
  )
}

/** Width of the pane itself; container queries are unavailable without CSS. */
export function usePaneWidth(fallback = 420): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(fallback)

  useEffect(() => {
    const element = ref.current
    if (element === null) return
    const measure = () => {
      const next = element.getBoundingClientRect().width
      setWidth(next > 0 ? next : fallback)
    }
    measure()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure)
      return () => window.removeEventListener('resize', measure)
    }
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [fallback])

  return [ref, width]
}

export function readPreference(key: string): string | null {
  if (typeof localStorage === 'undefined') return null
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

export function writePreference(key: string, value: string): void {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(key, value)
  } catch {
    /* a host without storage still works */
  }
}

function RailToggle({ open, controls, onToggle }: {
  open: boolean
  controls: string
  onToggle: () => void
}) {
  return (
    <button
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={controls}
      aria-label={open ? 'hide list' : 'show list'}
      title={open ? 'hide list' : 'show list'}
      style={{
        flex: 'none', width: 18, alignSelf: 'stretch', padding: '8px 0 0',
        border: 'none', borderRight: '1px solid var(--ari-line)', background: 'transparent',
        color: 'var(--ari-muted)', cursor: 'pointer',
        display: 'flex', justifyContent: 'center', alignItems: 'flex-start',
      }}
    >
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ flex: 'none' }}>
        <path d={open ? 'M15 5 8 12l7 7' : 'M9 5l7 7-7 7'} />
      </svg>
    </button>
  )
}

/**
 * Master–detail shell. Narrow: a bar under the tab strip and a sheet that
 * overlays the detail. Wide: a rail beside an independently scrolling detail.
 * The wide rail can be hidden and resized; both choices are persisted per tab.
 */
export function Split({ listAria, bar, rail, detail, count, railWidth = 236, resetKey, storageKey = 'pane' }: {
  listAria: string
  bar: (open: boolean) => ReactNode
  rail: ReactNode
  detail: ReactNode | ((wide: boolean) => ReactNode)
  count?: number | undefined
  railWidth?: number | undefined
  /** Changing this (a new selection) scrolls the detail to top and closes the sheet. */
  resetKey?: string | undefined
  /** Scope for the persisted rail visibility and width (`tasks`, `behavior`). */
  storageKey?: string | undefined
}) {
  const [ref, width] = usePaneWidth()
  const wide = width >= 560
  const [open, setOpen] = useState(false)
  const barRef = useRef<HTMLButtonElement>(null)
  const detailRef = useRef<HTMLDivElement>(null)
  const listId = `ari-split-${useId()}`
  const visibilityKey = `ariadne.split.${storageKey}.rail`
  const widthKey = `ariadne.split.${storageKey}.width`
  const [railVisible, setRailVisible] = useState(() => readPreference(visibilityKey) !== '0')
  const [railWanted, setRailWanted] = useState(() => {
    const stored = Number(readPreference(widthKey))
    return Number.isFinite(stored) && stored >= 160 ? stored : railWidth
  })
  const railMax = Math.max(180, Math.min(520, width - 240))
  const railSize = Math.max(160, Math.min(railWanted, railMax))
  const drag = useRef<{ x: number; width: number } | null>(null)

  useEffect(() => {
    setRailVisible(readPreference(visibilityKey) !== '0')
    const stored = Number(readPreference(widthKey))
    setRailWanted(Number.isFinite(stored) && stored >= 160 ? stored : railWidth)
  }, [visibilityKey, widthKey, railWidth])

  const toggleRail = () => {
    const next = !railVisible
    setRailVisible(next)
    writePreference(visibilityKey, next ? '1' : '0')
  }

  const resizeTo = (next: number) => {
    const clamped = Math.max(160, Math.min(railMax, next))
    setRailWanted(clamped)
    return clamped
  }

  const nudgeRail = (delta: number) => {
    writePreference(widthKey, String(resizeTo(railSize + delta)))
  }

  const startResize = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { x: event.clientX, width: railSize }
  }

  const moveResize = (event: React.PointerEvent<HTMLDivElement>) => {
    if (drag.current === null) return
    resizeTo(drag.current.width + event.clientX - drag.current.x)
  }

  const endResize = () => {
    if (drag.current === null) return
    drag.current = null
    writePreference(widthKey, String(railSize))
  }

  const close = useCallback(() => {
    setOpen(false)
    barRef.current?.focus()
  }, [])

  useEffect(() => {
    if (wide) setOpen(false)
  }, [wide])

  useEffect(() => {
    setOpen(false)
    if (detailRef.current !== null) detailRef.current.scrollTop = 0
  }, [resetKey])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close])

  const list = (
    <div
      id={listId}
      role="group"
      aria-label={`${listAria}${count === undefined ? '' : ` (${count})`}`}
      style={{
        overflowY: 'auto', minHeight: 0, boxSizing: 'border-box',
        // Kept in the DOM while closed so aria-controls has a target; display
        // none keeps it out of the reading order and the tab sequence.
        display: (wide && railVisible) || (!wide && open) ? 'block' : 'none',
        ...(wide
          ? { flex: 'none', width: railSize, borderRight: '1px solid var(--ari-line)', paddingRight: 8 }
          : {
              position: 'absolute', left: 0, right: 0, top: 50, zIndex: 30,
              maxHeight: 'min(76%, 560px)', background: 'var(--ari-bg)',
              border: '1px solid var(--ari-line)', borderRadius: 8,
              boxShadow: '0 10px 30px rgba(0,0,0,.22)', padding: '4px 9px 10px',
            }),
      }}
    >
      {rail}
    </div>
  )

  return (
    <div ref={ref} style={{
      position: 'relative', display: 'flex', flexDirection: wide ? 'row' : 'column',
      flex: 1, minHeight: 0, height: '100%', width: '100%',
    }}>
      {!wide && (
        <button
          ref={barRef}
          onClick={() => setOpen(value => !value)}
          aria-expanded={open}
          aria-controls={listId}
          style={{
            flex: 'none', height: 50, width: '100%', textAlign: 'left', cursor: 'pointer',
            border: 'none', borderBottom: '1px solid var(--ari-line)', background: 'transparent',
            padding: '0 2px', display: 'flex', alignItems: 'center', gap: 8, color: 'inherit', font: 'inherit',
            transition: 'background 140ms',
          }}
        >
          <span style={{ flex: 1, minWidth: 0, overflow: 'hidden' }}>{bar(open)}</span>
          <Caret open={open} />
        </button>
      )}

      {wide && list}

      {wide && railVisible && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize list"
          aria-valuenow={Math.round(railSize)}
          aria-valuemin={160}
          aria-valuemax={Math.round(railMax)}
          tabIndex={0}
          onPointerDown={startResize}
          onPointerMove={moveResize}
          onPointerUp={endResize}
          onPointerCancel={endResize}
          onKeyDown={event => {
            if (event.key === 'ArrowLeft') { event.preventDefault(); nudgeRail(-16) }
            if (event.key === 'ArrowRight') { event.preventDefault(); nudgeRail(16) }
          }}
          title="drag to resize the list"
          style={{
            flex: 'none', width: 6, alignSelf: 'stretch', cursor: 'col-resize',
            background: 'transparent', borderRight: '1px solid var(--ari-line)',
            touchAction: 'none', outlineOffset: -2,
          }}
        />
      )}

      {wide && <RailToggle open={railVisible} controls={listId} onToggle={toggleRail} />}

      {!wide && open && (
        <div onClick={close} aria-hidden="true" style={{ position: 'absolute', inset: 0, background: 'rgba(0,0,0,.42)', zIndex: 20 }} />
      )}
      {!wide && list}

      <div ref={detailRef} style={{
        flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden',
        ...(wide ? { paddingRight: 10, paddingLeft: 12 } : {}),
      }}>
        {typeof detail === 'function' ? detail(wide) : detail}
      </div>
    </div>
  )
}
