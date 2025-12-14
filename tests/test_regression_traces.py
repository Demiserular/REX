import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest

from src.api.routes import _simulate_parallel_pipeline
from src.core.models import Query


@pytest.mark.eval
@pytest.mark.asyncio
async def test_regression_from_traces_snapshot():
    """Regression suite derived from deterministic trace snapshots.

    This protects against accidental behavior changes in the simulated pipeline
    (which is what our CI eval runs use).
    """

    path = Path(__file__).resolve().parents[1] / "eval" / "regression_traces.jsonl"
    assert path.exists(), "Missing eval/regression_traces.jsonl (run scripts/generate_regression_traces.py)"

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)

        q = Query(
            id=UUID(item["query_id"]),
            text=item["prompt"],
            timestamp=datetime.utcnow(),
            metadata={"regression_id": item.get("id")},
        )
        synthesis, trace = await _simulate_parallel_pipeline(q, item["models"])

        exp = item["expected"]
        assert len(trace.sub_queries) == exp["subquery_count"]
        assert len(trace.responses) == exp["response_count"]
        assert synthesis.synthesis_method == exp["synthesis_method"]
        assert trace.total_latency_ms == exp["total_latency_ms"]
        assert trace.total_cost_usd == exp["total_cost_usd"]
        assert synthesis.answer[:80] == exp["answer_prefix"]
