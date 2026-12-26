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
