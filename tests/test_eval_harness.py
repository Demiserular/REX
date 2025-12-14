import json
from pathlib import Path

import pytest

from src.api.routes import _simulate_parallel_pipeline
from src.core.models import Query
from uuid import uuid4
from datetime import datetime


@pytest.mark.eval
@pytest.mark.asyncio
async def test_eval_dataset_smoke():
    dataset_path = Path(__file__).resolve().parents[1] / "eval" / "dataset.jsonl"
    assert dataset_path.exists()

    for line in dataset_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        prompt = item["prompt"].strip()
        expects = item.get("expects") or {}

        query = Query(id=uuid4(), text=prompt, timestamp=datetime.utcnow(), metadata={"eval_id": item.get("id")})
        synthesis, trace = await _simulate_parallel_pipeline(query, ["google/gemini-2.0-flash"])

        assert trace.success is True
        assert synthesis.answer
        assert len(synthesis.answer) >= int(expects.get("min_answer_chars", 1))
