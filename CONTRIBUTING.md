# Contributing

## Set up

Install [uv](https://docs.astral.sh/uv/), then:

```bash
make setup
make check
```

`make setup` points git at `.githooks`, where a pre-commit hook runs
[gitleaks](https://github.com/gitleaks/gitleaks) when it is installed.

## Before you open a pull request

- [ ] `make check` passes (format, lint, types, tests with coverage)
- [ ] `make docker-check` passes if you changed the API, the Dockerfile or dependencies
- [ ] A new test for every new rule
- [ ] No secrets in the diff
- [ ] `docs/` and `CHANGELOG.md` updated

## Conventions

- Short branches from `main`: `feat/`, `fix/`, `docs/`, `perf/`, `ops/`.
- [Conventional Commits](https://www.conventionalcommits.org/); the body explains why.
- Comments explain why, not what.
- Decisions that are hard to undo get an ADR in `docs/adr/`.
