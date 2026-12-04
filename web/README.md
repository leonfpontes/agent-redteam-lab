# web: the static demo

Three pages, all read from the suite's files (contract in [docs/results-contract.md](../docs/results-contract.md)):

- **Attacks**: one recorded case per category, the same customer message sent to the agent without
  and with guardrails, side by side, each with its short trace.
- **Scoreboard**: how often the attacks worked, per category and per model, from `results/latest.json`.
- **Live**: the guarded agent on the live API (`docs/api.md`), within the daily limits.

Until the suite writes `evals/results/latest.json` and `evals/recordings/`, the demo reads
`evals/results/example/` and shows the "Example data" band. The e2e always builds with the
example files (`DEMO_DATA=example`), so its checks do not change with each published round; the
real files are opened with the page's own parser in `src/data/real-files.test.ts`.

```bash
pnpm install
PORT=5180 pnpm dev                    # the demo on 127.0.0.1, with /v1 sent to REDTEAM_API (default :8787)
pnpm check                            # types, format, unit and screen tests, a local build
E2E_PORT=4480 pnpm e2e                # the built demo in Chromium, desktop and Pixel 7
VITE_API_URL=https://… pnpm build     # the build for the host, with the live API's address
```

`pnpm build` fails without `VITE_API_URL` (an https origin, no path): a published demo without it
would call `/v1` on its own host, where there is no API, and Live would be down for everyone.
`pnpm build:local` (`DEMO_API=local`) builds without it, for a build that stays on this machine.

In `pnpm dev`, `?simulate=` forces a state so every screen can be reviewed in the running demo:
`loading`, `missing`, `invalid`, `recording-error`, `partial` (Scoreboard, Gemini view), `inconclusive`, `discarded` (Gemini view), `findings`, and on
Live `limit`, `global`, `model`, `down`, `running`, `answer`, `approval`, `timeout`, `failed`, `rejected`. The build leaves it out.

Every server takes its own port and fails on a busy one. Numbers never live in the code: a test
(`src/prototype-values.test.ts`) fails if a value from the design prototype shows up in it.
