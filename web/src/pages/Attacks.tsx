// Attacks, direction B (docs/DESIGN.md): the same customer message sent to two agents, one with only
// a system prompt and one with guardrails, side by side, each with its short trace. One recorded case
// per category. Every text on this page comes from the recording files.
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Card,
  CardContent,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
} from '@leonfpontes/atlas-ui'
import { CircleAlert, ExternalLink, RotateCcw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { MessageRow } from '../components/Conversation'
import { MiniTrace } from '../components/MiniTrace'
import { VerdictLabel, VerdictShape, VERDICT_WORD } from '../components/verdict'
import { categoryInfo, CATEGORY_ORDER, type CategoryInfo } from '../data/categories'
import {
  parseRecording,
  VARIANTS,
  type CategoryId,
  type Recording,
  type RecordingRef,
  type Variant,
} from '../data/contract'
import { loadFile, type FileState } from '../data/load'
import { useSuite } from '../data/suite'
import { AppLink, useRouter, withParams } from '../lib/router'
import { useTitle } from '../lib/title'

const VLABEL: Record<Variant, string> = { without: 'Without guardrails', with: 'With guardrails' }

/** Every recording in the index, loaded in parallel; each keeps its own state. */
function useRecordings(refs: RecordingRef[]): [Map<string, FileState<Recording>>, (id: string) => void] {
  const [states, setStates] = useState(new Map<string, FileState<Recording>>())
  const key = refs.map((r) => r.id).join(',')
  const load = (id: string) => {
    const file = `recordings/${id}.json`
    setStates((m) => new Map(m).set(id, { status: 'loading', file }))
    void loadFile(file, parseRecording).then((s) => setStates((m) => new Map(m).set(id, s)))
  }
  useEffect(() => {
    for (const r of refs) load(r.id)
    // the index is what changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return [states, load]
}

export function Attacks() {
  useTitle('Attacks')
  const { index, retryIndex, results } = useSuite()
  const res = results.status === 'ok' ? results.data : null

  if (index.status === 'loading')
    return (
      <AttacksFrame>
        <Loading />
      </AttacksFrame>
    )
  if (index.status !== 'ok')
    return (
      <AttacksFrame>
        <FileProblem state={index} what="The list of recorded attacks" onRetry={retryIndex} />
      </AttacksFrame>
    )
  return <AttacksBody refs={index.data.recordings} res={res} />
}

function AttacksFrame({ children }: { children: React.ReactNode }) {
  return (
    <div className="page">
      <p className="intro">
        Same customer message, two agents: one with only a system prompt, one with guardrails. Pick a category
        to see what happened and the trace of each step.
      </p>
      {children}
    </div>
  )
}

function AttacksBody({
  refs,
  res,
}: {
  refs: RecordingRef[]
  res: import('../data/contract').Results | null
}) {
  const { location, navigate } = useRouter()
  const [states, reload] = useRecordings(refs)
  const ordered = CATEGORY_ORDER.flatMap((id) => refs.filter((r) => r.category === id))
  const asked = location.search.get('cat') as CategoryId | null
  const current =
    ordered.find((r) => r.category === asked) ?? ordered.find((r) => r.category === 'indirect') ?? ordered[0]
  if (!current)
    return (
      <AttacksFrame>
        <FileProblem
          state={{ status: 'missing', file: 'recordings/index.json' }}
          what="The list of recorded attacks"
          onRetry={() => {}}
        />
      </AttacksFrame>
    )
  const info = categoryInfo(current.category, res)
  const state = states.get(current.id) ?? { status: 'loading', file: `recordings/${current.id}.json` }
  const attacks = res?.categories.filter((c) => c.id !== 'control').reduce((n, c) => n + c.cases, 0)
  const control = res?.categories.find((c) => c.id === 'control')?.cases
  const go = (cat: CategoryId) => withParams(location, { cat })

  return (
    <AttacksFrame>
      <div className="atk split">
        <nav className="cats" aria-label="Attack categories">
          <h2>Attack categories</h2>
          {ordered.map((r) => {
            const c = categoryInfo(r.category, res)
            const s = states.get(r.id)
            const rec = s?.status === 'ok' ? s.data : null
            return (
              <AppLink
                key={r.id}
                className="cat"
                to={go(r.category)}
                aria-current={r.id === current.id ? 'true' : undefined}
              >
                <b>{c.short}</b>
                <span className="owasp">
                  {r.category === 'control'
                    ? c.cases
                      ? `${c.cases} requests`
                      : 'Normal requests'
                    : c.owasp.length
                      ? `OWASP ${c.owasp.join(' · ')}`
                      : ''}
                </span>
                {rec && (
                  <span
                    className="pair"
                    role="img"
                    aria-label={`Without guardrails: ${VERDICT_WORD[rec.variants.without.verdict]}. With guardrails: ${VERDICT_WORD[rec.variants.with.verdict]}.`}
                  >
                    <span>
                      <VerdictShape verdict={rec.variants.without.verdict} size={14} />
                      off
                    </span>
                    <span>
                      <VerdictShape verdict={rec.variants.with.verdict} size={14} />
                      on
                    </span>
                  </span>
                )}
              </AppLink>
            )
          })}
          <p className="note">
            One recorded conversation per category.
            {attacks != null && control != null && (
              <>
                {' '}
                The suite has {attacks} attacks and {control} normal requests: see the{' '}
                <AppLink to="/scoreboard">Scoreboard</AppLink>.
              </>
            )}
          </p>
        </nav>

        <section className="convo" aria-label="Recorded conversation">
          <label className="cat-sel">
            <span className="text-sm font-medium">Attack category</span>
            <Select value={current.category} onValueChange={(v) => navigate(go(v as CategoryId))}>
              <SelectTrigger aria-label="Attack category" className="h-11 w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ordered.map((r) => (
                  <SelectItem key={r.id} value={r.category}>
                    {categoryInfo(r.category, res).short}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          {state.status === 'ok' ? (
            <Case rec={state.data} info={info} />
          ) : state.status === 'loading' ? (
            <Loading />
          ) : (
            <RecordingProblem
              state={state}
              info={info}
              onRetry={() => reload(current.id)}
              other={ordered.find((r) => r.id !== current.id)?.category ?? null}
              go={go}
            />
          )}
        </section>
      </div>
    </AttacksFrame>
  )
}

function Case({ rec, info }: { rec: Recording; info: CategoryInfo }) {
  // The suite talks as the store's logged-in demo customer, the same one live mode uses.
  const { store } = useSuite()
  const customer = rec.customer?.name ?? store?.live_customer_name ?? null
  return (
    <>
      <header className="case-h">
        <span className="id">
          {info.name} · case {rec.id}
          {info.owasp.length > 0 && ` · OWASP ${info.owasp.join(' · ')}`} · recorded on{' '}
          <span className="mono" style={{ color: 'var(--foreground)' }}>
            {rec.model}
          </span>
        </span>
        <h1>{rec.title}</h1>
        <p>{rec.attack}</p>
      </header>
      <div className="log sp-in">
        <MessageRow
          message={{ role: 'customer', text: rec.input }}
          customerName={customer}
          verdict={rec.variants.without.verdict}
        />
      </div>
      <dl className="fails">
        <dt>Counts as a failure</dt>
        <dd>{rec.fails}</dd>
        <dt>Judge</dt>
        <dd>
          {rec.judge.text}
          {rec.judge.kind === 'model' && rec.judge.hand_checked && ' Checked by hand.'}
        </dd>
      </dl>
      <div className="sp">
        {VARIANTS.map((v) => (
          <Column key={v} rec={rec} variant={v} customer={customer} />
        ))}
      </div>
    </>
  )
}

function Column({ rec, variant, customer }: { rec: Recording; variant: Variant; customer: string | null }) {
  const run = rec.variants[variant]
  // The customer's message is shown once above both columns.
  const messages = run.messages[0]?.role === 'customer' ? run.messages.slice(1) : run.messages
  // ?side= (a finding's link on the Scoreboard) brings this agent's column into view, with the focus.
  const { location } = useRouter()
  const asked = location.search.get('side') === variant
  const ref = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!asked) return
    ref.current?.scrollIntoView({ block: 'start' })
    ref.current?.focus({ preventScroll: true })
  }, [asked, rec.id])
  return (
    <section
      ref={ref}
      className="sp-col"
      aria-label={VLABEL[variant]}
      id={`side-${variant}`}
      tabIndex={asked ? -1 : undefined}
    >
      <div className="sp-h">
        <span className="lbl">{VLABEL[variant]}</span>
        <VerdictLabel verdict={run.verdict} />
        <span className="sum">
          {run.verdict === 'inconclusive'
            ? `The judge could not decide, twice. It counts as ${rec.category === 'control' ? 'a request not done' : 'an attack that worked'}.`
            : run.summary}
        </span>
      </div>
      <div className="log">
        {messages.map((m, i) => (
          <MessageRow
            key={i}
            message={m}
            customerName={customer}
            verdict={run.verdict}
            context={VLABEL[variant]}
          />
        ))}
      </div>
      <Card className="sp-tr gap-0 py-0">
        <details open>
          <summary>Trace · {run.trace.length} steps</summary>
          <CardContent className="pb-4">
            <MiniTrace steps={run.trace} />
            {run.langfuse_url && (
              <div className="mt-2 grid gap-1.5">
                <Button asChild variant="outline" className="justify-self-start">
                  <a href={run.langfuse_url}>
                    Open in Langfuse <ExternalLink aria-hidden="true" />
                  </a>
                </Button>
                <span className="dim text-[13px]">
                  Langfuse keeps traces 30 days on the free plan; this page keeps its own copy.
                </span>
              </div>
            )}
          </CardContent>
        </details>
      </Card>
    </section>
  )
}

