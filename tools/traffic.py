"""Steady background traffic for dashboards and the Chapter 15 mysteries."""
import os
import random
import time
import uuid

import httpx
import redis

BASE = os.environ.get("BASE", "http://lb:8080")
r = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://cache:6379/0"), decode_responses=True)
c = httpx.Client(base_url=BASE, timeout=10)

while True:
    try:
        x = random.random()
        if x < 0.70:
            c.get(f"/v1/products/{random.randint(1, 1000)}")
        elif x < 0.82:
            c.get("/v1/sellers/9/products", params={"category": random.choice(["mugs", "bowls", "vases"])})
        elif x < 0.94:
            c.get("/v1/products", params={"limit": 20})
        elif x < 0.985:
            c.post("/v1/orders", json={}, headers={"Idempotency-Key": uuid.uuid4().hex})
        else:
            slot = random.randint(3, 20)
            if r.get("flag:app_230_retries"):
                # app 2.3.0: 4-second timeout, then a retry without an idempotency key (Mystery 3)
                try:
                    c.post(f"/v1/slots/{slot}/holds", timeout=4)
                except httpx.TimeoutException:
                    c.post(f"/v1/slots/{slot}/holds", timeout=10)
            else:
                c.post(f"/v1/slots/{slot}/holds", headers={"Idempotency-Key": uuid.uuid4().hex})
    except Exception:
        pass
    time.sleep(random.expovariate(20))   # about 20 requests per second
