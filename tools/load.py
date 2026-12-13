"""Open-loop load tester: sends RATE requests per second for SECONDS seconds, whatever the server does,
and prints requests, errors and latency percentiles every second (Chapters 1, 4, 7, 8, 11, 13).

    python tools/load.py --rate 25 --seconds 60 --url /v1/products/1

URL may contain {rand} (a product id from 1 to 1000). POST is used for /v1/orders and /holds.
"""
import argparse
import asyncio
import random
import statistics
import time
import uuid

import httpx


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    k = max(0, min(len(values) - 1, int(round(p / 100 * len(values) + 0.5)) - 1))
    return values[k]


DONE = []   # (finish time, latency ms, error?)


async def one(client, url, method, ids):
    t0 = time.perf_counter()
    err = False
    try:
        if method == "POST":
            r = await client.post(url, json={}, headers={"Idempotency-Key": uuid.uuid4().hex})
        elif method == "PATCH":
            r = await client.patch(url, json={})
        else:
            r = await client.get(url, follow_redirects=False)
        if r.status_code >= 500:
            err = True
            ids.append(r.headers.get("x-request-id", "?"))
    except Exception:
        err = True
    t1 = time.perf_counter()
    DONE.append((t1, (t1 - t0) * 1000, err))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, default=10)
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--url", default="/v1/products/{rand}")
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--method", default="")
    ap.add_argument("--timeout", type=float, default=60)
    a = ap.parse_args()
    method = a.method or ("POST" if a.url.startswith("/v1/orders") or a.url.endswith("/holds") else
                          "PATCH" if a.url.endswith("/stock") else "GET")
    print(f"{method} {a.base}{a.url} at {a.rate:g} req/s for {a.seconds} s")
    print(f"{'sec':>4} {'sent':>5} {'done':>5} {'errors':>6} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8} {'mean ms':>8}")
    limits = httpx.Limits(max_connections=2000, max_keepalive_connections=200)
    async with httpx.AsyncClient(base_url=a.base, timeout=a.timeout, limits=limits) as client:
        tasks, failed_ids = [], []
        start = time.perf_counter()
        sent = 0
        for sec in range(a.seconds):
            n = int(a.rate * (sec + 1)) - int(a.rate * sec)
            for i in range(n):
                url = a.url.replace("{rand}", str(random.randint(1, 1000)))
                tasks.append(asyncio.create_task(one(client, url, method, failed_ids)))
                sent += 1
                await asyncio.sleep(max(0, (start + sec + (i + 1) / max(n, 1)) - time.perf_counter()))
            await asyncio.sleep(max(0, start + sec + 1 - time.perf_counter()))
            lo, hi = start + sec, start + sec + 1
            win = [d for d in DONE if lo <= d[0] < hi]
            lat = [d[1] for d in win]
            print(f"{sec + 1:>4} {sent:>5} {len(DONE):>5} {sum(d[2] for d in win):>6} {pct(lat, 50):>8.0f} "
                  f"{pct(lat, 95):>8.0f} {pct(lat, 99):>8.0f} {statistics.mean(lat) if lat else 0:>8.0f}")
        await asyncio.gather(*tasks, return_exceptions=True)
    lat = [d[1] for d in DONE]
    print(f"total: {len(DONE)} done, {sum(d[2] for d in DONE)} errors; "
          f"p50 {pct(lat, 50):.0f} ms, p99 {pct(lat, 99):.0f} ms, mean {statistics.mean(lat) if lat else 0:.0f} ms")
    if failed_ids:
        print("some failed request IDs (use `make logs ID=...`):", ", ".join(failed_ids[:5]))


if __name__ == "__main__":
    asyncio.run(main())
