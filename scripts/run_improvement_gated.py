"""Run a command and require that evaluation doesn't get worse.

This is a lightweight, dependency-free "test gate" for the improvement loop.

How it works:
- Runs the deterministic eval harness (no network calls) and computes a simple score.
- Runs a user-provided command (e.g. a self-improvement cycle, refactor, etc.).
- Runs eval again and fails if the score got worse.

Examples (Windows PowerShell, from recursion/):
- python scripts/run_improvement_gated.py -- python -m pytest -m eval
- python scripts/run_improvement_gated.py -- python -c "print('do changes here')"

Notes:
- This does not assume the heavy self-improvement dependencies are installed.
- CI already runs eval tests; this script is for an explicit local workflow.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from src.api.routes import _simulate_parallel_pipeline
from src.core.models import Query


def _load_dataset() -> list[dict]:
    dataset_path = Path(__file__).resolve().parents[1] / "eval" / "dataset.jsonl"
    items: list[dict] = []
    for line in dataset_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        items.append(json.loads(line))
    return items


async def _score_eval() -> dict:
    items = _load_dataset()
    passed = 0

    for item in items:
        prompt = (item.get("prompt") or "").strip()
        expects = item.get("expects") or {}
        min_chars = int(expects.get("min_answer_chars", 1))

        q = Query(id=uuid4(), text=prompt, timestamp=datetime.utcnow(), metadata={"eval_id": item.get("id")})
        synthesis, trace = await _simulate_parallel_pipeline(q, ["google/gemini-2.0-flash"])

        ok = bool(trace.success) and bool(synthesis.answer) and len(synthesis.answer) >= min_chars
        passed += 1 if ok else 0

    return {
        "total": len(items),
        "passed": passed,
        "score": passed / max(1, len(items)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", action="store_true", help="Only print baseline eval score and exit")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to run after the baseline. Use '--' before the command.")
    args = parser.parse_args()

    before = asyncio.run(_score_eval())
    print(json.dumps({"phase": "before", **before}, indent=2))

    if args.baseline:
        return 0

    cmd = args.cmd
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]

    if not cmd:
        print("No command provided. Example: python scripts/run_improvement_gated.py -- python -m pytest -m eval")
        return 2

    result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"Command failed with code {result.returncode}")
        return result.returncode

    after = asyncio.run(_score_eval())
    print(json.dumps({"phase": "after", **after}, indent=2))

    if after["score"] < before["score"]:
        print("Eval score got worse. Rejecting change.")
        return 1

    print("Eval score is unchanged or improved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
