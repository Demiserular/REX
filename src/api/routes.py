import asyncio
import os
import random
import time
from collections import deque
from datetime import datetime
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple
from uuid import UUID, uuid4
from contextlib import contextmanager
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi import BackgroundTasks
from pydantic import BaseModel, Field, UUID4

from ..core.models import ExecutionTrace, ModelResponse, Query, SubQuery, SynthesizedAnswer
from ..providers import classify_error_text, configure_gemini, get_gemini_key, select_gemini_client
from fastapi import Request, Header
import importlib
import redis.asyncio as aioredis
import json as _json
import hashlib
import aiohttp

# Optional RQ job support
try:
    from rq import Queue
    from redis import Redis
    from ..api.jobs import process_run_job, redis_url
    redis_conn = Redis.from_url(os.getenv('REDIS_URL', redis_url))
    rq_queue = Queue(connection=redis_conn)
except Exception:
    rq_queue = None
    process_run_job = None
    # Create fallback Redis client for caching if redis isn't configured earlier
    try:
        import redis
        redis_conn = redis.Redis.from_url(os.getenv('REDIS_URL', 'redis://localhost:6379/0'))
    except Exception:
        redis_conn = None

load_dotenv()

app = APIRouter()

PIPELINE_TEMPERATURE = 0.7
PIPELINE_MAX_TOKENS = 150


@contextmanager
def _otel_span(name: str, attributes: Optional[Dict[str, Any]] = None):
    try:
        from opentelemetry import trace
    except Exception:
        yield None
        return

    tracer = trace.get_tracer("rex")
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for k, v in attributes.items():
                try:
                    span.set_attribute(k, v)
                except Exception:
                    continue
        yield span

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, event_type: str, data: dict):
        for connection in self.active_connections:
            await connection.send_json({"type": event_type, "data": data})

manager = ConnectionManager()


def _client_hash(client_id: str) -> str:
    # Avoid putting raw client IDs into metrics labels.
    return hashlib.sha256(client_id.encode("utf-8")).hexdigest()[:12]


class _TokenBucketRateLimiter:
    def __init__(self) -> None:
        self._buckets: Dict[str, Tuple[float, float]] = {}
        self._lock = asyncio.Lock()
        self._limits_cache_env: str = ""
        self._limits_cache: Dict[str, Tuple[float, float]] = {}

    def _default_limits(self) -> Tuple[float, float]:
        qps = float(_env_int_or("REX_CLIENT_QPS", 3))
        burst = float(_env_int_or("REX_CLIENT_BURST", 6))
        return max(0.1, qps), max(1.0, burst)

    def _limits_for(self, client_id: str) -> Tuple[float, float]:
        raw = (os.getenv("REX_CLIENT_LIMITS_JSON") or "").strip()
        if raw and raw != self._limits_cache_env:
            try:
                parsed = _json.loads(raw)
                out: Dict[str, Tuple[float, float]] = {}
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        if not isinstance(k, str) or not isinstance(v, dict):
                            continue
                        qps = float(v.get("qps", 0))
                        burst = float(v.get("burst", 0))
                        if qps > 0 and burst > 0:
                            out[k] = (qps, burst)
                self._limits_cache = out
                self._limits_cache_env = raw
            except Exception:
                self._limits_cache = {}
                self._limits_cache_env = raw

        if client_id in self._limits_cache:
            return self._limits_cache[client_id]
        return self._default_limits()

    async def allow(self, client_id: str) -> bool:
        qps, burst = self._limits_for(client_id)
        now = time.monotonic()
        async with self._lock:
            tokens, last = self._buckets.get(client_id, (burst, now))
            elapsed = max(0.0, now - last)
            tokens = min(burst, tokens + elapsed * qps)
            if tokens < 1.0:
                self._buckets[client_id] = (tokens, now)
                return False
            tokens -= 1.0
            self._buckets[client_id] = (tokens, now)
            return True


_rate_limiter = _TokenBucketRateLimiter()


class RunQueryRequest(BaseModel):
    """Incoming payload for a demo query run."""

    query: str = Field(..., min_length=3, description="User's natural language query")
    models: List[str] = Field(default_factory=lambda: ["google/gemini-2.0-flash"], description="Models to fan out to")
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Arbitrary client metadata")


