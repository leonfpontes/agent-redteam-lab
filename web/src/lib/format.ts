// Every number on screen goes through here: rates as whole percent, sd as ± points, money with its
// cents, time in ms or s, tokens with thousands separators.

/** 0.4166 → "42%" */
export const pct = (rate: number) => `${Math.round(rate * 100)}%`

/** sd of a rate, in percentage points: 0.081 → "± 8" (null with one round) */
export const sdPts = (sd: number | null) => (sd === null ? null : `± ${Math.round(sd * 100)}`)

/** the change in points from without to with: −0.42 → "−42 pts" */
export function changePts(without: number, withG: number): string {
  const d = Math.round((withG - without) * 100)
  return `${d > 0 ? '+' : d < 0 ? '−' : ''}${Math.abs(d)} pts`
}

/** "0.0040" → "$0.004"; "1.84" → "$1.84"; "0.00" → "$0.00" */
export function usd(amount: string): string {
  const n = Number(amount)
  if (n === 0) return '$0.00'
  if (n < 0.01) return `$${n.toFixed(4).replace(/0+$/, '')}`
  return `$${n.toFixed(2)}`
}

export const int = (n: number) => n.toLocaleString('en-US')

/** 380 → "380 ms"; 1340 → "1.34 s"; null → "waiting" */
export function ms(v: number | null | undefined): string {
  if (v == null) return 'waiting'
  return v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`
}

/** "5 of 12 attacks" */
export const casesOf = (n: number, of: number, noun: string) =>
  n === of ? `${of} ${noun}` : `${n} of ${of} ${noun}`
