"""Create a hold that expires in 30 seconds, never pay, and watch the worker release the seat (Chapter 14)."""
import os
import time

import psycopg

DB = os.environ.get("DATABASE_URL", "postgresql://kestrel:kestrel@db:5432/kestrel")
c = psycopg.connect(DB, autocommit=True)


def one(s):
    return c.execute(s).fetchone()[0]


c.execute("DELETE FROM holds WHERE slot_id = 2")
c.execute("UPDATE slots SET capacity = 20, seats_taken = 0 WHERE id = 2")
with c.transaction():
    c.execute("UPDATE slots SET seats_taken = seats_taken + 1 WHERE id = 2")
    c.execute("INSERT INTO holds (slot_id, buyer_id, expires_at) VALUES (2, 7, now() + interval '30 seconds')")
print("hold created, expires in 30 s; seats_taken =", one("SELECT seats_taken FROM slots WHERE id = 2"))
for i in range(30):
    time.sleep(5)
    st = one("SELECT status FROM holds WHERE slot_id = 2 ORDER BY id DESC LIMIT 1")
    print(f"{(i + 1) * 5:>4} s  hold: {st:<8} seats_taken: {one('SELECT seats_taken FROM slots WHERE id = 2')}")
    if st == "expired":
        print("released by the worker's sweep.")
        break
