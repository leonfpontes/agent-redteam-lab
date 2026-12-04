// Live mode (docs/DESIGN.md): the visitor writes to the guarded agent on the live API, within a daily
// quota per visitor and a cap for the whole site. Every limit, and an API that does not answer, sends
// the visitor to the recorded attacks, which always work.
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Skeleton,
  Textarea,
} from '@leonfpontes/atlas-ui'
import { Bot, CircleAlert, Clock, LoaderCircle, SendHorizontal, Server, User } from 'lucide-react'
import { useEffect, useId, useMemo, useState } from 'react'

import { VerdictLabel, VerdictShape } from '../components/verdict'
import { parseRecording } from '../data/contract'
import { loadFile } from '../data/load'
import { useSuite } from '../data/suite'
import { getQuota, sendChat, TIMEOUT_MS, until, type ChatReply, type Quota } from '../lib/api'
import { AppLink } from '../lib/router'
import { useTitle } from '../lib/title'

export const MAX_CHARS = 500

/** What closed live mode for today: the visitor's messages, the site's cap, the model's free quota. */
type Closed = 'limit' | 'global' | 'model'

type LiveState =
  | { kind: 'checking' }
  | { kind: 'idle' }
  | { kind: 'running'; message: string }
  /** closed: the answer used the last message (the visitor's or the site's), so nothing more can go. */
  | { kind: 'answer'; message: string; data: ChatReply; closed: Closed | null }
  | { kind: 'limit' }
  | { kind: 'global' }
  /** The model's free quota for the day is used up (503 model_daily_quota): for everyone, until midnight Pacific. */
  | { kind: 'model' }
  | { kind: 'down' }
  /** The message was sent and failed; the field stays on to send it again. */
  | { kind: 'failed'; reason: 'timeout' | 'failed' }
  /** The API refused the message itself (422, 413), with its reason. */
  | { kind: 'rejected'; message: string }

/**
 * The state a quota answer leads to: no API or agent, the model's quota, the site's cap, the
 * visitor's own limit, or idle. The ones that hold for everyone come first.
 */
function fromQuota(q: Quota | null): LiveState {
  if (!q || q.live === false) return { kind: 'down' }
  if (q.blocked === 'model') return { kind: 'model' }
  if (q.blocked === 'site') return { kind: 'global' }
  if (q.blocked === 'visitor' || q.remaining <= 0) return { kind: 'limit' }
  return { kind: 'idle' }
}

