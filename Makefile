# Kestrel Market companion lab for "System Design for Beginners". Run `make help`.
SHELL := /bin/bash
DC := docker compose --env-file .env --env-file .run.env
ALL_PROFILES := --profile lb --profile replica --profile queue --profile monitoring --profile traffic --profile tools
RUN := $(DC) --profile tools run --rm --no-deps tools
PSQL := $(DC) exec -T db psql -U kestrel -d kestrel
RATE ?= 10
SECONDS ?= 30
URL ?= /v1/products/{rand}
N ?= 2
ID ?= 1
PRICE ?= 5600
MS ?= 500
CACHE ?= on
RETRY ?= backoff
FIX ?= lock

.PHONY: help check up down reset ch01 ch04 ch07 ch08 ch09 ch10 ch11 ch12 ch13 ch14 load load-writes api estimate psql \
        explain add-index add-indexes-all drop-indexes cache-stats db-stats set-price stop-app start-app lag replica-delay \
        read-both stop-worker start-worker queue-len dlq stop-db start-db break logs shorten race hold-expiry mystery fix

help: ## List every target
	@grep -E '^[a-z0-9-]+:.*## ' Makefile | sed 's/:.*## /\t/' | expand -t 18

.run.env:
	@touch .run.env

check: ## Check Docker, Compose and free ports
	@docker --version && docker compose version
	@for p in 8080 5432 6379; do (echo > /dev/tcp/127.0.0.1/$$p) >/dev/null 2>&1 && echo "port $$p is in use" || echo "port $$p free"; done

define start
	@printf '%s\n' $(1) > .run.env
	@$(DC) $(ALL_PROFILES) stop >/dev/null 2>&1 || true
	@$(DC) $(2) up -d --build --remove-orphans
	@echo "Waiting for Kestrel..."; for i in $$(seq 1 60); do curl -sf localhost:8080/health >/dev/null && break; sleep 2; done
	@echo "Kestrel is up: http://localhost:8080/v1/products/42"
endef

ch01: ## One server, no cache (Chapters 1, 3, 6)
	$(call start,WORK_MS=100 CACHE=off REVIEW_SUMMARY=live HAPROXY_CFG=single,)
ch04: ## One server with live review counts: the slow tail (Chapter 4)
	$(call start,WORK_MS=20 CACHE=off REVIEW_SUMMARY=live HAPROXY_CFG=single,)
ch07: ## Cache-aside on or off: make ch07 CACHE=on|off (Chapter 7)
	$(call start,WORK_MS=20 CACHE=$(CACHE) HAPROXY_CFG=single,)
ch08: ## HAProxy in front of three servers (Chapter 8)
	$(call start,WORK_MS=20 CACHE=on HAPROXY_CFG=haproxy,--profile lb)
