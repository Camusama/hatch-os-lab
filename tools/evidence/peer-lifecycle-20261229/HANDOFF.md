# 同伴生命周期：接手清单（2026-12-29）

> 已由续单办完，结果见同目录 `REPORT.md`。以下是当时的清单，原样留着。

代码写完，离线、真库、前端检查、CI 都过。**没有合进 main，没有上线，真栈演练和电池都还没跑**：排在 task84 补跑、task85 后面。

1. 合并：把 origin/main 合进 `peer-lifecycle`，`0008` 若撞号就改号（它还没在线上库跑过，可以改）。`tests/run_all.sh`、`tests/run_db.sh`、前端检查、CI 全过再进 main。
2. 上线前：给 authd、sentinel、edge、peer-cell 镜像打回退标签；备份 authd 数据卷和 `connections` 表；确认没有对话在跑。
3. 上线：`tools/gen_secrets.sh` 补 `SENTINEL_TOKEN_CAROL` → `db/migrate.py` → 一起重建 authd、sentinel、edge、peer-bob、peer-alice → 重启控制面（现在缺 `MAIN_AGENT_TOKEN` 就不启动，演练期间另带 `CONTROLPLANE_TEST_PEERS=carol`）→ 重启后端。
   握手格式变了，edge 和同伴必须一起换；新后端和新控制面也要一起换。
4. 核对：alice / bob 已激活、第 1 代，问答和收发照常；方向分密钥、edge 口令没有回退。
5. 演练：`docker compose --profile peer-drill up -d peer-carol`，跑 `tools/peer_lifecycle_drill.py`；再在 :3080 设置页「连接」点一遍，被邀方用 `tools/peer_side.py`，截图。演练脚本还没在真栈上跑过。
6. 收尾：停掉 carol，控制面去掉测试开关重启。
7. 电池：最终状态上真页面跑 B1–B25 + B8b（有 B26 一并跑），B11 快速版；清掉测试数据，写 REPORT.md。

回退：换回旧镜像、旧控制面和旧后端。迁移只加了一列、一行连接和几条授权，旧版本不受影响。authd 若已换过代，要连数据卷备份一起还原。
