from __future__ import annotations

import asyncio
import os
from contextlib import contextmanager
from datetime import datetime
from typing import List, Optional, Protocol

import aiohttp

from ..core.models import ModelResponse, SubQuery

try:
    import litellm  # type: ignore
except Exception:  # pragma: no cover
    litellm = None


class GeminiProviderClient(Protocol):
    name: str

    async def fanout(
        self,
        *,
        sub_query: SubQuery,
        models: List[str],
        api_key: str,
        deadline_ms: int,
    ) -> List[ModelResponse]: ...


@contextmanager
def _otel_span(name: str, attributes: Optional[dict] = None):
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


def get_gemini_key(override: Optional[str]) -> Optional[str]:
    return (override or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))


def configure_gemini(api_key: str) -> None:
    if litellm is not None:
        litellm.api_key = api_key
    os.environ.setdefault("GEMINI_API_KEY", api_key)
    os.environ.setdefault("GOOGLE_API_KEY", api_key)


def fanout_url() -> Optional[str]:
    url = (os.getenv("FANOUT_URL") or "").strip()
    if not url:
        return None
    return url.rstrip("/")


def env_int_or(key: str, fallback: int) -> int:
    raw = (os.getenv(key) or "").strip()
    if not raw:
        return fallback
    try:
        v = int(raw)
        return v if v > 0 else fallback
    except Exception:
        return fallback


def classify_error_text(text: str) -> str:
    t = (text or "").lower()
    if "resource_exhausted" in t or "quota" in t:
        return "quota_exhausted"
    if "429" in t or "rate limit" in t or "too many requests" in t or "rate_limited" in t:
        return "rate_limited"
    if "timeout" in t or "timed out" in t or "deadline exceeded" in t:
        return "timeout"
    if "cancelled" in t or "canceled" in t:
        return "cancelled"
    if "401" in t or "403" in t or "auth_error" in t:
        return "auth_error"
    if "400" in t or "invalid_request" in t:
        return "invalid_request"
    if "missing_dependency" in t:
        return "missing_dependency"
    return "provider_error"


def normalize_gemini_model(model_name: str) -> Optional[str]:
    name = (model_name or "").strip()
    if not name:
        return None

    if name.startswith("gemini/"):
        return name
    if name.startswith("google/"):
        return f"gemini/{name.split('/', 1)[1]}"
    if "gemini" in name.lower() and "/" not in name:
        return f"gemini/{name}"
    return None


class GoFanoutGeminiClient:
    name = "go_fanout"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def fanout(
        self,
        *,
        sub_query: SubQuery,
        models: List[str],
        api_key: str,
        deadline_ms: int,
    ) -> List[ModelResponse]:
        with _otel_span(
            "provider.go_fanout",
            {
                "provider": self.name,
                "fanout.base_url": self.base_url,
                "subquery.id": str(sub_query.id),
                "models.count": len(models),
                "deadline_ms": int(deadline_ms),
            },
        ) as span:
            calls = []
            for model_name in models:
                calls.append(
                    {
                        "call_id": f"{sub_query.id}:{model_name}",
                        "model": model_name,
                        "prompt": sub_query.text,
                        "max_tokens": 150,
                        "temperature": 0.7,
                    }
                )

            payload = {
                "request_id": str(sub_query.id),
                "deadline_ms": int(deadline_ms),
                "calls": calls,
                "metadata": {"sub_query_id": str(sub_query.id)},
            }

            headers = {"X-Gemini-Key": api_key, "X-Request-Id": str(sub_query.id)}
            try:
                from opentelemetry.propagate import inject

                inject(headers)
            except Exception:
                pass

            try:
                timeout = aiohttp.ClientTimeout(total=(deadline_ms / 1000) + 10)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(f"{self.base_url}/fanout", json=payload, headers=headers) as resp:
                        data = await resp.json(content_type=None)
                        if span is not None:
                            try:
                                span.set_attribute("http.status_code", int(resp.status))
                            except Exception:
                                pass
                        if resp.status != 200:
                            raise RuntimeError(f"fanout-service error: http {resp.status}: {data}")
            except Exception as e:
                if span is not None:
                    try:
                        span.record_exception(e)
                    except Exception:
                        pass
                raise

        results: List[ModelResponse] = []
        for item in (data or {}).get("results", []) or []:
            model_name = item.get("model") or ""
            err = item.get("error")
            response_text = item.get("text") or ""
            latency_ms = float(item.get("latency_ms") or 0.0)

            if err:
                code = classify_error_text(str(err))
                response_text = f"Error[{code}]: {err}"
                confidence = 0.0

                _metrics_error(provider=self.name, model=model_name, reason=code)
            else:
                confidence = 0.85
                _metrics_ok(provider=self.name, model=model_name, latency_ms=latency_ms)

            results.append(
                ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text=response_text,
                    confidence_score=confidence,
                    latency_ms=latency_ms,
                    tokens_used=int(item.get("tokens_used") or 0),
                    cost_usd=float(item.get("cost_usd") or 0.0),
                    timestamp=datetime.utcnow(),
                )
            )

        # Ensure we always return one result per model.
        if len(results) != len(models):
            by_model = {r.model_name: r for r in results}
            padded: List[ModelResponse] = []
            for model_name in models:
                if model_name in by_model:
                    padded.append(by_model[model_name])
                else:
                    _metrics_error(provider=self.name, model=model_name, reason="provider_error")
                    padded.append(
                        ModelResponse(
                            query_id=sub_query.id,
                            model_name=model_name,
                            response_text="Error[provider_error]: fanout-service returned no result",
                            confidence_score=0.0,
                            latency_ms=0.0,
                            tokens_used=0,
                            cost_usd=0.0,
                            timestamp=datetime.utcnow(),
                        )
                    )
            results = padded

        return results


