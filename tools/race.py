"""Fifty buyers try to book the last seat at the same moment (Chapter 14)."""
import asyncio
import os
import time

import httpx
import psycopg
import redis

BASE = os.environ.get("BASE", "http://lb:8080")
DB = os.environ.get("DATABASE_URL", "postgresql://kestrel:kestrel@db:5432/kestrel")


def sql(s):
    with psycopg.connect(DB, autocommit=True) as c:
        cur = c.execute(s)
        return cur.fetchone()[0] if cur.description else ""


async def main():
    sql("DELETE FROM bookings WHERE slot_id = 1")
    sql("DELETE FROM holds WHERE slot_id = 1")
    sql("UPDATE slots SET capacity = 20, seats_taken = 19, version = 0 WHERE id = 1")
    r = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://cache:6379/0"), decode_responses=True)
    r.delete("stats:version_retries")
    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        t0 = time.perf_counter()
        rs = await asyncio.gather(*[c.post("/v1/slots/1/holds", headers={"Authorization": f"Bearer lab-buyer-{100 + i}"})
                                    for i in range(50)], return_exceptions=True)
        took = time.perf_counter() - t0
    codes = [getattr(x, "status_code", "error") for x in rs]
    print(f"confirmed holds: {codes.count(201)}   full: {codes.count(409)}   other: {len(codes) - codes.count(201) - codes.count(409)}")
    print(f"race took {took * 1000:.0f} ms")
    print("slot 1 now:", sql("SELECT 'capacity ' || capacity || ', seats_taken ' || seats_taken FROM slots WHERE id = 1"),
          "| active holds:", sql("SELECT count(*) FROM holds WHERE slot_id = 1 AND status = 'active'"))
    print("version-check retries:", r.get("stats:version_retries") or 0)


asyncio.run(main())
