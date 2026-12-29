#!/bin/bash
# 要真库的测试：在 hatch 的 Docker 里起一个一次性 Postgres（只绑本机回环，用完即删），
# 照正式顺序建表，再跑 auth_tests。不碰任何在用的库。
set -euo pipefail
cd "$(dirname "$0")/.."
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
N=hatch-test-pg-$$ PORT=${TEST_PG_PORT:-55432}
export TEST_OWNER_UID=11111111-1111-4111-8111-111111111111 TEST_OTHER_UID=22222222-2222-4222-8222-222222222222
export TEST_DATABASE_URL="postgresql://postgres:test@127.0.0.1:$PORT/postgres"
docker run -d --rm --name "$N" -e POSTGRES_PASSWORD=test -p "127.0.0.1:$PORT:5432" --tmpfs /var/lib/postgresql/data postgres:16-alpine >/dev/null
trap 'docker rm -f "$N" >/dev/null' EXIT
for i in $(seq 60); do docker exec "$N" psql -qU postgres -h 127.0.0.1 -c 'select 1' >/dev/null 2>&1 && break; sleep 0.5; done
psql() { docker exec -i "$N" psql -qU postgres -v ON_ERROR_STOP=1 "$@"; }
psql <tests/supabase_stub.sql
psql -c "insert into auth.users values ('$TEST_OWNER_UID'), ('$TEST_OTHER_UID')"
psql <../services/postgres/10-init.sql 2>&1 | { grep -v NOTICE || true; }
psql <db/schema.sql 2>&1 | { grep -v NOTICE || true; }
.venv/bin/python - <<'P'
import os
from langgraph.checkpoint.postgres import PostgresSaver
from agent import loop_events
with PostgresSaver.from_conn_string(os.environ["TEST_DATABASE_URL"]) as s:
    s.setup()
    for q in loop_events._SCHEMA.split(";"):
        if q.strip():
            s.conn.execute(q)
P
psql -v owner_uid="$TEST_OWNER_UID" <db/auth-rls.sql >/dev/null
for i in $(seq 40); do (echo >"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null && break; sleep 0.25; done
.venv/bin/python tests/auth_tests.py
