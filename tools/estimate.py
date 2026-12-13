"""Fill-in estimation sheet (Chapter 5). Change any assumption with NAME=value arguments:

    python tools/estimate.py dau=100000 requests_per_user=10 peak_factor=4
"""
import sys

A = dict(dau=100_000, requests_per_user=10, peak_factor=4, read_share=0.9, per_server_rps=25,
         products=1_000_000, photos_per_product=3, photo_kb=500, page_views_per_user=3, page_mb=2.0,
         cdn_usd_per_gb=0.085, storage_usd_per_gb=0.023, server_usd=40, db_server_usd=80)
for arg in sys.argv[1:]:
    k, v = arg.split("=")
    A[k] = type(A[k])(float(v)) if isinstance(A[k], int) and "." not in v else float(v)

avg = A["dau"] * A["requests_per_user"] / 86_400
peak = avg * A["peak_factor"]
servers = int(-(-peak // A["per_server_rps"])) + 1
photos_tb = A["products"] * A["photos_per_product"] * A["photo_kb"] / 1e9
gb_day = A["dau"] * A["page_views_per_user"] * A["page_mb"] / 1000
mbit = gb_day * 1e9 * 8 / 86_400 / 1e6
cdn = max(0, gb_day * 30 - 1000) * A["cdn_usd_per_gb"]
storage = photos_tb * 1000 * A["storage_usd_per_gb"]
servers_cost = servers * A["server_usd"] + A["db_server_usd"]
rows = [
    ("Assumptions", ", ".join(f"{k}={v}" for k, v in A.items())),
    ("Average QPS", f"{avg:,.1f} req/s"),
    ("Peak QPS", f"{peak:,.1f} req/s ({peak * A['read_share']:,.0f} reads, {peak * (1 - A['read_share']):,.0f} writes)"),
    ("App servers (N + 1)", f"{servers}"),
    ("Photo storage", f"{photos_tb:,.2f} TB"),
    ("Page bandwidth", f"{gb_day:,.0f} GB/day, about {mbit:,.0f} Mbit/s average"),
    ("Monthly cost", f"CDN ${cdn:,.0f} + storage ${storage:,.0f} + servers ${servers_cost:,.0f} = ${cdn + storage + servers_cost:,.0f}"),
    ("Cost per user per month", f"${(cdn + storage + servers_cost) / A['dau']:.4f}"),
]
for k, v in rows:
    print(f"{k:<26} {v}")
print("\nPrices are dated examples (late 2026). Change one assumption at a time and see which results move by 10x.")