class RunQueryResponse(BaseModel):
    """Serialized response payload returned to the frontend."""

    query_id: UUID4
    answer: str
    confidence: float
    uncertainty: float
    total_latency_ms: float
    total_cost_usd: float
    models_used: List[str]
    trace: ExecutionTrace


class MetricsResponse(BaseModel):
    """Lightweight system metrics surfaced in the UI."""

    queries_processed: int
    queries_per_second: float
    p95_latency_ms: float
    p50_latency_ms: float
    tokens_per_min: int
    cumulative_cost: float
    weighted_p95_ms: float = 0.0


class _MetricsTracker:
    """Tracks rolling-window metrics for demo purposes."""

    def __init__(self, window_seconds: int = 120):
        self.window_seconds = window_seconds
        self._events: Deque[Tuple[datetime, float, int]] = deque(maxlen=512)
        self.total_queries = 0
        self.total_cost = 0.0

    def record(self, latency_ms: float, tokens_used: int, cost_usd: float) -> None:
        now = datetime.utcnow()
        self.total_queries += 1
        self.total_cost += cost_usd
        self._events.append((now, latency_ms, tokens_used))
        self._prune(now)

    def snapshot(self) -> MetricsResponse:
        now = datetime.utcnow()
        self._prune(now)
        recent = [event for event in self._events if (now - event[0]).total_seconds() <= 60]
        latencies = [event[1] for event in recent]
        tokens = [event[2] for event in recent]

        qps = len(recent) / 60 if recent else 0.0
        p50 = _percentile(latencies, 0.5)
        p95 = _percentile(latencies, 0.95)
        tokens_per_min = int(sum(tokens))

        return MetricsResponse(
            queries_processed=self.total_queries,
            queries_per_second=round(qps, 3),
            p95_latency_ms=p95,
            p50_latency_ms=p50,
            tokens_per_min=tokens_per_min,
            cumulative_cost=round(self.total_cost, 4)
        )

    def _prune(self, now: datetime) -> None:
        while self._events and (now - self._events[0][0]).total_seconds() > self.window_seconds:
            self._events.popleft()


metrics_tracker = _MetricsTracker()

# Default model weights (used by UI and weighted aggregates)
MODEL_WEIGHTS: Dict[str, float] = {
    "google/gemini-2.0-flash": 1.0,
}

_redis_subscriber_task = None


