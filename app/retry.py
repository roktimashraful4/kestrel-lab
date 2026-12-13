"""Timeouts and retries (Chapter 11).

RETRY=none     one attempt, no timeout beyond the driver default
RETRY=instant  up to 4 attempts, retried immediately, no statement timeout (the festival-morning setup)
RETRY=backoff  up to 4 attempts with exponential backoff and full jitter, 250 ms statement timeout
"""
import os
import random
import time

import psycopg

MODE = os.environ.get("RETRY", "none")
BASE_S = float(os.environ.get("RETRY_BASE_MS", "100")) / 1000
CAP_S = float(os.environ.get("RETRY_CAP_MS", "1000")) / 1000
MAX_ATTEMPTS = 1 if MODE == "none" else 4
STATEMENT_TIMEOUT_MS = 250 if MODE == "backoff" else 0

RETRYABLE = (psycopg.OperationalError, psycopg.errors.QueryCanceled)


class Unavailable(Exception):
    """Raised when a dependency is still failing after the allowed attempts."""


def with_retries(fn, deadline_s=1.0):
    """Run fn(); retry retryable database errors according to RETRY.

    fn must be safe to repeat (a read, or a write protected by an idempotency key).
    """
    start = time.monotonic()
    last = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            return fn()
        except RETRYABLE as e:  # timeouts, dropped connections, database restarting
            last = e
            if attempt == MAX_ATTEMPTS - 1:
                break
            if MODE == "backoff":
                limit = min(CAP_S, BASE_S * 2 ** attempt)   # 100 ms, 200 ms, 400 ms ... up to the cap
                delay = random.uniform(0, limit)              # full jitter
                if time.monotonic() - start + delay > deadline_s:
                    break                                     # the request's deadline is spent
                time.sleep(delay)
            # MODE == "instant": retry at once (the retry storm of Figure 11.3)
    raise Unavailable(str(last))
