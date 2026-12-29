# agent-backend

LangGraph 后端：agent-chat-ui 的另一半，兼安全盒（hatch-os-lab）的 E2E 试验台。

先读 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：三层模型
（图 / Agent Server / API 契约）、官方留的二开扩展点、四阶段路线。
动手顺序以那份文档为准，不跳级。


---

**本仓库已合并入单仓库 [Camusama/hatch-os-lab](https://github.com/Camusama/hatch-os-lab)，后续开发都在那边进行；本仓库冻结，仅作历史记录。**

## 本地运行备忘

- `langgraph` CLI 不在 pyproject 依赖里，是单独装的：新环境先 `uv pip install --python .venv/bin/python "langgraph-cli[inmem]==0.5.2" "langgraph-api==0.20.7"`，再 `uv sync --inexact`（把被升到 2.x 的 mcp 换回锁定版本，原因见 docs/mcp-support.md），只 `uv sync` 起不来副本。
- 副本要逐个间隔启动（同时启动会静默死），LB 的 Caddy 用 lb_policy first（原因见 docs/agent-layer/README.md 的运维注记）。

## 代码在哪（src/agent/）

| 层 | 文件 |
|---|---|
| 进程入口（唯一会起后台线程的地方） | `server.py`；`auth.py` 登录门、`thread_owner.py` 线程归属 |
| 接口 `/hub/*` | `api.py` 只做 HTTP 转换 |
| 业务 | `conversations.py` 对话、`tasks.py` 任务登记、`subagents.py` 子对话、`routines.py` 例行任务、`maintenance.py` 清理、`system_view.py` 设置页现状、`archinfo.py`、`debug_view.py`、`approval_levels.py` |
| 装配与循环 | `graph.py` 只装配；`prompts.py`、`engines.py`、`loop_omb.py` |
| 工具 | `tools/`：本体按领域分文件，性质用 `@spec.declare` 声明，`registry.py` 统一套闸门 |
| 策略（纯函数） | `policy/approval.py`（与 sentinel 同一份）、`policy/decisions.py`；`dispatch.py`、`pace.decide`、`cells.vm_state` 同类；`policy/gate.py` 负责查库与弹卡 |
| 协调器 | `warden.py`、`warden_lease.py`、`pace.py` |
| 动 VM | `vmops.py`（授权 + 审计，必经）→ `vmprovider.py` 注册表 → `vm_local.py` / `vm_sprites.py`；`forks.py` 复制与上限、`cells.py` 睡与醒 |
| 客户端与库 | `lg_client.py`、`edge_client.py`、`home_client.py`、`docker_cli.py`、`containers.py`、`db.py`、`lg_store.py`（LangGraph 内部表只在这里碰）、`schema.py` |

依赖只能从上往下，`tests/layers_tests.py` 守着。测试：`tests/run_all.sh`（离线，约 12 秒）、`tests/run_db.sh`（一次性本地库）。
