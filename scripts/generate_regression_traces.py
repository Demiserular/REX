"""Generate a tiny deterministic regression dataset from simulated traces.

This intentionally uses the simulated pipeline (no network) so that:
- it is stable in CI
- it can be used to detect accidental behavior changes

It writes `eval/regression_traces.jsonl`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from src.api.routes import _simulate_parallel_pipeline
from src.core.models import Query


FIXTURES = [
    {
        "id": "reg-1",
        "query_id": "00000000-0000-4000-8000-000000000001",
        "prompt": "Explain how request timeouts prevent cascading failures.",
        "models": ["google/gemini-2.0-flash"],
    },
    {
        "id": "reg-2",
        "query_id": "00000000-0000-4000-8000-000000000002",
        "prompt": "What is distributed tracing and why is it useful?",
        "models": ["google/gemini-2.0-flash"],
    },
]


async def _one(item: dict) -> dict:
    q = Query(
        id=UUID(item["query_id"]),
        text=item["prompt"],
        timestamp=datetime.utcnow(),
        metadata={"regression_id": item["id"]},
    )
    synthesis, trace = await _simulate_parallel_pipeline(q, item["models"])

    expected = {
        "subquery_count": len(trace.sub_queries),
        "response_count": len(trace.responses),
        "synthesis_method": synthesis.synthesis_method,
        "total_latency_ms": trace.total_latency_ms,
        "total_cost_usd": trace.total_cost_usd,
        "answer_prefix": synthesis.answer[:80],
    }

    return {
        "id": item["id"],
        "query_id": item["query_id"],
        "prompt": item["prompt"],
        "models": item["models"],
        "expected": expected,
    }


async def main() -> None:
    out_path = Path(__file__).resolve().parents[1] / "eval" / "regression_traces.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    items = [await _one(i) for i in FIXTURES]
    out_path.write_text("\n".join(json.dumps(i, sort_keys=True) for i in items) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
