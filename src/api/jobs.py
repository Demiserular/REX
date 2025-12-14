import asyncio
import os
from datetime import datetime
from uuid import uuid4

import json
from rq import Queue, get_current_job
from redis import Redis

# Avoid importing routes at module import time (circular import).

redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
redis_conn = Redis.from_url(redis_url)
queue = Queue(connection=redis_conn)


def process_run_job(query_dict, models, api_key=None, webhook_url=None):
    # Synchronous wrapper to run async pipeline inside an RQ worker
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    from ..core.models import Query

    query = Query(
        id=query_dict.get("id", str(uuid4())),
        text=query_dict.get("text", ""),
        timestamp=datetime.utcnow(),
        metadata=query_dict.get("metadata", {}) or {}
    )

    # Call the coroutine and return results
    try:
        # import here to avoid circular import
        from ..providers import get_gemini_key
        from .routes import _real_parallel_pipeline, _simulate_parallel_pipeline

        gemini_key = get_gemini_key(api_key)
        if gemini_key:
            synthesis, trace = loop.run_until_complete(
                _real_parallel_pipeline(query, models, api_key=gemini_key, emit_partial=None)
            )
        else:
            synthesis, trace = loop.run_until_complete(
                _simulate_parallel_pipeline(query, models, emit_partial=None)
            )
        # Serialize result for storage/return; use Pydantic model to JSON
        result = {
            "synthesis": synthesis.model_dump(),
            "trace": trace.model_dump(),
        }

        # If cache_key present save result to Redis cache
        try:
            cache_key = query_dict.get('cache_key') if isinstance(query_dict, dict) else None
            if cache_key and redis_conn:
                redis_conn.setex(cache_key, 60 * 60 * 24, json.dumps(result))
        except Exception:
            pass

        # Publish job completion event to Redis pubsub
        try:
            job = get_current_job()
            job_id = job.id if job else str(uuid4())
            payload = {
                "type": "job_completed",
                "job_id": job_id,
                "query_id": str(query.id),
                "result": result
            }
            redis_conn.publish("job_events", json.dumps(payload))
        except Exception:
            # Best-effort; don't break the job result
            pass

        # Fire webhook if provided (best-effort)
        if webhook_url:
            try:
                import requests
                requests.post(webhook_url, json={"type": "job_completed", "job_id": job_id, "query_id": str(query.id), "result": result}, timeout=8)
            except Exception:
                pass

        return result
    finally:
        loop.close()


if __name__ == "__main__":
    print("RQ job module")
