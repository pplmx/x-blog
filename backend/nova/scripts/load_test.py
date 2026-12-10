#!/usr/bin/env python3
"""Small dependency-light load generator for the e2e stack.

This is deliberately not a full load-testing framework: it gives the repo a
repeatable way to compare app-level latency/error metrics across worker counts
and database/cache configurations. Run it against the Nuxt origin or the
backend origin; the default paths exercise a page, the list API, and CJK
search.

Example:
    uv run python scripts/load_test.py --duration 30 --concurrency 20
"""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class Sample:
    latencies: list[float] = field(default_factory=list)
    statuses: dict[int, int] = field(default_factory=dict)
    errors: int = 0


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


async def worker(
    client: httpx.AsyncClient,
    path: str,
    stop_at: float,
    sample: Sample,
) -> None:
    while time.perf_counter() < stop_at:
        started = time.perf_counter()
        try:
            response = await client.get(path)
        except httpx.HTTPError:
            sample.errors += 1
        else:
            sample.latencies.append((time.perf_counter() - started) * 1000)
            sample.statuses[response.status_code] = sample.statuses.get(response.status_code, 0) + 1
            if response.status_code >= 400:
                sample.errors += 1


async def run(args: argparse.Namespace) -> int:
    headers = {"User-Agent": "xblog-load-test/1.0"}
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    timeout = httpx.Timeout(args.timeout)
    async with httpx.AsyncClient(
        base_url=args.base_url.rstrip("/"),
        headers=headers,
        limits=limits,
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        # One warm-up request per path avoids measuring DNS/TLS/first-render
        # costs as if they were steady-state latency.
        for path in args.paths:
            try:
                await client.get(path)
            except httpx.HTTPError as exc:
                print(f"warm-up failed for {path}: {exc}", file=sys.stderr)

        stop_at = time.perf_counter() + args.duration
        samples = [Sample() for _ in range(args.concurrency)]

        async def worker_for(index: int) -> None:
            while time.perf_counter() < stop_at:
                for path in args.paths:
                    await worker(client, path, stop_at, samples[index])
                    if time.perf_counter() >= stop_at:
                        return

        await asyncio.gather(*(worker_for(index) for index in range(args.concurrency)))

    sample = Sample()
    for item in samples:
        sample.latencies.extend(item.latencies)
        sample.errors += item.errors
        for status, count in item.statuses.items():
            sample.statuses[status] = sample.statuses.get(status, 0) + count

    total = len(sample.latencies) + sample.errors
    if total == 0:
        print("no requests completed", file=sys.stderr)
        return 1
    error_rate = sample.errors / total
    print(f"base_url: {args.base_url}")
    print(f"duration: {args.duration:.1f}s  concurrency: {args.concurrency}")
    print(f"requests: {total}  rps: {total / args.duration:.1f}")
    print(f"errors: {sample.errors} ({error_rate:.2%})")
    print(f"p50: {percentile(sample.latencies, 0.50):.1f} ms")
    print(f"p95: {percentile(sample.latencies, 0.95):.1f} ms")
    print(f"p99: {percentile(sample.latencies, 0.99):.1f} ms")
    print("statuses:", " ".join(f"{status}={count}" for status, count in sorted(sample.statuses.items())))
    return 1 if error_rate > args.max_error_rate else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:34567")
    parser.add_argument("--duration", type=float, default=15.0)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    parser.add_argument(
        "--path",
        action="append",
        dest="paths",
        default=None,
        help=(
            "Path to request; repeat to cycle through multiple paths "
            "(default: /, /api/posts?limit=10, /api/search?q=评论)"
        ),
    )
    args = parser.parse_args()
    if args.paths is None:
        args.paths = ["/", "/api/posts?limit=10", "/api/search?q=评论"]
    if args.duration <= 0 or args.concurrency <= 0:
        parser.error("--duration and --concurrency must be positive")
    return args


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
