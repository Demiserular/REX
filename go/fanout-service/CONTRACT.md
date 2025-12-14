# fanout-service contract (HTTP/JSON)

This document defines the interface between the Python orchestrator and the Go `fanout-service`.

## Endpoints

### `GET /healthz`

- **Purpose:** Liveness/readiness probe
- **Response:** `200 OK`

Example:

```json
{ "ok": true }
```

### `POST /fanout`

- **Purpose:** Execute multiple LLM calls concurrently and return per-call results.
- **Auth:** Provide a Gemini API key via either:
  - HTTP header `X-Gemini-Key`, or
  - environment variable `GEMINI_API_KEY` on the Go service.

If no key is provided, the service responds `401`.

## Request schema

### `FanoutRequest`

```json
{
  "request_id": "string",
  "deadline_ms": 30000,
  "calls": [
    {
      "call_id": "string",
      "model": "string",
      "prompt": "string",
      "max_tokens": 150,
      "temperature": 0.7
    }
  ],
  "metadata": { "any": "json" }
}
```

Field notes:

- `request_id` (string): Correlation id; echoed in the response.
- `deadline_ms` (int, optional): Overall request deadline enforced by the service.
  - If omitted/0, the service uses `FANOUT_DEFAULT_DEADLINE_MS` (default `45000`).
- `calls` (array, required): One entry per model call.
  - `call_id` should be unique per request.
  - `model` accepts either:
    - `models/<gemini-model>` (native Gemini REST form), OR
    - `google/<gemini-model>` (Python/UI-style; the Go service strips provider prefix).
  - `prompt` is used as a single user message.
  - `max_tokens` and `temperature` are optional.
- `metadata` is accepted and ignored for now (reserved for tracing/debug).

## Response schema

### `FanoutResponse`

```json
{
  "request_id": "string",
  "results": [
    {
      "call_id": "string",
      "model": "string",
      "text": "string",
      "latency_ms": 123.4,
      "tokens_used": 42,
      "cost_usd": 0.0,
      "error": "string (optional)"
    }
  ]
}
```

Field notes:

- `results` length matches the number of requested calls.
- `error` is present when the call failed (timeouts, rate limits, non-2xx responses, etc.).
- `tokens_used` is best-effort from Gemini `usageMetadata.totalTokenCount`.
- `cost_usd` is currently `0` (pricing not implemented).

## Status codes

- `200 OK`: Fanout completed (individual calls may still have per-call `error`).
- `400 Bad Request`: Invalid JSON.
- `401 Unauthorized`: Missing Gemini key.
- `405 Method Not Allowed`: Wrong HTTP method.

## Configuration (Go service env)

- `FANOUT_ADDR` (default `:8099`)
- `GEMINI_API_KEY` (optional if caller provides `X-Gemini-Key`)
- `GEMINI_BASE_URL` (default `https://generativelanguage.googleapis.com`)
- `GEMINI_API_VERSION` (default `v1beta`)
- `FANOUT_CONCURRENCY` (default `8`)
- `FANOUT_RETRIES` (default `1`)  
  Total attempts = retries + 1
- `FANOUT_DEFAULT_DEADLINE_MS` (default `45000`)

## Example request

```json
{
  "request_id": "demo-1",
  "deadline_ms": 30000,
  "calls": [
    {
      "call_id": "c1",
      "model": "google/gemini-2.0-flash",
      "prompt": "Return exactly the word: ping",
      "max_tokens": 16,
      "temperature": 0
    }
  ]
}
```
