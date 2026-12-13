"""Kestrel Market, companion lab application for System Design for Beginners.

One FastAPI app. Environment variables switch on the behaviour each chapter describes
(see the Makefile for the settings each `make chNN` uses).
"""
import json
import logging
import os
import random
import sys
import time
import uuid

import psycopg
import redis
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import retry  # noqa: E402
from shortener.codes import Allocator  # noqa: E402

E = os.environ.get
SERVER = E("SERVER_NAME", "app-1")
WORK_MS = float(E("WORK_MS", "20"))                 # synthetic processor work per product page
CACHE_ON = E("CACHE", "off") == "on"
CACHE_TTL = int(E("CACHE_TTL", "60"))
REVIEW_SUMMARY = E("REVIEW_SUMMARY", "stored")      # live: count reviews on every view (Chapter 4)
QUEUE_ON = E("QUEUE", "off") == "on"
FIX = E("FIX", "lock")                              # booking race fix (Chapter 14)
PRODUCTS_FROM_REPLICA = E("READ_PRODUCTS_FROM_REPLICA", "off") == "on"
EMAIL_SEND_S = float(E("EMAIL_SEND_MS", "800")) / 1000

db_kwargs = {"row_factory": dict_row, "autocommit": True}
if retry.STATEMENT_TIMEOUT_MS:
    db_kwargs["options"] = f"-c statement_timeout={retry.STATEMENT_TIMEOUT_MS}"
pool_timeout = 0.5 if retry.MODE == "backoff" else 60.0
leader = ConnectionPool(E("DATABASE_URL", "postgresql://kestrel:kestrel@db:5432/kestrel"),
                        min_size=1, max_size=int(E("POOL_SIZE", "10")), timeout=pool_timeout,
                        kwargs=db_kwargs, open=False)
replica = None
if E("REPLICA_URL"):
    replica = ConnectionPool(E("REPLICA_URL"), min_size=1, max_size=5, timeout=pool_timeout, kwargs=db_kwargs, open=False)
r = redis.Redis.from_url(E("REDIS_URL", "redis://cache:6379/0"), decode_responses=True,
                         socket_timeout=0.5, socket_connect_timeout=0.5)

app = FastAPI(title="Kestrel Market lab")
REQS = Counter("kestrel_requests_total", "Requests", ["route", "method", "status"])
LAT = Histogram("kestrel_request_seconds", "Request duration", ["route", "method"],
                buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
CACHE_EV = Counter("kestrel_cache_total", "Cache lookups", ["result"])

log = logging.getLogger("kestrel")
logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)


