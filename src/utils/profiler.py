"""Performance profiling utilities for the REX orchestrator."""

from __future__ import annotations

import asyncio
import cProfile
import pstats
import subprocess
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import httpx

try:
    from scalene import scalene_profiler  # type: ignore
except ImportError:  # pragma: no cover
    scalene_profiler = None  # type: ignore

RESULTS_DIR = Path("results")
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_ENDPOINT = "http://localhost:8000/run"


@dataclass
class LoadTestMetrics:
    """Structured metrics collected during load tests."""

    p50: float
    p95: float
    p99: float
    qps: float
    memory_mb: float
    cpu_percent: float
    error_rate: float
    total_queries: int
    successes: int
    failures: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "p50_latency_ms": self.p50,
            "p95_latency_ms": self.p95,
            "p99_latency_ms": self.p99,
            "throughput_qps": self.qps,
            "memory_peak_mb": self.memory_mb,
            "cpu_utilization": self.cpu_percent,
            "error_rate": self.error_rate,
            "total_queries": self.total_queries,
            "successes": self.successes,
            "failures": self.failures,
        }


def _percentile(latencies: list[float], percentile: float) -> float:
    if not latencies:
        return 0.0
    sorted_data = sorted(latencies)
    k = (len(sorted_data) - 1) * (percentile / 100)
    f = int(k)
    c = min(f + 1, len(sorted_data) - 1)
    if f == c:
        return sorted_data[int(k)]
    d0 = sorted_data[f] * (c - k)
    d1 = sorted_data[c] * (k - f)
    return d0 + d1


async def run_concurrent_load(
    num_queries: int,
    concurrency: int = 100,
    endpoint: str = DEFAULT_ENDPOINT,
    payload_builder: Optional[Callable[[int], Dict[str, Any]]] = None,
    timeout: float = 60.0,
) -> LoadTestMetrics:
    """Execute concurrent POST requests against the orchestrator HTTP endpoint."""

    if payload_builder is None:
        payload_builder = _default_payload_builder

    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    successes = 0
    failures = 0

    tracemalloc.start()
    cpu_start = time.process_time()
    start_ts = time.perf_counter()

    async with httpx.AsyncClient(timeout=timeout) as client:
        async def invoke(idx: int) -> None:
            nonlocal successes, failures
            async with semaphore:
                payload = payload_builder(idx)
                sent_at = time.perf_counter()
                try:
                    response = await client.post(endpoint, json=payload)
                    response.raise_for_status()
                    successes += 1
                except Exception:
                    failures += 1
                finally:
                    latency_ms = (time.perf_counter() - sent_at) * 1000
                    latencies.append(latency_ms)

        await asyncio.gather(*(invoke(i) for i in range(num_queries)))

    elapsed = time.perf_counter() - start_ts
    cpu_elapsed = time.process_time() - cpu_start
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total = successes + failures
    qps = total / elapsed if elapsed else 0
    cpu_util = min(100.0, (cpu_elapsed / elapsed) * 100) if elapsed else 0

    metrics = LoadTestMetrics(
        p50=_percentile(latencies, 50),
        p95=_percentile(latencies, 95),
        p99=_percentile(latencies, 99),
        qps=qps,
        memory_mb=peak_mem / (1024 * 1024),
        cpu_percent=cpu_util,
        error_rate=(failures / total) if total else 0.0,
        total_queries=total,
        successes=successes,
        failures=failures,
    )

    return metrics


def _default_payload_builder(idx: int) -> Dict[str, Any]:
    return {
        "query": f"Benchmark ARC pattern #{idx}",
        "models": ["gpt-4", "claude-3.5-sonnet"],
        "metadata": {"source": "profiler", "index": idx},
    }


def load_test(num_queries: int, concurrency: int = 100) -> LoadTestMetrics:
    """Synchronous entrypoint for generating load-test metrics."""

    return asyncio.run(run_concurrent_load(num_queries, concurrency=concurrency))


class PerformanceProfiler:
    """Profile orchestrator performance for documentation and regression tracking."""

    @staticmethod
    def profile_concurrent_queries(
        num_queries: int = 1000,
        concurrency: int = 100,
        endpoint: str = DEFAULT_ENDPOINT,
    ) -> LoadTestMetrics:
        profiler = cProfile.Profile()
        profiler.enable()
        metrics = asyncio.run(
            run_concurrent_load(num_queries=num_queries, concurrency=concurrency, endpoint=endpoint)
        )
        profiler.disable()

        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        profile_path = RESULTS_DIR / "profile_concurrent.prof"
        text_report = RESULTS_DIR / "profile_report.txt"

        stats = pstats.Stats(profiler)
        stats.sort_stats("cumulative")
        stats.dump_stats(str(profile_path))
        with text_report.open("w", encoding="utf-8") as handle:
            stats.stream = handle
            stats.print_stats(50)

        print(f"[profiler] Profile saved to {profile_path}")
        print(f"[profiler] View with: snakeviz {profile_path}")
        return metrics

    @staticmethod
    def profile_memory(target: str = "src/main.py", output: Path = RESULTS_DIR / "memory_profile.html"):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        command = [
            "scalene",
            "--html",
            f"--outfile={output}",
            target,
        ]
        try:
            subprocess.run(command, check=True)
        except FileNotFoundError as exc:
            raise RuntimeError("Scalene is not installed. pip install scalene to continue.") from exc
        finally:
            if scalene_profiler and hasattr(scalene_profiler, "stop_if_running"):
                scalene_profiler.stop_if_running()

    @staticmethod
    def generate_performance_report() -> Dict[str, Dict[str, float]]:
        results_1k = load_test(1000)
        results_5k = load_test(5000)

        return {
            "1k_concurrent": results_1k.to_dict(),
            "5k_concurrent": results_5k.to_dict(),
        }
