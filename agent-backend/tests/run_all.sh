#!/bin/bash
# 全部离线测试，并行跑（各自独立进程，约 20 秒）。不连真实的库、模型、Docker。
#   agent-backend/tests/run_all.sh
# 要真库的 approval_scope_db_tests、auth_tests、db_tests、card_decisions_db_tests、dialog_db_tests 用 tests/run_db.sh；thread_owner_tests 要一次性实例，用法见文件头。
cd "$(dirname "$0")/.." || exit 1
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
for f in tests/*_tests.py tests/loop_conformance.py; do
  n=$(basename "$f" .py)
  case $n in auth_tests|db_tests|connector_db_tests|card_decisions_db_tests|dialog_db_tests|approval_scope_db_tests|message_queue_db_tests|outbox_db_tests|thread_owner_tests) continue ;; esac
  (env -i HOME="$HOME" PATH=/usr/bin:/bin .venv/bin/python "$f" >"$out/$n.log" 2>&1; echo $? >"$out/$n.rc") &
done
wait
bad=0
for rc in "$out"/*.rc; do
  n=$(basename "$rc" .rc)
  if [ "$(cat "$rc")" = 0 ]; then echo "过    $n（$(grep -c '^PASS' "$out/$n.log") 条）"
  else bad=1; echo "不过  $n"; { grep -v '^PASS' "$out/$n.log" || true; } | tail -25 | sed 's/^/      /'; fi
done
exit $bad