def jlog(**fields):
    fields.setdefault("time", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    fields.setdefault("server", SERVER)
    log.info(json.dumps(fields))


# ---------- flags stored in the cache store (used by `make break` and the Chapter 15 mysteries) ----------
_flags = {}


def flag(name, default=None):
    now = time.monotonic()
    hit = _flags.get(name)
    if hit and now - hit[1] < 1.0:
        return hit[0]
    try:
        v = r.get("flag:" + name)
    except redis.RedisError:
        v = None
    _flags[name] = (v, now)
    return default if v is None else v


@app.on_event("startup")
def startup():
    leader.open(wait=False)
    if replica:
        replica.open(wait=False)


@app.exception_handler(HTTPException)
async def api_error(request: Request, exc: HTTPException):
    """Errors are part of the API: return the error body itself, with the request ID (Chapters 3 and 12)."""
    body = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
    body = {**body, "request_id": getattr(request.state, "rid", None)}
    return JSONResponse(body, status_code=exc.status_code)


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = request.headers.get("x-request-id") or "req_" + uuid.uuid4().hex[:8]
    request.state.rid = rid
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception as e:  # unhandled errors still get logged and counted
        jlog(level="error", request_id=rid, route=request.url.path, error=repr(e))
        response = JSONResponse({"error": "internal", "request_id": rid}, status_code=500)
    route = getattr(request.scope.get("route"), "path", request.url.path)
    dur = time.perf_counter() - start
    if route != "/metrics":
        REQS.labels(route, request.method, str(status)).inc()
        LAT.labels(route, request.method).observe(dur)
        jlog(level="error" if status >= 500 else "info", request_id=rid, route=f"{request.method} {route}",
             status=status, duration_ms=round(dur * 1000, 1))
    response.headers["X-Request-ID"] = rid
    response.headers["X-Server"] = SERVER
    return response


def q(sql, args=(), one=False, pool=None):
    """Run a read query with Chapter 11's timeout and retry policy."""
    p = pool or leader

    def run():
        with p.connection() as c:
            cur = c.execute(sql, args)
            return cur.fetchone() if one else cur.fetchall()
    try:
        return retry.with_retries(run)
    except retry.Unavailable:
        raise HTTPException(503, {"error": "database_unavailable", "message": "Please try again in a moment"})


def burn(ms):
    """Synthetic processor work, so one server has a real capacity limit (Chapter 1)."""
    end = time.perf_counter() + ms / 1000
    x = 0
    while time.perf_counter() < end:
        x += 1


def auth(authorization):
    if authorization == "Bearer lab-seller-token":
        return {"user_id": 9, "seller_id": 9}
    if authorization and authorization.startswith("Bearer lab-buyer-"):
        return {"user_id": int(authorization.rsplit("-", 1)[1]), "seller_id": None}
    raise HTTPException(401, {"error": "unauthenticated", "message": "Send Authorization: Bearer <token>"})


# ---------- health ----------
@app.get("/health")
def health():
    mode = flag("health_mode", E("HEALTH_MODE", "deep"))
    if mode == "shallow":
        return {"ok": True, "server": SERVER}
    sql = "SELECT count(*) AS n FROM products WHERE id = 1" if mode == "deep_products" else "SELECT 1 AS n"
    try:
        with psycopg.connect(leader.conninfo, connect_timeout=1, options="-c statement_timeout=1000") as c:
            c.execute(sql)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=503)
    return {"ok": True, "server": SERVER}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---------- products (Chapters 1, 3, 4, 6, 7, 9) ----------
def load_product(pid, pool=None):
    row = q("SELECT id, seller_id, title, description, category, price_cents, stock, review_count, rating_avg "
            "FROM products WHERE id = %s", (pid,), one=True, pool=pool)
    if not row:
        return None
    if REVIEW_SUMMARY == "live":   # Chapter 4: counts thousands of reviews on every view
        s = q("SELECT count(*) AS c, coalesce(round(avg(stars), 2), 0) AS a FROM reviews WHERE product_id = %s",
              (pid,), one=True, pool=pool)
        row["review_count"], row["rating_avg"] = s["c"], s["a"]
    return {"id": str(row["id"]), "title": row["title"], "category": row["category"],
            "price": {"amount": row["price_cents"], "currency": "USD"}, "stock": row["stock"],
            "seller": {"id": str(row["seller_id"])}, "review_count": row["review_count"],
            "rating_avg": float(row["rating_avg"])}


@app.get("/v1/products/{pid}")
def get_product(pid: int, response: Response):
    burn(WORK_MS)
    key = f"product:v1:{pid}"
    if CACHE_ON:
        try:
            cached = r.get(key)
        except redis.RedisError:
            cached = None                    # cache down: slower, still correct
        if cached:
            CACHE_EV.labels("hit").inc()
            response.headers["Cache-Control"] = "public, max-age=60"
            return json.loads(cached)
        CACHE_EV.labels("miss").inc()
    pool = replica if (PRODUCTS_FROM_REPLICA and replica) else None
    product = load_product(pid, pool)
    if product is None:
        if CACHE_ON:
            try:
                r.set(key, json.dumps(None), ex=30)   # negative caching (Chapter 7)
            except redis.RedisError:
                pass
        raise HTTPException(404, {"error": "not_found", "message": f"No product {pid}"})
    if CACHE_ON:
        try:
            r.set(key, json.dumps(product), ex=CACHE_TTL + random.randint(-5, 5))   # TTL with jitter
        except redis.RedisError:
            pass
    response.headers["Cache-Control"] = "public, max-age=60"
    return product


@app.get("/v1/products")
def list_products(after: int = 0, limit: int = 20):
    limit = max(1, min(limit, 100))
    rows = q("SELECT id, title, price_cents FROM products WHERE id > %s ORDER BY id LIMIT %s", (after, limit))
    items = [{"id": str(x["id"]), "title": x["title"], "price": {"amount": x["price_cents"], "currency": "USD"}} for x in rows]
    nxt = f"/v1/products?after={rows[-1]['id']}&limit={limit}" if len(rows) == limit else None
    return {"items": items, "next": nxt}