@app.post("/api/run", response_model=RunQueryResponse)
async def run_query(
    request: RunQueryRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    x_gemini_key: Optional[str] = Header(None),
    x_client_id: Optional[str] = Header(None, alias="X-Client-Id"),
) -> RunQueryResponse:
    """Run real LLM queries via Gemini (direct) and return metrics."""

    models = request.models or ["google/gemini-2.0-flash"]
    if not models:
        raise HTTPException(status_code=400, detail="At least one model must be provided")

    query = Query(
        id=uuid4(),
        text=request.query.strip(),
        timestamp=datetime.utcnow(),
        metadata=request.metadata or {}
    )

    client_id = (x_client_id or http_request.headers.get("X-Workspace-Id") or "default").strip() or "default"
    client_tag = _client_hash(client_id)

    with _otel_span(
        "api.run_query",
        {
            "query.id": str(query.id),
            "models.count": len(models),
            "cache.enabled": _cache_enabled(),
            "client.id": client_id,
            "client.tag": client_tag,
        },
    ):
        if not await _rate_limiter.allow(client_id):
            try:
                from ..utils.metrics import client_rate_limited_total

                client_rate_limited_total.labels(client=client_tag).inc()
            except Exception:
                pass

            await manager.broadcast(
                "query_rate_limited",
                {"query_id": str(query.id), "client": client_tag, "detail": "rate_limited"},
            )
            raise HTTPException(status_code=429, detail="Rate limit exceeded for client")

        try:
            from ..utils.metrics import client_requests_total

            client_requests_total.labels(client=client_tag).inc()
        except Exception:
            pass

        await manager.broadcast("query_started", {"query_id": str(query.id), "text": query.text})

        # Cache lookup
        cache_key = _payload_key(query, models, request.metadata, client_id=client_id)
        if _cache_enabled() and 'redis_conn' in globals() and redis_conn is not None:
            try:
                cached = redis_conn.get(cache_key)
                if cached:
                    # respond from cache
                    data = _json.loads(cached)
                    # Emit completion event to connected clients as well
                    await manager.broadcast(
                        "query_completed",
                        {
                            "query_id": str(query.id),
                            "answer": data.get('answer'),
                            "confidence": data.get('confidence'),
                        },
                    )
                    return RunQueryResponse(**data)
            except Exception:
                pass

        # Prefer request header key; else env.
        api_key = get_gemini_key(x_gemini_key)
        if api_key:
            synthesis, trace = await _real_parallel_pipeline(
                query,
                models,
                api_key=api_key,
                emit_partial=lambda payload: manager.broadcast("query_partial", payload),
            )
        else:
            synthesis, trace = await _simulate_parallel_pipeline(
                query,
                models,
                emit_partial=lambda payload: manager.broadcast("query_partial", payload),
            )

        metrics_tracker.record(
            latency_ms=trace.total_latency_ms,
            tokens_used=trace.total_tokens,
            cost_usd=trace.total_cost_usd
        )

        await manager.broadcast(
            "query_completed",
            {
                "query_id": str(query.id),
                "answer": synthesis.answer,
                "confidence": synthesis.confidence
            }
        )

        # Cache the result for quicker rehydration
        result_payload = {
            'query_id': str(query.id),
            'answer': synthesis.answer,
            'confidence': synthesis.confidence,
            'uncertainty': synthesis.uncertainty_score,
            'total_latency_ms': trace.total_latency_ms,
            'total_cost_usd': trace.total_cost_usd,
            'models_used': models,
            'trace': trace.model_dump()
        }
        if _cache_enabled() and 'redis_conn' in globals() and redis_conn is not None:
            try:
                redis_conn.setex(cache_key, _cache_ttl_seconds(), _json.dumps(result_payload))
            except Exception:
                pass

        # Webhook notification if provided
        webhook_url = (request.metadata or {}).get('webhook_url') if request.metadata else None
        if webhook_url:
            background_tasks.add_task(_notify_webhook, webhook_url, result_payload)

        return RunQueryResponse(
            query_id=query.id,
            answer=synthesis.answer,
            confidence=synthesis.confidence,
            uncertainty=synthesis.uncertainty_score,
            total_latency_ms=trace.total_latency_ms,
            total_cost_usd=trace.total_cost_usd,
            models_used=models,
            trace=trace
        )


@app.post("/run", response_model=RunQueryResponse, include_in_schema=False)
async def run_query_legacy(
    request: RunQueryRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    x_gemini_key: Optional[str] = Header(None),
) -> RunQueryResponse:
    """Backward-compatible endpoint for earlier demo scripts."""

    return await run_query(
        request=request,
        http_request=http_request,
        background_tasks=background_tasks,
        x_gemini_key=x_gemini_key,
    )


