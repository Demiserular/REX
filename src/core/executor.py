import asyncio
import random
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from typing import Dict, List, Optional
from uuid import UUID, uuid4

import litellm
from litellm.exceptions import APIError, RateLimitError, Timeout
from redis import Redis
from structlog import get_logger

from .models import ModelResponse


class AsyncModelExecutor:
    """
    Executes async LLM calls across multiple providers with:
    - Per-model rate limiting
    - Exponential backoff retry (3 attempts)
    - Timeout handling (30s default)
    - Cost tracking
    - Response caching via Redis
    """

    def __init__(self, redis_client: Redis, model_configs: Optional[Dict[str, Dict[str, int]]] = None):
        self.redis = redis_client
        self.model_configs = model_configs or {
            "gpt-4": {"max_concurrent": 10, "rpm": 3500},
            "claude-3.5-sonnet": {"max_concurrent": 5, "rpm": 4000},
            "gemini-2.0-flash": {"max_concurrent": 15, "rpm": 15000},
            "llama-3.3-70b": {"max_concurrent": 8, "rpm": 2000}
        }
        self.semaphores = {
            model: asyncio.Semaphore(config["max_concurrent"])
            for model, config in self.model_configs.items()
        }
        self.logger = get_logger(__name__)
        self.metrics = {
            "total_queries": 0,
            "failures": defaultdict(int),
            "latencies": defaultdict(list),
            "total_cost": 0.0
        }

    async def query_single_model(
        self,
        query: str,
        model: str,
        query_id: UUID,
        temperature: float = 0.7,
        max_tokens: int = 1024
    ) -> ModelResponse:
        """Query a single model with retry logic and caching."""
        cache_key = sha256(f"{model}:{query}".encode()).hexdigest()
        cached_response = self.redis.get(cache_key)
        if cached_response:
            self.logger.info("Cache hit", model=model, query_id=str(query_id))
            return ModelResponse.model_validate_json(cached_response)

        async with self.semaphores[model]:
            for attempt in range(3):
                try:
                    self.logger.info("Querying model", model=model, query_id=str(query_id), attempt=attempt + 1)
                    start_time = datetime.now()

                    response = await litellm.acompletion(
                        model=model,
                        messages=[{"role": "user", "content": query}],
                        temperature=temperature,
                        max_tokens=max_tokens,
                        timeout=30
                    )

                    latency_ms = (datetime.now() - start_time).total_seconds() * 1000

                    response_text = response.choices[0].message.content
                    tokens_used = response.usage.total_tokens if response.usage else 0
                    cost_usd = litellm.completion_cost(response) or 0.0
                    confidence_score = 0.8  # Placeholder, as litellm doesn't provide confidence

                    model_response = ModelResponse(
                        query_id=query_id,
                        model_name=model,
                        response_text=response_text,
                        confidence_score=confidence_score,
                        latency_ms=latency_ms,
                        tokens_used=tokens_used,
                        cost_usd=cost_usd,
                        timestamp=datetime.now()
                    )

                    # Cache the response
                    self.redis.setex(cache_key, 3600, model_response.model_dump_json())

                    # Update metrics
                    self.metrics["total_queries"] += 1
                    self.metrics["latencies"][model].append(latency_ms)
                    self.metrics["total_cost"] += cost_usd

                    self.logger.info("Query successful", model=model, query_id=str(query_id), latency_ms=latency_ms)
                    return model_response

                except (RateLimitError, Timeout, APIError) as e:
                    self.logger.warning("Query failed", model=model, query_id=str(query_id), attempt=attempt + 1, error=str(e))
                    if attempt == 2:  # Last attempt
                        self.metrics["failures"][model] += 1
                        raise
                    # Exponential backoff with jitter
                    base_delay = 1 * (2 ** attempt)
                    jitter = random.uniform(-0.2, 0.2) * base_delay
                    delay = min(base_delay + jitter, 60)
                    await asyncio.sleep(delay)

    async def query_all_models(
        self,
        query: str,
        query_id: UUID,
        models: Optional[List[str]] = None
    ) -> List[ModelResponse]:
        """Query all specified models concurrently."""
        if models is None:
            models = list(self.model_configs.keys())

        tasks = [
            self.query_single_model(query, model, query_id)
            for model in models
        ]
        return await asyncio.gather(*tasks, return_exceptions=True)

    async def batch_query(
        self,
        queries: List[str],
        models: List[str]
    ) -> Dict[str, List[ModelResponse]]:
        """Batch query multiple queries across multiple models."""
        results = {}
        for query in queries:
            query_id = uuid4()
            responses = await self.query_all_models(query, query_id, models)
            # Filter out exceptions if any
            valid_responses = [r for r in responses if isinstance(r, ModelResponse)]
            results[query] = valid_responses
        return results

    def get_metrics(self) -> Dict:
        """Get current metrics."""
        avg_latencies = {
            model: sum(latencies) / len(latencies) if latencies else 0
            for model, latencies in self.metrics["latencies"].items()
        }
        return {
            "total_queries": self.metrics["total_queries"],
            "failures": dict(self.metrics["failures"]),
            "average_latencies_ms": avg_latencies,
            "total_cost_usd": self.metrics["total_cost"]
        }