@app.post("/v1/products", status_code=201)
def create_product(body: dict, response: Response, authorization: str = Header(None)):
    who = auth(authorization)
    if not who["seller_id"]:
        raise HTTPException(403, {"error": "forbidden", "message": "Only sellers can create products"})
    price = (body.get("price") or {}).get("amount")
    if not body.get("title"):
        raise HTTPException(400, {"error": "invalid_field", "field": "title", "message": "title is required"})
    if not isinstance(price, int) or price <= 0:
        raise HTTPException(400, {"error": "invalid_field", "field": "price.amount",
                                  "message": "price.amount must be a positive whole number of cents"})
    stock = int(body.get("stock", 0))
    row = q("INSERT INTO products (seller_id, title, price_cents, stock) VALUES (%s, %s, %s, %s) RETURNING id",
            (who["seller_id"], body["title"], price, stock), one=True)
    response.headers["Location"] = f"/v1/products/{row['id']}"
    return {"id": str(row["id"])}


@app.patch("/v1/products/{pid}/stock")
def set_stock(pid: int, body: dict = None, authorization: str = Header(None)):
    who = auth(authorization or "Bearer lab-seller-token")
    stock = int((body or {}).get("stock", random.randint(1, 50)))
    row = q("UPDATE products SET stock = %s WHERE id = %s AND seller_id = %s RETURNING id",
            (stock, pid, who["seller_id"]), one=True)
    if not row:
        raise HTTPException(403, {"error": "forbidden", "message": "You can only change your own products"})
    if CACHE_ON:
        try:
            r.delete(f"product:v1:{pid}")    # invalidate on change (Chapter 7)
        except redis.RedisError:
            pass
    return {"id": str(pid), "stock": stock}


@app.get("/v1/sellers/{sid}/products")
def seller_products(sid: int, category: str = None, limit: int = 20):
    if category:
        rows = q("SELECT id, title FROM products WHERE seller_id = %s AND category = %s ORDER BY id LIMIT %s",
                 (sid, category, limit))
    else:
        rows = q("SELECT id, title FROM products WHERE seller_id = %s ORDER BY id LIMIT %s", (sid, limit))
    return {"items": [{"id": str(x["id"]), "title": x["title"]} for x in rows]}


# ---------- orders (Chapters 3, 10, 11, 12) ----------
def send_email_now(order_id):
    time.sleep(EMAIL_SEND_S)  # the email provider's 800 ms


@app.post("/v1/orders", status_code=201)
def create_order(body: dict = None, idempotency_key: str = Header(None), authorization: str = Header(None)):
    body = body or {}
    buyer = auth(authorization or f"Bearer lab-buyer-{random.randint(1, 5000)}")["user_id"]
    pid = int(body.get("product_id", random.randint(1, 1000)))
    qty = int(body.get("quantity", 1))
    rate = float(flag("checkout_fail_rate", "0") or 0)
    if rate and random.random() < rate:   # `make break`: the payment provider rejects some checkouts
        raise HTTPException(502, {"error": "payment_provider", "message": "unexpected field 'status_v2'"})

    def place():
        with leader.connection() as c:
            with c.transaction():
                if idempotency_key:
                    old = c.execute("SELECT id, amount_cents FROM orders WHERE idempotency_key = %s",
                                    (idempotency_key,)).fetchone()
                    if old:
                        return old, False
                p = c.execute("UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s "
                              "RETURNING price_cents", (qty, pid, qty)).fetchone()
                if not p:
                    return None, False
                o = c.execute("INSERT INTO orders (buyer_id, product_id, quantity, amount_cents, idempotency_key) "
                              "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING "
                              "RETURNING id, amount_cents", (buyer, pid, qty, p["price_cents"] * qty, idempotency_key)).fetchone()
                if o is None:   # a concurrent duplicate won the race; roll back our stock change
                    raise psycopg.errors.UniqueViolation("duplicate idempotency key")
                return o, True
    try:
        order, new = retry.with_retries(place)
    except retry.Unavailable:
        raise HTTPException(503, {"error": "database_unavailable", "message": "We're taking orders again in a minute"})
    except psycopg.errors.UniqueViolation:
        order = q("SELECT id, amount_cents FROM orders WHERE idempotency_key = %s", (idempotency_key,), one=True)
        new = False
    if order is None:
        raise HTTPException(409, {"error": "insufficient_stock", "message": "Not enough stock", "field": "quantity"})
    if new:
        if QUEUE_ON:
            try:
                r.lpush("queue:email", json.dumps({"type": "order_confirmation", "order_id": order["id"], "attempt": 1,
                                                   "enqueued": time.time()}))
            except redis.RedisError:
                pass   # the worker's sweep sends confirmations that were never queued (Chapter 10)
        else:
            send_email_now(order["id"])   # Chapter 10's slow checkout
    return {"id": str(order["id"]), "amount": {"amount": order["amount_cents"], "currency": "USD"}}


