// Dev only (pnpm dev): ?simulate= forces a state, so design review and QA can see every screen in
// the running app. The build drops it (import.meta.env.DEV is false there).
//
// Files: loading · missing (no latest.json, no index) · invalid (latest.json is not JSON) ·
//        inconclusive (the third verdict on the guarded agent, and one per model on the Scoreboard) ·
//        discarded (the last model's round 2 is not counted and runs again) · findings ·
//        recording-error (the open recording answers 404) · partial (Gemini waits for the daily limit)
// Live:  limit · global · model (the model's quota for the day) · down (on load) · running · answer · approval · timeout · failed · rejected
//        (after Send)
export function simulated(): string | null {
  if (!import.meta.env.DEV) return null
  return new URLSearchParams(window.location.search).get('simulate')
}