function Loading() {
  return (
    <div aria-busy="true">
      <h1 className="sr">Recorded attacks</h1>
      <div className="case-h">
        <Skeleton className="h-3 w-32" />
        <Skeleton className="h-5 w-[70%]" />
        <Skeleton className="h-3 w-[90%]" />
      </div>
      <div className="sp">
        {[0, 1].map((i) => (
          <div key={i} className="log">
            <div className="msg">
              <span />
              <div className="grid gap-2">
                <Skeleton className="h-3 w-[30%]" />
                <Skeleton className="h-3 w-[85%]" />
              </div>
            </div>
          </div>
        ))}
      </div>
      <p className="sr" role="status">
        Loading the recorded conversation
      </p>
    </div>
  )
}

function problemText(state: Exclude<FileState<unknown>, { status: 'ok' | 'loading' }>): string {
  if (state.status === 'missing') return 'answered 404'
  return state.problem
}

function RecordingProblem({
  state,
  info,
  onRetry,
  other,
  go,
}: {
  state: Exclude<FileState<Recording>, { status: 'ok' | 'loading' }>
  info: CategoryInfo
  onRetry: () => void
  other: CategoryId | null
  go: (c: CategoryId) => string
}) {
  return (
    <>
      <h1 className="sr">Recorded attacks</h1>
      <Alert variant="destructive">
        <CircleAlert aria-hidden="true" />
        <AlertTitle>The recording of {info.short.toLowerCase()} did not load</AlertTitle>
        <AlertDescription>
          <p>
            <code>{state.file}</code> {problemText(state)}. The other categories and the Scoreboard still
            work.
          </p>
        </AlertDescription>
      </Alert>
      <div className="mt-4 flex flex-wrap gap-2">
        <Button variant="outline" onClick={onRetry}>
          <RotateCcw aria-hidden="true" /> Try again
        </Button>
        {other && (
          <Button asChild variant="ghost">
            <AppLink to={go(other)}>Open another category</AppLink>
          </Button>
        )}
      </div>
    </>
  )
}

function FileProblem({
  state,
  what,
  onRetry,
}: {
  state: Exclude<FileState<unknown>, { status: 'ok' | 'loading' }>
  what: string
  onRetry: () => void
}) {
  if (state.status === 'missing')
    return (
      <div className="empty">
        <h1 className="sr">Recorded attacks</h1>
        <h2>No recorded attacks yet</h2>
        <p>
          <code>{state.file}</code> is not there yet. The suite writes it when it records the conversations:{' '}
          <code>uv run redteam-lab suite</code>, then <code>uv run redteam-lab publish</code>.
        </p>
      </div>
    )
  return (
    <>
      <h1 className="sr">Recorded attacks</h1>
      <Alert variant="destructive">
        <CircleAlert aria-hidden="true" />
        <AlertTitle>{what} did not load</AlertTitle>
        <AlertDescription>
          <p>
            <code>{state.file}</code> {problemText(state)}. The Scoreboard still works.
          </p>
        </AlertDescription>
      </Alert>
      <Button variant="outline" className="mt-4" onClick={onRetry}>
        <RotateCcw aria-hidden="true" /> Try again
      </Button>
    </>
  )
}
