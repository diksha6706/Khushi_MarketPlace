"""Safe isolated load & latency probe script for KHUSHI Marketplace.

Strictly targets only test/isolated local HTTP URLs, separates warm-up cold-start latency from
steady-state p95 latency, and exits non-zero when error or p95 thresholds fail.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import math
import statistics
import sys
import time
from urllib.parse import urlparse
import urllib.request


def _assert_local_test_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError(
            f"SAFETY ABORT: Load test targets localhost/127.0.0.1 only, got '{parsed.hostname}'."
        )


def _hit(url: str, timeout: float = 5.0) -> tuple[int, float]:
    t0 = time.perf_counter()
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            return resp.status, (time.perf_counter() - t0) * 1000.0
    except Exception:
        return 599, (time.perf_counter() - t0) * 1000.0


def run_load_suite(
    base_url: str,
    concurrency: int,
    requests_per_endpoint: int,
    max_p95_ms: float,
    warmup_requests: int = 4,
) -> int:
    _assert_local_test_url(base_url)
    endpoints = [
        ("health", f"{base_url}/api/v1/health"),
        ("catalogue", f"{base_url}/api/v1/diamonds?page=1&page_size=12"),
    ]
    failed = False
    for name, url in endpoints:
        cold_latencies = []
        for _ in range(warmup_requests):
            st, ms = _hit(url)
            cold_latencies.append((st, ms))
            if st != 200:
                failed = True

        latencies: list[float] = []
        statuses: dict[int, int] = {}
        t_start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(_hit, url) for _ in range(requests_per_endpoint)]
            for fut in as_completed(futures):
                st, ms = fut.result()
                latencies.append(ms)
                statuses[st] = statuses.get(st, 0) + 1
                if st >= 500 or st != 200:
                    failed = True
        elapsed = time.perf_counter() - t_start
        latencies.sort()
        p95_idx = min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)
        p95 = latencies[p95_idx] if latencies else 0.0
        rps = requests_per_endpoint / elapsed if elapsed > 0 else 0.0
        cold_max = max((ms for _, ms in cold_latencies), default=0.0)
        print(
            f"[{name}] warmup_max_ms={cold_max:.1f} n={requests_per_endpoint} "
            f"conc={concurrency} rps={rps:.1f} median_ms={statistics.median(latencies):.1f} "
            f"p95_ms={p95:.1f} threshold_ms={max_p95_ms:.1f} statuses={statuses}"
        )
        if p95 > max_p95_ms:
            print(f"FAIL [{name}]: steady-state p95 {p95:.1f}ms exceeds {max_p95_ms:.1f}ms")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KHUSHI isolated HTTP load probe")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--requests", type=int, default=80)
    parser.add_argument("--max-p95-ms", type=float, default=100.0)
    args = parser.parse_args()
    sys.exit(
        run_load_suite(
            args.base_url.rstrip("/"),
            args.concurrency,
            args.requests,
            args.max_p95_ms,
        )
    )