ch09: ## Leader plus a streaming read replica (Chapter 9)
	$(call start,WORK_MS=20 CACHE=on HAPROXY_CFG=haproxy REPLICA_URL=postgresql://kestrel:kestrel@replica:5432/kestrel,--profile lb --profile replica)
ch10: ## Order emails on a queue with a worker (Chapter 10)
	$(call start,WORK_MS=20 CACHE=on QUEUE=on HAPROXY_CFG=haproxy,--profile lb --profile queue)
ch11: ## Retry policy: make ch11 RETRY=instant|backoff (Chapter 11)
	$(call start,WORK_MS=20 CACHE=on QUEUE=on RETRY=$(RETRY) HAPROXY_CFG=haproxy,--profile lb --profile queue)
ch12: ## Prometheus + Grafana at http://localhost:3000 (Chapter 12)
	$(call start,WORK_MS=20 CACHE=on QUEUE=on RETRY=backoff HAPROXY_CFG=haproxy,--profile lb --profile queue --profile monitoring)
ch13: ## Short links with click counting (Chapter 13)
	$(call start,WORK_MS=5 CACHE=on QUEUE=on RETRY=backoff HAPROXY_CFG=haproxy,--profile lb --profile queue)
ch14: ## Booking service: make ch14 FIX=none|unique|lock|version (Chapter 14)
	$(call start,WORK_MS=5 CACHE=on QUEUE=on FIX=$(FIX) HAPROXY_CFG=haproxy,--profile lb --profile queue)

load: ## Load test: make load RATE=25 SECONDS=60 URL=/v1/products/1
	@$(RUN) python tools/load.py --rate $(RATE) --seconds $(SECONDS) --url '$(URL)' --base http://lb:8080
load-writes: ## Load test the stock-update write path (Chapter 6)
	@$(RUN) python tools/load.py --rate $(RATE) --seconds $(SECONDS) --url '/v1/products/{rand}/stock' --base http://lb:8080
api: ## Print example API calls (Chapter 3)
	@echo 'curl -s localhost:8080/v1/products/42'
	@echo 'curl -s "localhost:8080/v1/products?limit=3"'
	@echo 'curl -s -X POST localhost:8080/v1/products -H "Content-Type: application/json" -H "Authorization: Bearer lab-seller-token" -d '"'"'{"title":"Linen apron","price":{"amount":3200,"currency":"USD"},"stock":12}'"'"
	@echo 'curl -s -i -X POST localhost:8080/v1/orders -H "Content-Type: application/json" -H "Idempotency-Key: try-me-1" -d '"'"'{"product_id":42}'"'"
estimate: ## Fill-in estimation sheet: make estimate ARGS="dau=300000 peak_factor=6" (Chapter 5)
	@$(RUN) python tools/estimate.py $(ARGS)
psql: ## Open a SQL prompt on the leader
	@$(DC) exec db psql -U kestrel -d kestrel
explain: ## Show the query plan for one seller's products (Chapter 6)
	@$(PSQL) -c "EXPLAIN ANALYZE SELECT * FROM products WHERE seller_id = 9 ORDER BY id LIMIT 20;" -c "EXPLAIN ANALYZE SELECT count(*) FROM products WHERE seller_id = 12;"
add-index: ## Add the index on products(seller_id)
	@$(PSQL) -c "CREATE INDEX IF NOT EXISTS products_seller_idx ON products (seller_id);"
add-indexes-all: ## Add three extra indexes on products (Chapter 6 Failure Walk)
	@$(PSQL) -c "CREATE INDEX IF NOT EXISTS p_price ON products (price_cents); CREATE INDEX IF NOT EXISTS p_rating ON products (rating_avg); CREATE INDEX IF NOT EXISTS p_created ON products (created_at);"
drop-indexes: ## Remove the extra indexes
	@$(PSQL) -c "DROP INDEX IF EXISTS p_price; DROP INDEX IF EXISTS p_rating; DROP INDEX IF EXISTS p_created; DROP INDEX IF EXISTS products_seller_idx;"
cache-stats: ## Cache hit ratio (Chapter 7)
	@$(DC) exec -T cache valkey-cli INFO stats | awk -F: '/keyspace_hits/{h=$$2} /keyspace_misses/{m=$$2} END{printf "hits %d  misses %d  hit ratio %.1f%%\n", h, m, (h+m)?100*h/(h+m):0}'
db-stats: ## Database transactions per second over 5 seconds
	@a=$$($(PSQL) -tA -c "SELECT xact_commit+xact_rollback FROM pg_stat_database WHERE datname='kestrel'"); sleep 5; \
	 b=$$($(PSQL) -tA -c "SELECT xact_commit+xact_rollback FROM pg_stat_database WHERE datname='kestrel'"); echo "database: $$(( (b-a)/5 )) transactions/s"
set-price: ## Change a price directly in the database: make set-price ID=1 PRICE=5600
	@$(PSQL) -c "UPDATE products SET price_cents = $(PRICE) WHERE id = $(ID);"
stop-app: ## Stop one app server: make stop-app N=2 (Chapter 8)
	@$(DC) stop app$(N)
start-app: ## Start it again
	@$(DC) --profile lb start app$(N)
lag: ## Replication lag, every second (Chapter 9)
	@for i in $$(seq 1 20); do $(DC) exec -T replica psql -U kestrel -d kestrel -tA -c "SELECT 'lag ms: ' || coalesce(round(extract(epoch from now() - pg_last_xact_replay_timestamp())*1000), 0)"; sleep 1; done
replica-delay: ## Delay the replica: make replica-delay MS=500
	@$(DC) exec -T replica psql -U kestrel -d kestrel -c "ALTER SYSTEM SET recovery_min_apply_delay = '$(MS)ms';" -c "SELECT pg_reload_conf();"
read-both: ## Read a price from the leader and the replica: make read-both ID=1
	@$(RUN) python tools/read_both.py $(ID)
stop-worker: ## Stop the queue worker (Chapter 10)
	@$(DC) stop worker
start-worker: ## Start it again
	@$(DC) --profile queue start worker
queue-len: ## Messages waiting in the email queue, every 2 seconds
	@for i in $$(seq 1 30); do echo "email queue: $$($(DC) exec -T cache valkey-cli LLEN queue:email)"; sleep 2; done
dlq: ## Show the dead-letter queue
	@$(DC) exec -T cache valkey-cli LRANGE queue:email:dead 0 20
stop-db: ## Stop the database (Chapter 11)
	@$(DC) stop db
start-db: ## Start it again
	@$(DC) start db
break: ## Make 3% of checkouts fail (Chapter 12)
	@$(DC) exec -T cache valkey-cli SET flag:checkout_fail_rate 0.03 >/dev/null && echo "3% of checkouts now fail. Undo: make reset-flags"
reset-flags: ## Remove every fault flag
	@$(DC) exec -T cache sh -c 'valkey-cli --scan --pattern "flag:*" | xargs -r valkey-cli DEL' >/dev/null; echo "flags cleared"
logs: ## Every log line for one request: make logs ID=req_...
	@$(DC) $(ALL_PROFILES) logs --no-color 2>/dev/null | grep -F '$(ID)' || echo "no lines for $(ID)"
shorten: ## Create a short link: make shorten URL=https://kestrel.example/products/42
	@curl -s -X POST localhost:8080/v1/links -H "Content-Type: application/json" -H "Authorization: Bearer lab-seller-token" -d '{"long_url":"$(URL)"}'; echo
race: ## 50 buyers try for the last seat at once (Chapter 14)
	@$(RUN) python tools/race.py
hold-expiry: ## Watch an abandoned hold release its seat (Chapter 14)
	@$(RUN) python tools/hold_expiry.py

mystery: ## Start a Chapter 15 mystery: make mystery N=1..5
	$(call start,WORK_MS=20 CACHE=on QUEUE=on RETRY=backoff HAPROXY_CFG=haproxy READ_PRODUCTS_FROM_REPLICA=on REPLICA_URL=postgresql://kestrel:kestrel@replica:5432/kestrel,--profile lb --profile replica --profile queue --profile monitoring --profile traffic)
	@$(MAKE) --no-print-directory reset-flags
	@case $(N) in \
	 1) $(PSQL) -c "DROP INDEX IF EXISTS products_seller_category_idx; DROP INDEX IF EXISTS products_seller_idx;" >/dev/null; \
	    echo "Monday: a new 'products by category' filter went live a minute ago." ;; \
	 2) $(DC) exec -T replica psql -U kestrel -d kestrel -c "ALTER SYSTEM SET recovery_min_apply_delay = '40s';" -c "SELECT pg_reload_conf();" >/dev/null; \
	    echo "Tuesday 02:00: the nightly report has started." ;; \
	 3) $(DC) exec -T cache valkey-cli MSET flag:slow_bookings_ms 4500 flag:app_230_retries 1 >/dev/null; \
	    echo "Wednesday: app version 2.3.0 is on buyers' phones." ;; \
	 4) $(DC) exec -T cache valkey-cli SET flag:health_mode deep_products >/dev/null; \
	    $(DC) exec -d db psql -U kestrel -d kestrel -c "BEGIN; LOCK TABLE products IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(120); COMMIT;"; \
	    echo "Thursday 16:28: a deploy is running a migration." ;; \
	 5) $(DC) exec -T cache valkey-cli MSET flag:worker_log_level DEBUG flag:worker_log_file /worker-logs/worker.log >/dev/null; \
	    echo "Friday: emails have been quiet since last night..." ;; \
	esac
	@echo "Investigate with Grafana (http://localhost:3000), make logs ID=..., make db-stats. Then: make fix N=$(N)"

