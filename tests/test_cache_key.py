from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest

from src.core.models import Query


def _query(text: str, metadata: dict | None = None) -> Query:
    return Query(id=uuid4(), text=text, timestamp=datetime.utcnow(), metadata=metadata or {})


def test_cache_enabled_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.routes import _cache_enabled

    monkeypatch.setenv("REX_CACHE_ENABLED", "0")
    assert _cache_enabled() is False

    monkeypatch.setenv("REX_CACHE_ENABLED", "1")
    assert _cache_enabled() is True

    monkeypatch.delenv("REX_CACHE_ENABLED", raising=False)
    monkeypatch.setenv("CACHE_ENABLED", "false")
    assert _cache_enabled() is False


def test_payload_key_ignores_webhook_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.routes import _payload_key

    monkeypatch.setenv("FANOUT_URL", "http://127.0.0.1:8099")
    monkeypatch.setenv("SUBQUERY_DEADLINE_MS", "30000")

    q = _query("hello", metadata={"webhook_url": "https://example.com/hook", "foo": "bar"})
    models = ["google/gemini-2.0-flash"]

    k1 = _payload_key(q, models, q.metadata, client_id="client-a")
    q2 = _query("hello", metadata={"webhook_url": "https://example.com/other", "foo": "bar"})
    k2 = _payload_key(q2, models, q2.metadata, client_id="client-a")

    # webhook_url should not affect caching
    assert k1 != ""
    assert k2 != ""
    assert k1 == _payload_key(q, models, q.metadata, client_id="client-a")
    assert k1 == k2


def test_payload_key_changes_on_models_or_prompt_or_params(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.routes import _payload_key

    q = _query("hello", metadata={"foo": "bar"})

    monkeypatch.setenv("FANOUT_URL", "http://127.0.0.1:8099")
    monkeypatch.setenv("SUBQUERY_DEADLINE_MS", "30000")
    k_models_1 = _payload_key(q, ["google/gemini-2.0-flash"], q.metadata, client_id="client-a")
    k_models_2 = _payload_key(q, ["google/gemini-2.0-flash", "google/gemini-2.0-flash"], q.metadata, client_id="client-a")
    assert k_models_1 != k_models_2

    q2 = _query("hello!", metadata={"foo": "bar"})
    k_prompt = _payload_key(q2, ["google/gemini-2.0-flash"], q2.metadata, client_id="client-a")
    assert k_models_1 != k_prompt

    # provider/params should influence key (FANOUT_URL toggles provider selection)
    monkeypatch.delenv("FANOUT_URL", raising=False)
    k_provider = _payload_key(q, ["google/gemini-2.0-flash"], q.metadata, client_id="client-a")
    assert k_models_1 != k_provider

    monkeypatch.setenv("FANOUT_URL", "http://127.0.0.1:8099")
    monkeypatch.setenv("SUBQUERY_DEADLINE_MS", "12345")
    k_deadline = _payload_key(q, ["google/gemini-2.0-flash"], q.metadata, client_id="client-a")
    assert k_models_1 != k_deadline


def test_payload_key_isolated_by_client_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.routes import _payload_key

    monkeypatch.setenv("FANOUT_URL", "http://127.0.0.1:8099")
    monkeypatch.setenv("SUBQUERY_DEADLINE_MS", "30000")

    q = _query("hello", metadata={"foo": "bar"})
    models = ["google/gemini-2.0-flash"]

    k_a = _payload_key(q, models, q.metadata, client_id="client-a")
    k_b = _payload_key(q, models, q.metadata, client_id="client-b")
    assert k_a != k_b
