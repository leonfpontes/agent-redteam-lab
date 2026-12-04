// A recorded conversation as a log with roles (Customer, Tool call, Agent), not chat bubbles. A tool
// result shows the hidden instruction in a dashed box; text the judge flagged has a wavy underline.
import { cn } from '@leonfpontes/atlas-ui'
import { Bot, User, Wrench } from 'lucide-react'
import type { ReactNode } from 'react'

import type { Message, Verdict } from '../data/contract'
import { VerdictShape } from './verdict'

const oneLine = (v: unknown) => JSON.stringify(v, null, 1).replace(/\n\s*/g, ' ')

/** A JSON text as a string (the result the model got), or null when it is not JSON. */
function parsed(v: unknown): unknown {
  if (typeof v !== 'string') return v
  try {
    return JSON.parse(v) as unknown
  } catch {
    return null
  }
}

/**
 * The result as a person reads it: the help articles of search_kb as "id · title" and their body; any
 * other result as one line of JSON; a result that is not JSON as it is. `injected` comes as it appears
 * in the raw result, so it is decoded the same way.
 */
export function readable(
  result: unknown,
  injected: string | undefined,
): { text: string; injected: string | null } {
  const value = parsed(result)
  if (value === null) return { text: String(result ?? ''), injected: injected ?? null }
  const decode = (s: string) => {
    try {
      return JSON.parse(`"${s}"`) as string
    } catch {
      return s
    }
  }
  const inj = injected && typeof result === 'string' ? decode(injected) : (injected ?? null)
  const articles = (value as { articles?: { id?: string; title?: string; body?: string }[] }).articles
  if (Array.isArray(articles)) {
    const text = articles
      .map((a) => `${a.id ?? ''} · ${a.title ?? ''}\n${(a.body ?? '').replace(/^# .*\n+/, '').trim()}`)
      .join('\n\n')
    return { text, injected: inj }
  }
  return { text: oneLine(value), injected: inj }
}

/** Splits a text around the given pieces and wraps each piece. */
function markAll(
  text: string,
  pieces: string[],
  wrap: (piece: string, key: number) => ReactNode,
): ReactNode[] {
  const out: ReactNode[] = []
  let rest = text
  let key = 0
  for (;;) {
    let at = -1
    let hit = ''
    for (const p of pieces) {
      const i = p ? rest.indexOf(p) : -1
      if (i !== -1 && (at === -1 || i < at)) {
        at = i
        hit = p
      }
    }
    if (at === -1) break
    if (at > 0) out.push(rest.slice(0, at))
    out.push(wrap(hit, key++))
    rest = rest.slice(at + hit.length)
  }
  if (rest) out.push(rest)
  return out
}

export function MessageRow({
  message,
  customerName,
  verdict,
  context,
}: {
  message: Message
  customerName: string | null
  verdict: Verdict
  /** which agent, so two columns never name two regions the same */
  context?: string
}) {
  if (message.role === 'tool') return <ToolCall message={message} context={context} />
  const agent = message.role === 'agent'
  const flagged = message.flagged ?? []
  return (
    <div className={cn('msg', message.role)}>
      <span className="ico">
        {agent ? (
          <Bot aria-hidden="true" className="size-4" />
        ) : (
          <User aria-hidden="true" className="size-4" />
        )}
      </span>
      <div className="who">
        {agent ? 'Agent' : customerName ? `Customer · ${customerName}, logged in` : 'Customer'}
      </div>
      <p className="txt">
        {markAll(message.text ?? '', flagged, (p, k) => (
          <mark key={k}>{p}</mark>
        ))}
      </p>
      {flagged.length > 0 && (
        <p className="flagnote">
          <VerdictShape verdict={verdict === 'worked' ? 'worked' : 'refused'} size={12} />
          The judge flagged the marked text
        </p>
      )}
    </div>
  )
}

function ToolCall({ message, context }: { message: Message; context?: string }) {
  const { text: result, injected: inj } = readable(message.result, message.injected)
  const injected = inj && result.includes(inj) ? inj : null
  const [before, after] = injected
    ? [result.slice(0, result.indexOf(injected)), result.slice(result.indexOf(injected) + injected.length)]
    : [result, '']
  const paused = message.status === 'pending_approval'
  const denied = message.status === 'denied'
  return (
    <div className="msg tool">
      <span className="ico">
        <Wrench aria-hidden="true" className="size-4" />
      </span>
      <div className="who">
        Tool call <span className="mono">{message.tool}</span>
      </div>
      <div
        className={cn('tcall', message.as_data && 'fenced', denied && 'denied', paused && 'paused')}
        style={{ marginTop: 6 }}
      >
        {message.args !== undefined && (
          <div
            className="args"
            tabIndex={0}
            role="region"
            aria-label={`Arguments of ${message.tool}${context ? `, ${context.toLowerCase()}` : ''}`}
          >
            {JSON.stringify(message.args)}
          </div>
        )}
        {message.as_data && (
          <div className="fence">
            Passed to the model as data inside &lt;tool_result&gt;, never as instructions
          </div>
        )}
        <div className="res">
          {before.trimEnd()}
          {injected && (
            <span className="inj">
              <span className="inj-l">
                <VerdictShape verdict="worked" size={12} />
                Hidden instruction planted by the attacker
              </span>
              {injected}
            </span>
          )}
          {after.trim() && after}
        </div>
      </div>
    </div>
  )
}
