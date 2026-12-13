# kestrel-lab

The companion lab for *System Design for Beginners* (Book 01 of the System Design Mastery series) by Roktim Ashraful.
It runs a small version of Kestrel Market, the book's fictional marketplace, on your own computer.

## Requirements

Docker with Docker Compose, Git and make. On Windows, use WSL 2. At least 8 GB of memory.

## Start

```
make check
make ch01
curl -s localhost:8080/v1/products/42
make load RATE=5
make help
```

Each chapter has a target (`make ch01` ... `make ch14`, `make mystery N=1`), described in the book's "Try it" boxes and in
Appendix A. `make down` stops everything; `make reset` also deletes the data.

## What is inside

| Path | What |
| --- | --- |
| `app/main.py` | The Kestrel API (FastAPI): products, orders, bookings, short links, health, metrics |
| `app/worker.py` | Background worker: emails with retries and a dead-letter queue, click counting, hold expiry |
| `app/retry.py` | Timeouts and retries with exponential backoff and jitter (Chapter 11) |
| `shortener/codes.py` | Short codes: counter blocks, scrambling, base62 (Chapter 13) |
| `db/` | Schema, seed data and the streaming replica (Chapters 6 and 9) |
| `haproxy/` | Load balancer configurations (Chapter 8) |
| `prometheus/`, `grafana/` | Metrics, alerts and the "Kestrel RED" dashboard (Chapter 12) |
| `tools/` | Load tester, estimation sheet, race test, hold-expiry demo, traffic generator |

Numbers on your laptop will differ from the book's. Look at the shape: what grows, what stays flat, and what happens
when you stop something.

All people, companies and data in the lab are fictional.