class LiteLLMGeminiClient:
    name = "direct_litellm"

    async def fanout(
        self,
        *,
        sub_query: SubQuery,
        models: List[str],
        api_key: str,
        deadline_ms: int,
    ) -> List[ModelResponse]:
        # run per-model concurrently
        tasks = [asyncio.create_task(self._call_one(sub_query=sub_query, model_name=m, api_key=api_key)) for m in models]
        try:
            return await asyncio.gather(*tasks)
        except Exception:
            # Ensure we don't leak tasks
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def _call_one(self, *, sub_query: SubQuery, model_name: str, api_key: str) -> ModelResponse:
        with _otel_span(
            "provider.litellm_call",
            {
                "provider": self.name,
                "subquery.id": str(sub_query.id),
                "model": model_name,
            },
        ) as span:
            if litellm is None:
                _metrics_error(provider=self.name, model=model_name, reason="missing_dependency")
                return ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text="Error[missing_dependency]: litellm not installed; set FANOUT_URL to use the Go fanout-service or install litellm.",
                    confidence_score=0.0,
                    latency_ms=0.0,
                    tokens_used=0,
                    cost_usd=0.0,
                    timestamp=datetime.utcnow(),
                )

            normalized_model = normalize_gemini_model(model_name)
            if not normalized_model:
                _metrics_error(provider=self.name, model=model_name, reason="invalid_request")
                return ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text="Error[invalid_request]: model not supported without OpenRouter (use a Gemini model)",
                    confidence_score=0.0,
                    latency_ms=0.0,
                    tokens_used=0,
                    cost_usd=0.0,
                    timestamp=datetime.utcnow(),
                )

            start = datetime.utcnow()
            try:
                response = await litellm.acompletion(
                    model=normalized_model,
                    messages=[{"role": "user", "content": sub_query.text}],
                    temperature=0.7,
                    max_tokens=150,
                    timeout=max(1, int(deadline_ms / 1000)),
                )

                latency_ms = (datetime.utcnow() - start).total_seconds() * 1000
                response_text = response.choices[0].message.content
                tokens_used = response.usage.total_tokens if response.usage else 0
                cost_usd = litellm.completion_cost(response) or 0.0

                _metrics_ok(provider=self.name, model=model_name, latency_ms=latency_ms)

                return ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text=response_text,
                    confidence_score=0.85,
                    latency_ms=round(latency_ms, 2),
                    tokens_used=tokens_used,
                    cost_usd=round(cost_usd, 5),
                    timestamp=datetime.utcnow(),
                )
            except Exception as e:
                if span is not None:
                    try:
                        span.record_exception(e)
                    except Exception:
                        pass
                latency_ms = (datetime.utcnow() - start).total_seconds() * 1000
                code = classify_error_text(str(e))
                _metrics_error(provider=self.name, model=model_name, reason=code)
                return ModelResponse(
                    query_id=sub_query.id,
                    model_name=model_name,
                    response_text=f"Error[{code}]: {str(e)}",
                    confidence_score=0.0,
                    latency_ms=round(latency_ms, 2),
                    tokens_used=0,
                    cost_usd=0.0,
                    timestamp=datetime.utcnow(),
                )


def select_gemini_client() -> GeminiProviderClient:
    url = fanout_url()
    if url:
        return GoFanoutGeminiClient(url)
    return LiteLLMGeminiClient()


def _metrics_ok(*, provider: str, model: str, latency_ms: float) -> None:
    try:
        from ..utils.metrics import model_calls_total, model_call_latency_ms

        model_calls_total.labels(provider=provider, model=model, outcome="ok").inc()
        model_call_latency_ms.labels(provider=provider, model=model).observe(latency_ms)
    except Exception:
        return


def _metrics_error(*, provider: str, model: str, reason: str) -> None:
    try:
        from ..utils.metrics import model_call_errors_total, model_calls_total

        model_calls_total.labels(provider=provider, model=model, outcome="error").inc()
        model_call_errors_total.labels(provider=provider, model=model, reason=reason).inc()
    except Exception:
        return
