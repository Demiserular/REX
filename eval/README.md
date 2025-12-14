# Eval harness (minimal)

This folder contains a tiny, deterministic evaluation dataset that can be run without external network calls.

- Dataset: `eval/dataset.jsonl`
- Run: `python -m pytest -m eval`

## Regression snapshots

`eval/regression_traces.jsonl` stores a small snapshot of expected properties derived from deterministic simulated traces.

- Generate/refresh: `python scripts/generate_regression_traces.py`
- Validate: `python -m pytest -m eval`

This is intentionally strict and is meant to catch accidental behavior changes.

## Test-gated improvements

If you run any “self-improvement” step locally, you can gate it with:

`python scripts/run_improvement_gated.py -- <your command>`

This runs eval before and after, and fails if the score drops.

Notes:

- The current eval uses the simulated pipeline so it is stable in CI.
- As the project matures, this can be expanded to run real provider calls behind an explicit opt-in flag.
