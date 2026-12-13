#!/bin/bash
# Start a streaming replica of the "db" service (Chapter 9).
set -e
export PGPASSWORD=replicator
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  until pg_isready -h db -U kestrel; do sleep 1; done
  sleep 3
  pg_basebackup -h db -U replicator -D "$PGDATA" -R -X stream -P
  chmod 0700 "$PGDATA"
fi
exec postgres -c hot_standby=on -c max_standby_streaming_delay=60s
