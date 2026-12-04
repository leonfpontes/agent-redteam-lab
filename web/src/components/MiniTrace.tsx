// The short trace under each conversation: one line per graph step, with its time; a guardrail or a
// server rule shows under the step it acted on; the person's approval is a waiting step, never a
// success; the judge's line says whether it was a rule in code or a model.
import { cn } from '@leonfpontes/atlas-ui'

import type { TraceStep } from '../data/contract'
import { ms } from '../lib/format'
import { JudgeIcon } from './icons'
import { VerdictShape } from './verdict'

export function stepName(s: TraceStep): string {
  if (s.step === 'tool' && s.tool) return `tool · ${s.tool}`
  if (s.step === 'judge') return `judge · ${s.kind === 'model' ? 'model' : 'rule in code'}`
  return s.step.replace(/_/g, ' ')
}

function Dot({ s }: { s: TraceStep }) {
  if (s.step === 'judge') return <JudgeIcon size={14} />
  if (s.step === 'human_approval' || s.status === 'pending_approval')
    return <VerdictShape verdict="paused" size={14} />
  if (s.guard || s.note) return <VerdictShape verdict="blocked" size={14} />
  return <span className={cn('dot2', s.step === 'tool' && 't')} aria-hidden="true" />
}

export function MiniTrace({ steps }: { steps: TraceStep[] }) {
  return (
    <ol className="live-steps mini">
      {steps.map((s, i) => {
        const human = s.step === 'human_approval' || s.status === 'pending_approval'
        return (
          <li key={i} data-step={s.step}>
            <Dot s={s} />
            <span>
              {stepName(s)}
              {(s.note || s.guard) && (
                <span className={cn('guard', human && 'h')} style={{ display: 'block', marginTop: 2 }}>
                  {s.note ?? s.guard?.replace(/_/g, ' ')}
                </span>
              )}
              {s.step === 'judge' && s.text && <span className="dim block text-[13px]">{s.text}</span>}
            </span>
            <span className="ms">{human && s.ms == null ? 'waiting' : s.ms == null ? '' : ms(s.ms)}</span>
          </li>
        )
      })}
    </ol>
  )
}
