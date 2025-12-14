from __future__ import annotations

import asyncio

import pytest


@pytest.mark.asyncio
async def test_token_bucket_rate_limiter_respects_qps_and_burst(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.routes import _TokenBucketRateLimiter

    monkeypatch.setenv("REX_CLIENT_QPS", "1")
    monkeypatch.setenv("REX_CLIENT_BURST", "1")
    monkeypatch.delenv("REX_CLIENT_LIMITS_JSON", raising=False)

    limiter = _TokenBucketRateLimiter()

    assert await limiter.allow("client-a") is True
    assert await limiter.allow("client-a") is False

    await asyncio.sleep(1.05)
    assert await limiter.allow("client-a") is True
