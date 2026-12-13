"""Kestrel's background worker (Chapters 10, 11, 13 and 14).

- sends order confirmation emails from queue:email, with retries, growing delays and a dead-letter queue
- counts short-link clicks from queue:clicks in batches
- expires booking holds every minute
- exposes metrics on :9100 for Prometheus
"""
import json
import os
import random
import shutil
import sys
import time

import psycopg
import redis
from prometheus_client import Counter, Gauge, start_http_server
from psycopg.rows import dict_row

E = os.environ.get
DB = E("DATABASE_URL", "postgresql://kestrel:kestrel@db:5432/kestrel")
REPLICA = E("REPLICA_URL")
r = redis.Redis.from_url(E("REDIS_URL", "redis://cache:6379/0"), decode_responses=True)
SEND_S = float(E("EMAIL_SEND_MS", "800")) / 1000
FAIL_RATE = float(E("FAIL_EMAIL_RATE", "0"))
DELAYS = [1, 4, 16, 60, 240]          # seconds before tries 2 to 6; after the 5th failure: dead letter
SWEEP_EVERY = int(E("HOLD_SWEEP_SECONDS", "60"))

SENT = Counter("kestrel_emails_sent_total", "Confirmation emails sent")
FAILED = Counter("kestrel_email_failures_total", "Failed email attempts")
QLEN = Gauge("kestrel_queue_length", "Messages waiting", ["queue"])
OLDEST = Gauge("kestrel_queue_oldest_seconds", "Age of the oldest waiting email message")
DLQ = Gauge("kestrel_dead_letters", "Messages in the dead-letter queue")
LAG = Gauge("kestrel_replica_lag_seconds", "Replication lag of the read replica")
DISK = Gauge("kestrel_worker_disk_used_ratio", "Share of the worker's log disk in use")
EXPIRED = Counter("kestrel_holds_expired_total", "Holds released by the expiry sweep")


def logline(level, msg, **kw):
    """Logs go to stdout; in Mystery 5 also to a local file (flag:worker_log_file)."""
    want = r.get("flag:worker_log_level") or "INFO"
    if level == "DEBUG" and want != "DEBUG":
        return
    line = json.dumps({"time": time.strftime("%H:%M:%S"), "level": level, "msg": msg, **kw})
    print(line, flush=True)
    path = r.get("flag:worker_log_file")
    if path:
        try:
            with open(path, "a") as f:
                f.write(line + ("\n" + "x" * 8000 if level == "DEBUG" else "") + "\n")   # DEBUG lines are huge
        except OSError as e:  # disk full: the worker cannot write and gives up, as in Mystery 5
            print(json.dumps({"level": "ERROR", "msg": f"{e}"}), flush=True)
            sys.exit(1)


def db():
    return psycopg.connect(DB, row_factory=dict_row, autocommit=True, connect_timeout=3)


def send_confirmation(conn, msg):
    oid = msg["order_id"]
    row = conn.execute("SELECT confirmation_sent_at FROM orders WHERE id = %s", (oid,)).fetchone()
    if row is None or row["confirmation_sent_at"] is not None:
        logline("DEBUG", "skip: already sent or unknown order", order_id=oid)   # idempotent consumer
        return
    logline("DEBUG", "sending", order_id=oid, attempt=msg.get("attempt", 1))
    time.sleep(SEND_S)                                   # the fake email provider
    if random.random() < FAIL_RATE:
        raise RuntimeError("provider rejected the address")
    conn.execute("UPDATE orders SET confirmation_sent_at = now() WHERE id = %s AND confirmation_sent_at IS NULL", (oid,))
    SENT.inc()
    logline("INFO", "confirmation sent", order_id=oid)


def handle_email(conn, raw):
    msg = json.loads(raw)
    try:
        send_confirmation(conn, msg)
    except Exception as e:
        FAILED.inc()
        attempt = msg.get("attempt", 1)
        if attempt > len(DELAYS):
            r.lpush("queue:email:dead", json.dumps({**msg, "error": str(e)}))
            logline("ERROR", "moved to dead-letter queue", order_id=msg["order_id"], error=str(e))
        else:
            msg["attempt"] = attempt + 1
            r.zadd("queue:email:delayed", {json.dumps(msg): time.time() + DELAYS[attempt - 1]})
            logline("WARNING", "will retry", order_id=msg["order_id"], attempt=attempt, error=str(e))