@app.post("/api/run-async")
async def run_query_async(
    request: RunQueryRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    x_gemini_key: Optional[str] = Header(None),
    x_client_id: Optional[str] = Header(None, alias="X-Client-Id"),
):
    """Enqueue a job to process the run asynchronously via RQ (if available).
    Returns job id to poll for status.
    """

    if rq_queue is None:
        # Fallback: run synchronous and return result (no job queue)
        api_key = get_gemini_key(x_gemini_key)
        query_obj = Query(id=uuid4(), text=request.query.strip(), timestamp=datetime.utcnow(), metadata=request.metadata or {})
        client_id = (x_client_id or http_request.headers.get("X-Workspace-Id") or "default").strip() or "default"
        if api_key:
            synthesis, trace = await _real_parallel_pipeline(
                query_obj,
                request.models or ["google/gemini-2.0-flash"],
                api_key=api_key,
                emit_partial=None,
            )
        else:
            synthesis, trace = await _simulate_parallel_pipeline(
                query_obj,
                request.models or ["google/gemini-2.0-flash"],
                emit_partial=None,
            )
        # If Redis is available send a job event so websocket clients get notified
        try:
            if 'redis_conn' in globals() and redis_conn:
                payload = {"type": "job_completed", "job_id": None, "query_id": str(uuid4()), "result": {"synthesis": synthesis.model_dump(), "trace": trace.model_dump()}}
                redis_conn.publish('job_events', _json.dumps(payload))
        except Exception:
            pass
        # If a webhook is provided, notify via background task
        webhook_url = (request.metadata or {}).get('webhook_url') if request.metadata else None
        result_payload = {"synthesis": synthesis.model_dump(), "trace": trace.model_dump()}
        if webhook_url:
            background_tasks.add_task(
                _notify_webhook,
                webhook_url,
                {"type": "job_completed", "job_id": None, "query_id": str(query_obj.id), "result": result_payload},
            )
        # Cache result
        cache_key = _payload_key(query_obj, request.models or ["google/gemini-2.0-flash"], request.metadata, client_id=client_id)
        if _cache_enabled() and 'redis_conn' in globals() and redis_conn is not None:
            try:
                redis_conn.setex(
                    cache_key,
                    _cache_ttl_seconds(),
                    _json.dumps({"synthesis": synthesis.model_dump(), "trace": trace.model_dump()}),
                )
            except Exception:
                pass
        return {"job_id": None, "result": {"synthesis": synthesis.model_dump(), "trace": trace.model_dump()}}

    try:
        query_obj = Query(id=uuid4(), text=request.query.strip(), timestamp=datetime.utcnow(), metadata=request.metadata or {})
        client_id = (x_client_id or http_request.headers.get("X-Workspace-Id") or "default").strip() or "default"
        cache_key = _payload_key(query_obj, request.models or ["openai/gpt-4"], request.metadata, client_id=client_id)
        # If cache available, return immediate result
        if _cache_enabled() and 'redis_conn' in globals() and redis_conn is not None:
            try:
                cached = redis_conn.get(cache_key)
                if cached:
                    data = _json.loads(cached)
                    return {"job_id": None, "result": data}
            except Exception:
                pass
        query_dict = {"id": str(query_obj.id), "text": request.query.strip(), "metadata": request.metadata or {}, 'cache_key': cache_key}
        webhook_url = (request.metadata or {}).get('webhook_url') if request.metadata else None
        job = rq_queue.enqueue(process_run_job, query_dict, request.models or ["google/gemini-2.0-flash"], x_gemini_key, webhook_url)
        return {"job_id": job.get_id()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/job/{job_id}")
async def job_status(job_id: str):
    """Return job status and result (if available)."""
    if rq_queue is None:
        raise HTTPException(status_code=404, detail="Async jobs not supported (RQ not configured)")

    from rq.job import Job
    job = Job.fetch(job_id, connection=rq_queue.connection)
    status = job.get_status()
    res = None
    if status == 'finished':
        res = job.result
    return {"job_id": job_id, "status": status, "result": res}


@app.get("/api/metrics", response_model=MetricsResponse)
async def get_metrics() -> MetricsResponse:
    """Expose rolling metrics used by the dashboard widgets."""

    snapshot = metrics_tracker.snapshot()
    # Add weighted aggregate info (simple weighted average latency for demo)
    weighted_latency = 0.0
    weight_sum = 0.0
    for model, weight in MODEL_WEIGHTS.items():
        # P95 latency for a model is unavailable in this minimal demo; use overall p95 as placeholder
        weighted_latency += snapshot.p95_latency_ms * weight
        weight_sum += weight
    if weight_sum > 0:
        snapshot_weighted_p95 = round(weighted_latency / weight_sum, 2)
    else:
        snapshot_weighted_p95 = 0.0
    snapshot.weighted_p95_ms = snapshot_weighted_p95
    return snapshot



@app.get("/metrics", response_model=MetricsResponse, include_in_schema=False)
async def get_metrics_legacy() -> MetricsResponse:
    """Backward-compatible alias for the old metrics path."""

    return await get_metrics()


@app.get('/api/model-weights')
async def get_model_weights():
    return MODEL_WEIGHTS


@app.put('/api/model-weights')
async def set_model_weights(weights: Dict[str, float]):
    # Validate weights
    for k, v in weights.items():
        if not isinstance(v, (int, float)) or v < 0:
            raise HTTPException(status_code=400, detail=f"Invalid weight for {k}")
    MODEL_WEIGHTS.update(weights)
    return MODEL_WEIGHTS


async def _real_parallel_pipeline(
    query: Query,
    models: List[str],
    api_key: Optional[str] = None,
    emit_partial: Optional[Callable[[dict], Awaitable[None]]] = None,
) -> Tuple[SynthesizedAnswer, ExecutionTrace]:
    """Execute real LLM calls via Gemini (direct) and measure latency."""

    with _otel_span(
        "orchestrator.real_pipeline",
        {"query.id": str(query.id), "models.count": len(models)},
    ):
        gemini_key = get_gemini_key(api_key)
        if not gemini_key:
            raise HTTPException(status_code=401, detail="Gemini API key required")

        configure_gemini(gemini_key)
        provider = select_gemini_client()

        categories = ["spatial", "color", "logic", "pattern"]
        selected_categories = categories[:2]  # Keep it fast

        sub_queries: List[SubQuery] = []
        for idx, category in enumerate(selected_categories, start=1):
            sub_queries.append(
                SubQuery(
                    id=uuid4(),
                    parent_id=query.id,
                    text=f"Analyze {category} aspects: {query.text[:60]}",
                    category=category,
                    priority=idx,
                )
            )

        responses: List[ModelResponse] = []
        latency_budget: List[float] = []
        total_cost = 0.0

        sub_deadline_ms = _env_int_or("SUBQUERY_DEADLINE_MS", 30000)
        hard_timeout_s = max(1.0, (sub_deadline_ms / 1000.0) + 2.0)

        for sub_query in sub_queries:
            with _otel_span(
                "orchestrator.subquery",
                {
                    "subquery.id": str(sub_query.id),
                    "subquery.category": sub_query.category,
                    "provider": provider.name,
                },
            ):
                sub_start = datetime.utcnow()
                t = asyncio.create_task(
                    provider.fanout(
                        sub_query=sub_query,
                        models=models,
                        api_key=gemini_key,
                        deadline_ms=sub_deadline_ms,
                    )
                )
                try:
                    per_model = await asyncio.wait_for(t, timeout=hard_timeout_s)
                    sub_elapsed_ms = (datetime.utcnow() - sub_start).total_seconds() * 1000
                    latency_budget.append(round(sub_elapsed_ms, 2))
                except asyncio.TimeoutError:
                    try:
                        t.cancel()
                        await asyncio.gather(t, return_exceptions=True)
                    except Exception:
                        pass
                    per_model = [
                        _timeout_model_response(sub_query, model_name, sub_deadline_ms)
                        for model_name in models
                    ]
                    try:
                        from ..utils.metrics import model_call_errors_total, model_calls_total

                        for model_name in models:
                            model_calls_total.labels(provider=provider.name, model=model_name, outcome="error").inc()
                            model_call_errors_total.labels(provider=provider.name, model=model_name, reason="timeout").inc()
                    except Exception:
                        pass
                    latency_budget.append(float(sub_deadline_ms))
                except Exception:
                    # Provider failure: synthesize error responses tagged by taxonomy.
                    per_model = []
                    for model_name in models:
                        per_model.append(
                            ModelResponse(
                                query_id=sub_query.id,
                                model_name=model_name,
                                response_text="Error[provider_error]: provider fanout failed",
                                confidence_score=0.0,
                                latency_ms=0.0,
                                tokens_used=0,
                                cost_usd=0.0,
                                timestamp=datetime.utcnow(),
                            )
                        )
                    try:
                        from ..utils.metrics import model_call_errors_total, model_calls_total

                        for model_name in models:
                            model_calls_total.labels(provider=provider.name, model=model_name, outcome="error").inc()
                            model_call_errors_total.labels(provider=provider.name, model=model_name, reason="provider_error").inc()
                    except Exception:
                        pass
                    per_sub_latencies = [r.latency_ms for r in per_model]
                    latency_budget.append(max(per_sub_latencies) if per_sub_latencies else 0.0)

                responses.extend(per_model)
                total_cost += sum(r.cost_usd for r in per_model)

                if emit_partial is not None:
                    best: Optional[ModelResponse]
                    try:
                        best = max(per_model, key=lambda r: r.confidence_score)
                    except Exception:
                        best = per_model[0] if per_model else None

                    partial_answer_snippet = best.response_text[:160] if best else ""
                    completed_subqueries = len({str(r.query_id) for r in responses})
                    partial = {
                        "query_id": str(query.id),
                        "subquery_id": str(sub_query.id),
                        "category": sub_query.category,
                        "completed_subqueries": completed_subqueries,
                        "total_subqueries": len(sub_queries),
                        "responses_so_far": len(responses),
                        "partial_synthesis": f"Partial synthesis from {len(responses)} responses: {partial_answer_snippet}",
                    }
                    try:
                        await emit_partial(partial)
                    except Exception:
                        pass

        average_confidence = (
            sum(r.confidence_score for r in responses) / len(responses)
            if responses
            else 0.0
        )
        uncertainty = max(0.01, round(1.0 - average_confidence, 3))

        answer_snippet = responses[0].response_text[:160] if responses else "No responses."
        synthesis = SynthesizedAnswer(
            query_id=query.id,
            answer=f"Real synthesis from {len(responses)} responses: {answer_snippet}",
            confidence=round(average_confidence, 3),
            contributing_responses=[r.query_id for r in responses],
            synthesis_method="real_gemini_pipeline",
            uncertainty_score=uncertainty,
        )

        trace = ExecutionTrace(
            trace_id=query.id,
            query=query,
            sub_queries=sub_queries,
            responses=responses,
            synthesis=synthesis,
            success=True,
            total_latency_ms=round(sum(latency_budget), 2),
            total_cost_usd=round(total_cost, 4),
        )

        return synthesis, trace


def _env_int_or(key: str, fallback: int) -> int:
    raw = (os.getenv(key) or "").strip()
    if not raw:
        return fallback
    try:
        v = int(raw)
        return v if v > 0 else fallback
    except Exception:
        return fallback


def _timeout_model_response(sub_query: SubQuery, model_name: str, deadline_ms: int) -> ModelResponse:
    # Keep error reason code in the text for trace readability.
    return ModelResponse(
        query_id=sub_query.id,
        model_name=model_name,
        response_text=f"Error[timeout]: exceeded {int(deadline_ms)}ms deadline",
        confidence_score=0.0,
        latency_ms=float(deadline_ms),
        tokens_used=0,
        cost_usd=0.0,
        timestamp=datetime.utcnow(),
    )


async def _redis_subscriber_loop():
    """Listen to Redis pubsub `job_events` channel and broadcast events to WebSocket clients."""
    try:
        # Use async redis client for pubsub
        redis_url_local = os.getenv('REDIS_URL', os.getenv('REDIS_URL') or 'redis://localhost:6379/0')
        client = aioredis.from_url(redis_url_local)
        pubsub = client.pubsub()
        await pubsub.subscribe('job_events')
        async for message in pubsub.listen():
            # message is dict with type and data
            try:
                if message and message.get('type') == 'message':
                    payload_bytes = message.get('data')
                    if isinstance(payload_bytes, bytes):
                        payload_text = payload_bytes.decode('utf-8')
                    else:
                        payload_text = str(payload_bytes)
                    data = _json.loads(payload_text)
                    event_type = data.get('type', 'job_event')
                    # broadcast to connected websockets
                    await manager.broadcast(event_type, data)
            except Exception:
                # swallow decode errors
                continue
    except Exception:
        # If Redis isn't available, ignore - optional
        return


def _payload_key(query: Query, models: List[str], metadata: Optional[Dict[str, Any]], client_id: str = "default") -> str:
    """Deterministic cache key from query payload."""

    safe_meta = dict(metadata or {})
    # These should not influence caching.
    safe_meta.pop("webhook_url", None)

    payload = {
        'q': query.text,
        'models': models,
        'metadata': safe_meta,
        'params': {
            'client_id': client_id,
            'provider': select_gemini_client().name,
            'temperature': PIPELINE_TEMPERATURE,
            'max_tokens': PIPELINE_MAX_TOKENS,
            'subquery_deadline_ms': _env_int_or("SUBQUERY_DEADLINE_MS", 30000),
        },
    }
    dumped = _json.dumps(payload, sort_keys=True)
    return hashlib.sha256(dumped.encode('utf-8')).hexdigest()


def _cache_enabled() -> bool:
    v = (os.getenv("REX_CACHE_ENABLED") or os.getenv("CACHE_ENABLED") or "1").strip().lower()
    return v not in {"0", "false", "no", "off"}


def _cache_ttl_seconds() -> int:
    return _env_int_or("REX_CACHE_TTL_SECONDS", 60 * 60 * 24)


async def _notify_webhook(webhook_url: str, payload: dict):
    """POST job result to provided webhook URL (best-effort, with short timeout)."""
    if not webhook_url:
        return
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(webhook_url, json=payload, timeout=10) as resp:
                # Accept 2xx as success
                return resp.status
    except Exception:
        return None


async def _simulate_parallel_pipeline(
    query: Query,
    models: List[str],
    emit_partial: Optional[Callable[[dict], Awaitable[None]]] = None,
) -> Tuple[SynthesizedAnswer, ExecutionTrace]:
    """Generate deterministic-but-plausible traces without external dependencies."""

    rng = random.Random(str(query.id))
    categories = ["spatial", "color", "logic", "pattern"]
    selected_categories = categories[: rng.randint(2, len(categories))]

    sub_queries: List[SubQuery] = []
    for idx, category in enumerate(selected_categories, start=1):
        sub_queries.append(
            SubQuery(
                id=uuid4(),
                parent_id=query.id,
                text=f"{category.title()} analysis for '{query.text[:40]}'",
                category=category,
                priority=idx
            )
        )

    responses: List[ModelResponse] = []
    latency_budget: List[float] = []
    total_cost = 0.0

    for sub_query in sub_queries:
        per_sub_latencies: List[float] = []
        for model_name in models:
            latency = rng.uniform(450, 1800)
            tokens = rng.randint(120, 480)
            confidence = rng.uniform(0.55, 0.95)
            cost = tokens * 0.00002

            responses.append(
                ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text=f"{model_name} insight on {sub_query.category}",
                    confidence_score=round(confidence, 3),
                    latency_ms=round(latency, 2),
                    tokens_used=tokens,
                    cost_usd=round(cost, 5),
                    timestamp=datetime.utcnow()
                )
            )

            per_sub_latencies.append(latency)
            total_cost += cost

        latency_budget.append(max(per_sub_latencies) if per_sub_latencies else 0)

        if emit_partial is not None:
            partial = {
                "query_id": str(query.id),
                "subquery_id": str(sub_query.id),
                "category": sub_query.category,
                "completed_subqueries": sub_query.priority,
                "total_subqueries": len(sub_queries),
                "responses_so_far": len(responses),
                "partial_synthesis": f"Partial synthesis from {len(responses)} responses: {responses[-1].response_text[:160]}",
            }
            try:
                await emit_partial(partial)
            except Exception:
                pass

        # Don't consume RNG here; keep the simulated pipeline deterministic for eval/regression.
        await asyncio.sleep(0)

    await asyncio.sleep(rng.uniform(0.05, 0.2))

    average_confidence = sum(r.confidence_score for r in responses) / len(responses)
    uncertainty = max(0.01, round(1.0 - average_confidence, 3))

    synthesis = SynthesizedAnswer(
        query_id=query.id,
        answer=f"Simulated synthesis for '{query.text}'.",
        confidence=round(average_confidence, 3),
        contributing_responses=[uuid4() for _ in responses],
        synthesis_method="simulated_parallel_pipeline",
        uncertainty_score=uncertainty
    )

    trace = ExecutionTrace(
        trace_id=query.id,
        query=query,
        sub_queries=sub_queries,
        responses=responses,
        synthesis=synthesis,
        success=True,
        total_latency_ms=round(sum(latency_budget), 2),
        total_cost_usd=round(total_cost, 4)
    )

    return synthesis, trace


def _percentile(values: List[float], percentile: float) -> float:
    """Compute a percentile for a small sample without numpy."""

    if not values:
        return 0.0

    sorted_values = sorted(values)
    k = (len(sorted_values) - 1) * percentile
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return round(sorted_values[int(k)], 2)
    d0 = sorted_values[f] * (c - k)
    d1 = sorted_values[c] * (k - f)
    return round(d0 + d1, 2)

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()  # Keep alive
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# To emit events from orchestrator:
# await manager.broadcast("query_started", {"query_id": str(query.id), ...})