fix: ## Apply the fix for a mystery: make fix N=1..5
	@case $(N) in \
	 1) $(PSQL) -c "CREATE INDEX IF NOT EXISTS products_seller_category_idx ON products (seller_id, category);" ;; \
	 2) $(DC) exec -T replica psql -U kestrel -d kestrel -c "ALTER SYSTEM RESET recovery_min_apply_delay;" -c "SELECT pg_reload_conf();" ;; \
	 3) $(DC) exec -T cache valkey-cli DEL flag:slow_bookings_ms >/dev/null; $(DC) exec -T cache valkey-cli SET flag:require_idempotency_key 1 ;; \
	 4) $(DC) exec -T cache valkey-cli SET flag:health_mode deep >/dev/null; \
	    $(PSQL) -c "SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query LIKE 'BEGIN; LOCK TABLE products%';" ;; \
	 5) $(DC) exec -T cache valkey-cli MSET flag:worker_log_level INFO >/dev/null; $(DC) exec -T cache valkey-cli DEL flag:worker_log_file >/dev/null; \
	    $(DC) --profile queue restart worker ;; \
	esac
	@echo "Fix for mystery $(N) applied. Watch the graphs recover."

up: ch01 ## Same as ch01
down: ## Stop everything (data is kept)
	@$(DC) $(ALL_PROFILES) down
reset: ## Stop everything and delete the lab's data
	@$(DC) $(ALL_PROFILES) down -v; rm -f .run.env; echo "lab reset"