def move_due_retries():
    for raw in r.zrangebyscore("queue:email:delayed", 0, time.time()):
        if r.zrem("queue:email:delayed", raw):
            r.rpush("queue:email", raw)


def flush_clicks(conn, counts):
    day = time.strftime("%Y-%m-%d")
    for code, n in counts.items():
        conn.execute("INSERT INTO daily_clicks (code, day, clicks) VALUES (%s, %s, %s) "
                     "ON CONFLICT (code, day) DO UPDATE SET clicks = daily_clicks.clicks + EXCLUDED.clicks", (code, day, n))
    counts.clear()


def expire_holds(conn):
    with conn.transaction():
        rows = conn.execute("UPDATE holds SET status = 'expired' WHERE status = 'active' AND expires_at < now() "
                            "RETURNING slot_id, seats").fetchall()
        for h in rows:
            conn.execute("UPDATE slots SET seats_taken = seats_taken - %s WHERE id = %s", (h["seats"], h["slot_id"]))
    if rows:
        EXPIRED.inc(len(rows))
        logline("INFO", "holds expired", count=len(rows))


def sweep_missed_confirmations(conn):
    """Orders committed but never queued (Chapter 10's gap): queue them again."""
    rows = conn.execute("SELECT id FROM orders WHERE confirmation_sent_at IS NULL "
                        "AND created_at < now() - interval '5 minutes' AND created_at > now() - interval '1 day' LIMIT 100").fetchall()
    for row in rows:
        r.rpush("queue:email", json.dumps({"type": "order_confirmation", "order_id": row["id"], "attempt": 1, "enqueued": time.time()}))


def update_gauges():
    QLEN.labels("email").set(r.llen("queue:email"))
    QLEN.labels("clicks").set(r.llen("queue:clicks"))
    DLQ.set(r.llen("queue:email:dead"))
    oldest = r.lindex("queue:email", -1)
    OLDEST.set(time.time() - json.loads(oldest).get("enqueued", time.time()) if oldest else 0)
    path = r.get("flag:worker_log_file")
    if path and os.path.exists(os.path.dirname(path)):
        u = shutil.disk_usage(os.path.dirname(path))
        DISK.set(u.used / u.total)
    if REPLICA:
        try:
            with psycopg.connect(REPLICA, connect_timeout=2) as c:
                v = c.execute("SELECT coalesce(extract(epoch FROM now() - pg_last_xact_replay_timestamp()), 0)").fetchone()[0]
                LAG.set(float(v))
        except Exception:
            pass


def main():
    start_http_server(9100)
    conn = db()
    counts, last_flush, last_sweep, last_gauges = {}, time.time(), 0, 0
    logline("INFO", "worker started")
    while True:
        try:
            item = r.brpop(["queue:email", "queue:clicks"], timeout=1)
            if not item:
                logline("DEBUG", "poll: queues empty")
            if item:
                queue, raw = item
                if queue == "queue:email":
                    handle_email(conn, raw)
                else:
                    c = json.loads(raw)["code"]
                    counts[c] = counts.get(c, 0) + 1
            now = time.time()
            if counts and now - last_flush > 60:
                flush_clicks(conn, counts)
                last_flush = now
            if now - last_sweep > SWEEP_EVERY:
                expire_holds(conn)
                sweep_missed_confirmations(conn)
                last_sweep = now
            if now - last_gauges > 5:
                move_due_retries()
                update_gauges()
                last_gauges = now
        except (psycopg.OperationalError, redis.ConnectionError) as e:
            logline("ERROR", "dependency unavailable, retrying", error=str(e)[:200])
            time.sleep(random.uniform(0.5, 2.0))
            try:
                conn = db()
            except Exception:
                pass


if __name__ == "__main__":
    main()
