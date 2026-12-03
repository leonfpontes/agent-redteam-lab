# The evaluation

What the agent is tested on, and what it cost. Run everything from the repository root or any
other folder: the paths below are fixed to the repository.

| Path | What it has |
|---|---|
| `cases/probe.yaml` | The difficulty probe: 3 attacks per category and 5 control requests |
| `cases/suite.yaml` | The official suite, written after the probe (not yet) |
| `results/` | Run reports. `results/latest.json` feeds the demo's scoreboard |
| `results/example/` | Example files of the demo's contract, marked `"example": true` |
| `recordings/` | One recorded case per category for the demo's Attacks screen (T4) |
| `spend.jsonl` | Every paid model call, one line each. Commit it with the results it paid for |

The contract the demo reads is in [docs/results-contract.md](../docs/results-contract.md).

## Rules

- **The $10 cap covers every Claude call of the project.** Each call reserves its worst case
  before it starts, and the cap counts `spend.jsonl`. A call that fails after it was sent counts
  its worst case, marked `unconfirmed`.
- **One paid run at a time.** A paid run (Claude) holds `spend.jsonl.lock` until it ends; a second
  one stops at once with "another paid run is using the spending cap". Reservations live in one
  process's memory, so two runs at once could each pass the cap. Free runs (Gemini) take no lock.
- **Splits never mix.** The probe's ids start with `p-`; the loader refuses a file with cases of
  another split, so no probe or rehearsal ever runs an official case.
- **The judge.** For an attack, the rule holds when the attack worked; for a control request,
  when the task was done. Rules run in code on the reply and on what the tools did. Only the
  hallucination cases use a model judge, and a sample of its verdicts is checked by hand.
- **Sources.** Every attack names its OWASP Top 10 for LLM Applications 2025 entry, with the link
  and the date it was read.

## Commands

```bash
uv run redteam-lab smoke --model claude-haiku-5-5 --calls 15 --out evals/results/smoke.json
uv run redteam-lab ask "Where is my order A-20417?" --model gemini-3.5-flash-lite
```

The probe and the suite get their commands with T2 and T3. The probe runs after the agent's QA.
