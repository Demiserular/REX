import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .api.routes import app as api_router, _redis_subscriber_loop

import json
import logging
import time
from uuid import uuid4

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from .utils.metrics import http_request_latency_ms, http_requests_total

app = FastAPI(title="REX API", version="1.0.0")


def _env_bool(name: str, default: bool = False) -> bool:
    v = (os.getenv(name) or "").strip().lower()
    if not v:
        return default
    return v in {"1", "true", "yes", "on"}


def _init_tracing() -> None:
    if not _env_bool("OTEL_ENABLED", False):
        return

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.propagate import set_global_textmap
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except Exception:
        # OpenTelemetry is optional.
        return

    resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME") or "rex-api"})
    provider = TracerProvider(resource=resource)

    endpoint = (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
    if endpoint:
        exporter = OTLPSpanExporter(endpoint=endpoint)
    else:
        exporter = ConsoleSpanExporter()

    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    set_global_textmap(TraceContextTextMapPropagator())


_init_tracing()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("rex")


@app.middleware("http")
async def request_id_and_json_logs(request, call_next):
    started = time.perf_counter()
    request_id = request.headers.get("X-Request-Id") or str(uuid4())
    request.state.request_id = request_id

    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id

    latency_ms = (time.perf_counter() - started) * 1000

    http_requests_total.labels(
        method=request.method,
        path=request.url.path,
        status=str(response.status_code),
    ).inc()
    http_request_latency_ms.labels(method=request.method, path=request.url.path).observe(latency_ms)

    logger.info(
        json.dumps(
            {
                "event": "http_request",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "latency_ms": round(latency_ms, 2),
            }
        )
    )
    return response


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],  # Vite dev server
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routes
app.include_router(api_router)

# Launch background tasks
@app.on_event("startup")
async def startup_tasks():
    # Start Redis pubsub listener for job events (best-effort)
    try:
        import asyncio
        asyncio.create_task(_redis_subscriber_loop())
    except Exception:
        pass

@app.get("/")
async def root():
    return {"message": "REX API is running"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)