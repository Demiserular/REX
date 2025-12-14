"""Simple load test for the Go fanout-service.

This script intentionally avoids third-party deps so it can run in any environment.
It generates concurrent POST requests to /fanout and writes a report into recursion/results/.

Usage (PowerShell):
  $env:FANOUT_URL = "http://127.0.0.1:8099"
  $env:GEMINI_API_KEY = "..."
  C:/Users/sc895/Project/REX/.venv/Scripts/python.exe recursion/scripts/fanout_load_test.py

Notes:
- If your Gemini project has no quota/billing enabled, the service may return 429s; the report
  will still capture throughput/latency and error rates.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import statistics
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    ok: bool
    status: int
    latency_ms: float
    error: str


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _load_dotenv_fallback(dotenv_path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not dotenv_path.exists():
        return values

    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'").strip()
            if k and v:
                values[k] = v
    except Exception:
        return values

    return values


def _percentile(sorted_values: list[float], p: float) -> float:
    if not sorted_values:
        return 0.0
    if p <= 0:
        return sorted_values[0]
    if p >= 1:
        return sorted_values[-1]

    idx = (len(sorted_values) - 1) * p
    lo = int(idx)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = idx - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _post_fanout(base_url: str, api_key: str, prompt: str, model: str, deadline_ms: int) -> Result:
    payload = {
        "request_id": f"load-{int(time.time() * 1000)}",
        "deadline_ms": int(deadline_ms),
        "calls": [
            {
                "call_id": "c1",
                "model": model,
                "prompt": prompt,
                "max_tokens": 16,
                "temperature": 0,
            }
        ],
    }

    req_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url=f"{base_url}/fanout",
        data=req_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Gemini-Key": api_key,
        },
        method="POST",
    )

    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=(deadline_ms / 1000) + 15) as resp:
            _ = resp.read()  # drain
            latency_ms = (time.perf_counter() - start) * 1000
            ok = 200 <= resp.status < 300
            return Result(ok=ok, status=resp.status, latency_ms=latency_ms, error="")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = str(e)
        latency_ms = (time.perf_counter() - start) * 1000
        return Result(ok=False, status=int(getattr(e, "code", 0) or 0), latency_ms=latency_ms, error=body[:500])
    except Exception as e:
        latency_ms = (time.perf_counter() - start) * 1000
        return Result(ok=False, status=0, latency_ms=latency_ms, error=str(e)[:500])


def main() -> int:
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    dotenv = _load_dotenv_fallback(repo_root / ".env")

    base_url = (_env("FANOUT_URL") or dotenv.get("FANOUT_URL") or "http://127.0.0.1:8099").rstrip("/")
    api_key = _env("GEMINI_API_KEY") or dotenv.get("GEMINI_API_KEY", "")

    total_requests = int(_env("FANOUT_LOAD_REQUESTS", "50") or "50")
    concurrency = int(_env("FANOUT_LOAD_CONCURRENCY", "10") or "10")
    deadline_ms = int(_env("FANOUT_LOAD_DEADLINE_MS", "30000") or "30000")
    model = _env("FANOUT_LOAD_MODEL", "google/gemini-2.0-flash")
    prompt = _env("FANOUT_LOAD_PROMPT", "Return exactly the word: ping")

    if not api_key:
        print("ERROR: GEMINI_API_KEY not set (env or recursion/.env)")
        return 2

    started = time.time()
    results: list[Result] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [
            pool.submit(_post_fanout, base_url, api_key, prompt, model, deadline_ms)
            for _ in range(total_requests)
        ]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    elapsed_s = max(0.001, time.time() - started)
    latencies = sorted(r.latency_ms for r in results)
    ok_count = sum(1 for r in results if r.ok)
    err_count = len(results) - ok_count
    rps = len(results) / elapsed_s

    p50 = _percentile(latencies, 0.50)
    p95 = _percentile(latencies, 0.95)
    mean = statistics.mean(latencies) if latencies else 0.0

    status_counts: dict[str, int] = {}
    for r in results:
        k = str(r.status)
        status_counts[k] = status_counts.get(k, 0) + 1

    report = {
        "fanout_url": base_url,
        "total_requests": total_requests,
        "concurrency": concurrency,
        "deadline_ms": deadline_ms,
        "model": model,
        "elapsed_s": round(elapsed_s, 3),
        "rps": round(rps, 3),
        "ok": ok_count,
        "errors": err_count,
        "status_counts": status_counts,
        "latency_ms": {
            "p50": round(p50, 2),
            "p95": round(p95, 2),
            "mean": round(mean, 2),
            "min": round(latencies[0], 2) if latencies else 0.0,
            "max": round(latencies[-1], 2) if latencies else 0.0,
        },
        "timestamp": int(time.time()),
    }

    results_dir = repo_root / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    json_path = results_dir / f"fanout_load_{stamp}.json"
    txt_path = results_dir / f"fanout_load_{stamp}.txt"

    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    txt_path.write_text(
        "\n".join(
            [
                f"fanout_url: {base_url}",
                f"requests: {total_requests}",
                f"concurrency: {concurrency}",
                f"deadline_ms: {deadline_ms}",
                f"model: {model}",
                f"elapsed_s: {report['elapsed_s']}",
                f"rps: {report['rps']}",
                f"ok: {ok_count}",
                f"errors: {err_count}",
                f"status_counts: {status_counts}",
                f"latency_ms p50/p95/mean: {report['latency_ms']['p50']}/{report['latency_ms']['p95']}/{report['latency_ms']['mean']}",
                "",
                f"json_report: {json_path}",
                f"txt_report: {txt_path}",
            ]
        ),
        encoding="utf-8",
    )

    print(txt_path.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
