"""Read one product's price from the leader and the replica at the same moment (Chapter 9)."""
import sys

import psycopg

pid = int(sys.argv[1]) if len(sys.argv) > 1 else 1
for name, url in (("leader", "postgresql://kestrel:kestrel@db:5432/kestrel"),
                  ("replica", "postgresql://kestrel:kestrel@replica:5432/kestrel")):
    with psycopg.connect(url, connect_timeout=3) as c:
        v = c.execute("SELECT price_cents FROM products WHERE id = %s", (pid,)).fetchone()[0]
    print(f"{name:<8} product {pid}: price_cents = {v}")