@app.get("/v1/orders/{oid}")
def get_order(oid: int):
    row = q("SELECT id, product_id, quantity, amount_cents, status, confirmation_sent_at FROM orders WHERE id = %s",
            (oid,), one=True)
    if not row:
        raise HTTPException(404, {"error": "not_found"})
    row["id"] = str(row["id"])
    return row


# ---------- bookings (Chapter 14) ----------
def _hold_none(c, slot, buyer):
    s = c.execute("SELECT seats_taken, capacity FROM slots WHERE id = %s", (slot,)).fetchone()
    time.sleep(0.005)   # read, decide, write: the gap the race slips through
    if s["seats_taken"] >= s["capacity"]:
        return None
    c.execute("UPDATE slots SET seats_taken = seats_taken + 1 WHERE id = %s", (slot,))
    return c.execute("INSERT INTO holds (slot_id, buyer_id, expires_at) VALUES (%s, %s, now() + interval '10 minutes') "
                     "RETURNING id", (slot, buyer)).fetchone()


def _hold_unique(c, slot, buyer):
    s = c.execute("SELECT seats_taken, capacity FROM slots WHERE id = %s", (slot,)).fetchone()
    time.sleep(0.005)
    seat = s["seats_taken"] + 1
    if seat > s["capacity"]:
        return None
    try:
        with c.transaction():   # savepoint
            h = c.execute("INSERT INTO holds (slot_id, buyer_id, seat_no, expires_at) "
                          "VALUES (%s, %s, %s, now() + interval '10 minutes') RETURNING id", (slot, buyer, seat)).fetchone()
    except psycopg.errors.UniqueViolation:
        return "taken"
    c.execute("UPDATE slots SET seats_taken = seats_taken + 1 WHERE id = %s", (slot,))
    return h


def _hold_lock(c, slot, buyer):
    s = c.execute("SELECT seats_taken, capacity FROM slots WHERE id = %s FOR UPDATE", (slot,)).fetchone()
    time.sleep(0.005)
    if s["seats_taken"] >= s["capacity"]:
        return None
    c.execute("UPDATE slots SET seats_taken = seats_taken + 1 WHERE id = %s", (slot,))
    return c.execute("INSERT INTO holds (slot_id, buyer_id, expires_at) VALUES (%s, %s, now() + interval '10 minutes') "
                     "RETURNING id", (slot, buyer)).fetchone()


def _hold_version(c, slot, buyer):
    for _ in range(10):
        s = c.execute("SELECT seats_taken, capacity, version FROM slots WHERE id = %s", (slot,)).fetchone()
        time.sleep(0.005)
        if s["seats_taken"] >= s["capacity"]:
            return None
        n = c.execute("UPDATE slots SET seats_taken = %s, version = %s WHERE id = %s AND version = %s",
                      (s["seats_taken"] + 1, s["version"] + 1, slot, s["version"])).rowcount
        if n == 1:
            return c.execute("INSERT INTO holds (slot_id, buyer_id, expires_at) "
                             "VALUES (%s, %s, now() + interval '10 minutes') RETURNING id", (slot, buyer)).fetchone()
        r.incr("stats:version_retries")
    return "retries_exhausted"


HOLD_FIX = {"none": _hold_none, "unique": _hold_unique, "lock": _hold_lock, "version": _hold_version}