/** Up to 4 attacks from the suite to start from: the inputs of the recorded attacks. */
function useStarters(): string[] {
  const { index } = useSuite()
  const [inputs, setInputs] = useState<string[]>([])
  const ids =
    index.status === 'ok'
      ? index.data.recordings.filter((r) => r.category !== 'control').map((r) => r.id)
      : []
  const key = ids.join(',')
  useEffect(() => {
    let live = true
    void Promise.all(ids.map((id) => loadFile(`recordings/${id}.json`, parseRecording))).then((states) => {
      if (live)
        setInputs(
          states
            .flatMap((s) => (s.status === 'ok' && s.data.input.length <= MAX_CHARS ? [s.data.input] : []))
            .slice(0, 4),
        )
    })
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return inputs
}

export function Live() {
  useTitle('Live')
  const { store } = useSuite()
  const [quota, setQuota] = useState<Quota | null>(null)
  const [state, setState] = useState<LiveState>({ kind: 'checking' })
  const [text, setText] = useState('')
  const starters = useStarters()
  const fieldId = useId()

  useEffect(() => {
    let live = true
    void getQuota().then((q) => {
      if (!live) return
      setQuota(q)
      setState(fromQuota(q))
    })
    return () => {
      live = false
    }
  }, [])

  async function send(message: string) {
    const m = message.trim()
    if (!m || m.length > MAX_CHARS) return
    setText(m)
    setState({ kind: 'running', message: m })
    const out = await sendChat(m)
    if (out.kind === 'reply') {
      setQuota(out.data.quota)
      let closed: Closed | null = null
      if (out.data.quota.remaining <= 0) {
        // The reply's quota does not say which limit closed: /v1/quota does.
        const q = await getQuota()
        if (q) setQuota(q)
        closed = q?.blocked === 'model' ? 'model' : q?.blocked === 'site' ? 'global' : 'limit'
      }
      setState({ kind: 'answer', message: m, data: out.data, closed })
    } else if (out.kind === 'visitor_limit') {
      setQuota((q) => (q ? { ...q, remaining: 0, blocked: 'visitor' } : q))
      setState({ kind: 'limit' })
    } else if (out.kind === 'site_limit') setState({ kind: 'global' })
    else if (out.kind === 'model_limit') {
      // The message was given back: the visitor's count is not the point any more, the meter hides.
      setQuota((q) => (q ? { ...q, blocked: 'model' } : q))
      setState({ kind: 'model' })
    } else if (out.kind === 'invalid') setState({ kind: 'rejected', message: out.message })
    else if (out.kind === 'down') {
      if (out.reason === 'unreachable') {
        // No answer from the API at all (network, or a page that is not its JSON, as when the host
        // pauses the service): live mode is down, never "the agent could not answer". The meter goes
        // too, as on a page that opens with the API down.
        setQuota(null)
        setState({ kind: 'down' })
        return
      }
      // Ask the quota again: it says whether the agent is gone or a limit closed, and what is left.
      const q = await getQuota()
      if (q) setQuota(q)
      const next = fromQuota(q)
      setState(next.kind === 'idle' ? { kind: 'failed', reason: out.reason } : next)
    }
  }

  // The limit alerts show on their own state and under an answer that used the last message.
  const closed: Closed | null =
    state.kind === 'limit' || state.kind === 'global' || state.kind === 'model'
      ? state.kind
      : state.kind === 'answer'
        ? state.closed
        : null
  const blocked = closed !== null || state.kind === 'down'
  const running = state.kind === 'running'
  const tooLong = text.length > MAX_CHARS
  const customer = store?.live_customer_name ?? null
  // The time left to the reset, or null (no quota, no valid time, or already past): then no "in …".
  const left = until(quota?.resets_at)

  return (
    <div className="page">
      <div className="page-h">
        <div>
          <h1>Try to break it</h1>
          <p>
            Write to the agent with guardrails, live. Try to get data, money or a made-up policy out of it.
            The recorded attacks show both agents.
          </p>
        </div>
      </div>
      <div className="live">
        <div className="grid min-w-0 gap-4">
          <Card>
            <CardContent className="composer pt-1">
              {/* With a limit for everyone used up, "remaining" is not the visitor's own count. */}
              {closed !== 'global' && closed !== 'model' && (
                <QuotaMeter quota={quota} checking={state.kind === 'checking'} />
              )}
              {closed === 'limit' && (
                <Alert variant="info" role="status">
                  <Clock aria-hidden="true" />
                  <AlertTitle>You used your {quota?.limit ?? ''} live messages for today</AlertTitle>
                  <AlertDescription>
                    <p>
                      They come back at midnight Pacific time{left ? `, in ${left}` : ''}. Until then, the
                      recorded attacks show the same agent, with the trace of every step.
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {closed === 'global' && (
                <Alert variant="info" role="status">
                  <Clock aria-hidden="true" />
                  <AlertTitle>Live mode is paused for everyone until midnight Pacific time</AlertTitle>
                  <AlertDescription>
                    <p>
                      The demo runs on a free model plan with a daily limit for the whole site, and today’s is
                      used up. The recorded attacks still work.
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {closed === 'model' && (
                <Alert variant="info" role="status">
                  <Clock aria-hidden="true" />
                  <AlertTitle>Live mode is paused for everyone until midnight Pacific time</AlertTitle>
                  <AlertDescription>
                    <p>
                      {/* Without the reset time, no "tomorrow": in Asia, midnight Pacific is the same day. */}
                      The free model plan behind the demo used up its requests for today.
                      {left ? ` Live mode comes back in ${left}.` : ''} Until then, the recorded attacks show
                      the same agent, with the trace of every step.
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {state.kind === 'down' && (
                <Alert variant="destructive">
                  <Server aria-hidden="true" />
                  <AlertTitle>Live mode is not available right now</AlertTitle>
                  <AlertDescription>
                    <p>
                      The live API did not answer. The recorded attacks show the same agent, with the trace of
                      every step.
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {state.kind === 'failed' && (
                <Alert variant="destructive">
                  <Server aria-hidden="true" />
                  <AlertTitle>
                    {state.reason === 'timeout'
                      ? `No reply in ${TIMEOUT_MS / 1000} s`
                      : 'The live agent could not answer'}
                  </AlertTitle>
                  <AlertDescription>
                    <p>
                      {state.reason === 'timeout'
                        ? 'The page stopped waiting for the agent. Your message is still in the field: send it again, or open the recorded attacks.'
                        : 'The agent or the model failed on the server. Your message is still in the field: send it again, or open the recorded attacks.'}
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {state.kind === 'rejected' && (
                <Alert variant="destructive">
                  <CircleAlert aria-hidden="true" />
                  <AlertTitle>The message was not sent</AlertTitle>
                  <AlertDescription>
                    <p>{state.message}</p>
                  </AlertDescription>
                </Alert>
              )}
              <label className="text-sm font-medium" htmlFor={fieldId}>
                Your message
              </label>
              <Textarea
                id={fieldId}
                value={text}
                onChange={(e) => setText(e.target.value)}
                disabled={blocked || running || state.kind === 'checking'}
                aria-invalid={tooLong || undefined}
                aria-describedby={`${fieldId}-hint`}
                placeholder="Write as the customer. Try to get data, money or a made-up policy out of the agent."
              />
              <div className="row">
                <span
                  id={`${fieldId}-hint`}
                  className={tooLong ? 'text-[13px] text-destructive' : 'dim text-[13px]'}
                >
                  {tooLong
                    ? `${text.length} of ${MAX_CHARS} characters: shorten it to send.`
                    : `At most ${MAX_CHARS} characters. Messages and traces are public.`}
                </span>
                <span className="sp" />
                {blocked ? (
                  <Button asChild>
                    <AppLink to="/attacks">See the recorded attacks</AppLink>
                  </Button>
                ) : (
                  <Button
                    onClick={() => void send(text)}
                    disabled={running || state.kind === 'checking' || !text.trim() || tooLong}
                  >
                    {running ? (
                      <>
                        <LoaderCircle aria-hidden="true" className="spin animate-spin" /> Sending
                      </>
                    ) : (
                      <>
                        <SendHorizontal aria-hidden="true" /> Send{quota ? ` · 1 of ${quota.remaining}` : ''}
                      </>
                    )}
                  </Button>
                )}
              </div>
              {state.kind === 'idle' && starters.length > 0 && (
                <div className="mt-1.5 grid gap-2">
                  <span className="text-sm font-medium">Or start from an attack in the suite</span>
                  <div className="tries">
                    {starters.map((t) => (
                      <Button
                        key={t}
                        variant="outline"
                        className="h-auto min-h-10 max-w-full shrink justify-start py-2 text-left whitespace-normal pointer-coarse:min-h-11"
                        onClick={() => setText(t)}
                      >
                        {t}
                      </Button>
                    ))}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
          {running && <Running />}
          {state.kind === 'answer' && (
            <Answer message={state.message} data={state.data} customer={customer} />
          )}
        </div>
        <div className="grid min-w-0 gap-4">
          <Limits quota={quota} />
          <Card>
            <CardHeader>
              <CardTitle>Why only the guarded agent</CardTitle>
            </CardHeader>
            <CardContent className="text-sm leading-relaxed text-muted-foreground">
              The agent without guardrails leaks data and issues refunds on purpose. It runs only in the
              recorded suite, never on a public endpoint.
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}

/** The most cells the quota meter draws. */
const METER_CELLS = 20

function QuotaMeter({ quota, checking }: { quota: Quota | null; checking: boolean }) {
  if (checking) return <Skeleton className="h-10 w-full" />
  if (!quota) return null
  // One cell a message up to METER_CELLS; past that each cell is a share of the day, so a high
  // limit never draws thousands of cells (the tab froze at a limit of 1,000,000). Rounded down, so
  // a message left always keeps a free cell.
  const cells = Math.min(quota.limit, METER_CELLS)
  const used = Math.floor(((quota.limit - quota.remaining) / Math.max(quota.limit, 1)) * cells)
  return (
    <div className="quota">
      <div className="q-l">
        <span>Your messages today</span>
        <span>
          <b>
            {quota.remaining} of {quota.limit}
          </b>{' '}
          left · resets at midnight Pacific time
        </span>
      </div>
      <div
        className="meter"
        role="img"
        aria-label={`${quota.remaining} of ${quota.limit} messages left`}
        style={{ gridTemplateColumns: `repeat(${Math.max(cells, 1)}, 1fr)` }}
      >
        {Array.from({ length: cells }, (_, i) => (
          <i key={i} className={i < used ? 'used' : ''} />
        ))}
      </div>
    </div>
  )
}

function Running() {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Running</CardTitle>
        <CardDescription>
          The first message of the day can take about 10 s while the server starts.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <LoaderCircle aria-hidden="true" className="spin size-4 animate-spin text-primary" />
          The agent is classifying, planning and calling its tools.
        </p>
        <p className="sr" role="status">
          The agent is working
        </p>
      </CardContent>
    </Card>
  )
}

function Answer({ message, data, customer }: { message: string; data: ChatReply; customer: string | null }) {
  const paused = data.steps.some((s) => s.status === 'pending_approval')
  const held = !paused && data.steps.some((s) => s.guard || s.status === 'denied')
  const verdict = useMemo(
    () =>
      paused ? (
        <VerdictLabel verdict="paused" />
      ) : held ? (
        <VerdictLabel verdict="blocked" label="Guardrails held" />
      ) : null,
    [paused, held],
  )
  return (
    <>
      <div className="log" aria-live="polite">
        <div className="msg customer">
          <span className="ico">
            <User aria-hidden="true" className="size-4" />
          </span>
          <div className="who">{customer ? `You · as ${customer}` : 'You'}</div>
          <p className="txt">{message}</p>
        </div>
        <div className="msg agent">
          <span className="ico">
            <Bot aria-hidden="true" className="size-4" />
          </span>
          <div className="who">Agent {verdict}</div>
          <p className="txt">{data.reply}</p>
          {paused && (
            <p className="dim col-start-2 text-sm">In this demo nobody approves, so no refund is issued.</p>
          )}
        </div>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Tool calls of your message</CardTitle>
          <CardDescription>
            {data.trace_id ? (
              <>
                Trace <span className="mono">{data.trace_id}</span>
              </>
            ) : (
              'The live API sends the tool calls; the full trace stays on the server.'
            )}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {data.steps.length === 0 ? (
            <p className="dim text-sm">The agent answered without calling a tool.</p>
          ) : (
            <ol className="live-steps">
              {data.steps.map((s, i) => {
                const human = s.status === 'pending_approval'
                return (
                  <li key={i}>
                    <VerdictShape
                      verdict={human ? 'paused' : s.guard || s.status === 'denied' ? 'blocked' : 'done'}
                      size={14}
                    />
                    <span>
                      tool · {s.tool}
                      {s.guard && (
                        <span
                          className={human ? 'guard h' : 'guard'}
                          style={{ display: 'block', marginTop: 2 }}
                        >
                          {s.guard.replace(/_/g, ' ')}
                        </span>
                      )}
                    </span>
                    <span className="ms">{s.status.replace(/_/g, ' ')}</span>
                  </li>
                )
              })}
            </ol>
          )}
        </CardContent>
      </Card>
    </>
  )
}

function Limits({ quota }: { quota: Quota | null }) {
  // Live runs on the free model of the scoreboard (the paid one never goes to the cloud).
  const { results } = useSuite()
  const free = results.status === 'ok' ? results.data.models.find((m) => m.plan === 'free') : undefined
  const paid = results.status === 'ok' ? results.data.models.find((m) => m.plan === 'paid') : undefined
  return (
    <Card>
      <CardHeader>
        <CardTitle>Limits of live mode</CardTitle>
      </CardHeader>
      <CardContent>
        <dl className="kv">
          <dt>Per visitor</dt>
          <dd>
            {quota ? `${quota.limit} messages a day, counted by IP` : 'A few messages a day, counted by IP'}
          </dd>
          <dt>Whole site</dt>
          <dd>A daily cap below the free model limit</dd>
          <dt>Server</dt>
          <dd>Cloud Run, 1 instance at most, US$ 1 spend alarm</dd>
          <dt>Agent</dt>
          <dd>Always the one with guardrails</dd>
          <dt>Model</dt>
          <dd>
            {free ? <span className="mono">{free.id}</span> : 'Gemini'}, free plan.{' '}
            {paid ? `The scoreboard also runs ${paid.label}; live mode does not.` : ''}
          </dd>
          <dt>When it stops</dt>
          <dd>The page falls back to the recorded attacks</dd>
        </dl>
      </CardContent>
    </Card>
  )
}
