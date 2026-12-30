#!/bin/bash
# 要真库的测试：在 hatch 的 Docker 里起一个一次性 Postgres（只绑本机回环，用完即删），
# 用正式的迁移建表，再跑下面列出的每一组。不碰任何在用的库。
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
for i in $(seq 40); do (echo >"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null && break; sleep 0.25; done
export DATABASE_URL="$TEST_DATABASE_URL" AUTH_OWNER_UID="$TEST_OWNER_UID"
.venv/bin/python ../db/migrate.py
again=$(.venv/bin/python ../db/migrate.py | grep -v ^已有 || true)
[ -z "$again" ] || { echo "再跑一遍迁移还有动作：$again"; exit 1; }
# 每组测试各用一份刚建好的库，同时跑，互不干扰
out=$(mktemp -d); bad=0
run() {   # run <库名> <测试文件> [参数]
  psql -c "create database $1 template postgres_ready" >/dev/null
  local url="${TEST_DATABASE_URL%/postgres}/$1"
  echo 1 >"$out/$1.rc"   # 先记成没过，跑完且通过才改
  (TEST_DATABASE_URL="$url" DATABASE_URL="$url" .venv/bin/python "${@:2}" >"$out/$1" 2>&1 && echo 0 >"$out/$1.rc") &
}
docker exec "$N" psql -qU postgres -d template1 -c "create database postgres_ready template postgres"
run t_db tests/db_tests.py
run t_auth tests/auth_tests.py
run t_cards tests/card_decisions_db_tests.py
run t_conn tests/connection_db_tests.py
run t_scope tests/approval_scope_db_tests.py
run t_points tests/file_points_db_tests.py
run t_reconnect tests/checkpointer_db_tests.py
run t_queue tests/message_queue_db_tests.py
run t_outbox tests/outbox_db_tests.py
run t_connector tests/connector_db_tests.py
run t_dialog1 tests/dialog_db_tests.py langgraph
run t_dialog2 tests/dialog_db_tests.py toolcall
wait
for rc in "$out"/*.rc; do cat "${rc%.rc}"; [ "$(cat "$rc")" = 0 ] || bad=1; done
rm -rf "$out"
exit $bad
