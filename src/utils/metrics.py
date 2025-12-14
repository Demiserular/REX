from __future__ import annotations

from prometheus_client import Counter, Histogram

http_requests_total = Counter(
    "rex_http_requests_total",
    "Total HTTP requests handled by the Python API.",
    ["method", "path", "status"],
)

http_request_latency_ms = Histogram(
    "rex_http_request_latency_ms",
    "HTTP request latency in milliseconds.",
    ["method", "path"],
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000),
)

client_requests_total = Counter(
    "rex_client_requests_total",
    "Total API runs requested per client (client id is hashed in the label).",
    ["client"],
)

client_rate_limited_total = Counter(
    "rex_client_rate_limited_total",
    "Total requests rejected due to per-client rate limiting (client id is hashed in the label).",
    ["client"],
)

model_calls_total = Counter(
    "rex_model_calls_total",
    "Total model calls attempted by the orchestrator.",
    ["provider", "model", "outcome"],
)

model_call_latency_ms = Histogram(
    "rex_model_call_latency_ms",
    "Per-call latency for provider calls (milliseconds).",
    ["provider", "model"],
    buckets=(50, 100, 250, 500, 1000, 2000, 5000, 10000, 20000, 30000),
)

model_call_errors_total = Counter(
    "rex_model_call_errors_total",
    "Total model call errors by reason.",
    ["provider", "model", "reason"],
)