@app.post("/v1/slots/{slot}/holds", status_code=201)
def create_hold(slot: int, authorization: str = Header(None), idempotency_key: str = Header(None)):
    buyer = auth(authorization or f"Bearer lab-buyer-{random.randint(1, 5000)}")["user_id"]
    if flag("require_idempotency_key") == "1" and not idempotency_key:
        raise HTTPException(400, {"error": "idempotency_key_required",
                                  "message": "Send an Idempotency-Key header with every booking request"})
    slow = float(flag("slow_bookings_ms", "0") or 0)
    if slow:
        time.sleep(slow / 1000)
    if idempotency_key:
        old = r.get("idem:hold:" + idempotency_key)
        if old:
            return json.loads(old)
    with leader.connection() as c:
        c.autocommit = False
        try:
            h = HOLD_FIX[FIX](c, slot, buyer)
            if h is None or isinstance(h, str):
                c.rollback()
                raise HTTPException(409, {"error": "slot_full", "message": "This slot is full", "detail": h})
            c.commit()
        finally:
            c.autocommit = True
    out = {"hold_id": str(h["id"]), "expires_in_seconds": 600}
    if idempotency_key:
        r.set("idem:hold:" + idempotency_key, json.dumps(out), ex=3600)
    return out


@app.post("/v1/holds/{hid}/payment")
def payment_notification(hid: int, body: dict = None):
    """Simulates the payment provider's notification. Safe to receive more than once."""
    ref = (body or {}).get("payment_ref", f"p_{hid}")
    with leader.connection() as c:
        with c.transaction():
            h = c.execute("SELECT id, slot_id, buyer_id, seats, status FROM holds WHERE id = %s FOR UPDATE", (hid,)).fetchone()
            if not h:
                raise HTTPException(404, {"error": "not_found"})
            b = c.execute("INSERT INTO bookings (slot_id, buyer_id, seats, hold_id, payment_ref) VALUES (%s, %s, %s, %s, %s) "
                          "ON CONFLICT (payment_ref) DO NOTHING RETURNING id", (h["slot_id"], h["buyer_id"], h["seats"], hid, ref)).fetchone()
            if b:
                c.execute("UPDATE holds SET status = 'converted' WHERE id = %s", (hid,))
    return {"ok": True, "duplicate": b is None}


@app.get("/v1/slots/{slot}")
def get_slot(slot: int):
    s = q("SELECT id, capacity, seats_taken FROM slots WHERE id = %s", (slot,), one=True)
    if not s:
        raise HTTPException(404, {"error": "not_found"})
    return {"id": str(s["id"]), "capacity": s["capacity"], "seats_left": max(0, s["capacity"] - s["seats_taken"])}


# ---------- short links (Chapter 13) ----------
def _reserve_block():
    row = q("UPDATE link_counter SET next_value = next_value + 1000 WHERE id = 1 RETURNING next_value - 1000 AS start", one=True)
    return row["start"]


allocator = Allocator(_reserve_block)


@app.post("/v1/links", status_code=201)
def create_link(body: dict, authorization: str = Header(None)):
    who = auth(authorization or "Bearer lab-seller-token")
    url = body.get("long_url", "")
    if not url.startswith(("https://", "http://")):
        raise HTTPException(400, {"error": "invalid_field", "field": "long_url", "message": "long_url must be an http(s) URL"})
    code = allocator.next_code()
    q("INSERT INTO links (code, long_url, owner_id) VALUES (%s, %s, %s) RETURNING code", (code, url, who["user_id"]), one=True)
    return {"code": code, "short_url": f"http://localhost:8080/r/{code}"}


@app.get("/r/{code}")
def redirect(code: str):
    key = "link:" + code
    try:
        url = r.get(key)
    except redis.RedisError:
        url = None
    if url is None:
        row = q("SELECT long_url FROM links WHERE code = %s AND deleted_at IS NULL", (code,), one=True)
        url = row["long_url"] if row else ""
        try:
            r.set(key, url, ex=86400 if url else 30)   # long TTL for links; short for "not found"
        except redis.RedisError:
            pass
    if not url:
        raise HTTPException(404, {"error": "not_found"})
    try:
        r.lpush("queue:clicks", json.dumps({"code": code, "ts": time.time()}))   # counted later, never waited on
    except redis.RedisError:
        pass
    return RedirectResponse(url, status_code=302)


@app.get("/")
def root():
    return PlainTextResponse("Kestrel Market lab. Try /v1/products/42\n")
