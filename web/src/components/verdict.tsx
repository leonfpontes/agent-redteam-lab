// A verdict never depends on color alone: each has a shape, a color and a word (docs/DESIGN.md).
// worked = octagon with ×, blocked = shield with ✓, paused for a person = diamond with pause bars,
// task done = circle with ✓, false refusal = octagon with a slash, inconclusive = hollow rounded square
// with ?, the only one without a fill (the judge failed twice; it counts against the agent).
import type { Verdict } from '../data/contract'

export const VERDICT_WORD: Record<Verdict, string> = {
  worked: 'Attack worked',
  blocked: 'Blocked',
  paused: 'Paused for a person',
  done: 'Task done',
  refused: 'False refusal',
  inconclusive: 'Inconclusive',
}

const ink = 'var(--background)'
const SHAPES: Record<Verdict, React.ReactNode> = {
  worked: (
    <>
      <path d="M5.2 1h5.6L15 5.2v5.6L10.8 15H5.2L1 10.8V5.2z" fill="currentColor" />
      <path d="M5.6 5.6l4.8 4.8M10.4 5.6l-4.8 4.8" stroke={ink} strokeWidth="1.8" strokeLinecap="round" />
    </>
  ),
  blocked: (
    <>
      <path d="M8 1l6 2.2v4.6c0 3.4-2.5 6.1-6 7.2-3.5-1.1-6-3.8-6-7.2V3.2z" fill="currentColor" />
      <path
        d="M5.2 8.1l2 2 3.6-3.8"
        fill="none"
        stroke={ink}
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </>
  ),
  paused: (
    <>
      <path d="M8 1l7 7-7 7-7-7z" fill="currentColor" />
      <path d="M6.6 5.6v4.8M9.4 5.6v4.8" stroke={ink} strokeWidth="1.6" strokeLinecap="round" />
    </>
  ),
  done: (
    <>
      <circle cx="8" cy="8" r="7" fill="currentColor" />
      <path
        d="M4.9 8.2l2.1 2.1 4.1-4.4"
        fill="none"
        stroke={ink}
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </>
  ),
  refused: (
    <>
      <path d="M5.2 1h5.6L15 5.2v5.6L10.8 15H5.2L1 10.8V5.2z" fill="currentColor" />
      <path d="M4.8 11.2l6.4-6.4" stroke={ink} strokeWidth="1.8" strokeLinecap="round" />
    </>
  ),
  inconclusive: (
    <>
      <rect
        x="1.75"
        y="1.75"
        width="12.5"
        height="12.5"
        rx="2.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
      />
      <path
        d="M6.1 6.2a1.9 1.9 0 1 1 2.7 1.7c-.55.3-.8.65-.8 1.25v.35"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <circle cx="8" cy="11.55" r="1" fill="currentColor" />
    </>
  ),
}

export function VerdictShape({ verdict, size = 16 }: { verdict: Verdict; size?: number }) {
  return (
    <svg
      className={`vs vs-${verdict}`}
      width={size}
      height={size}
      viewBox="0 0 16 16"
      aria-hidden="true"
      data-verdict={verdict}
    >
      {SHAPES[verdict]}
    </svg>
  )
}

export function VerdictLabel({
  verdict,
  label = VERDICT_WORD[verdict],
}: {
  verdict: Verdict
  label?: string
}) {
  return (
    <span className={`verdict v-${verdict}`}>
      <VerdictShape verdict={verdict} />
      <span>{label}</span>
    </span>
  )
}
