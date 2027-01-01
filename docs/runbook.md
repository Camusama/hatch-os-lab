# 从零跑起来（runbook）

按这个顺序，一套新的部署可以从仓库克隆走到能对话。所有路径
以仓库根目录为起点。密钥一律只进各处 `.env`（已 gitignore），
不进仓库。

## 0. 前置

- Docker（本项目在本机 Colima 上跑）、Node 20+ 与 pnpm、
  Python 3.12 与 uv、一个 OpenAI 兼容的模型网关、一个托管
  Postgres（本项目用 Supabase 免费档，会话池化串）。
- 本机隧道/域名是可选的（只为异地验收页面），不配也能本地跑。

## 1. VM 层（hatch-os-lab 本体）

> 本机现在跑在专用 VM `~/.colima-hatch` 上，所有 docker 命令必须先 `export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock`，见 `docs/vm-topology.md`。

```sh
cp .env.example .env   # 若无模板：需要 LAB_PG_DSN、HOME_API_TOKEN、
                       # VAULT_ADMIN_TOKEN、MAIN_AGENT_TOKEN 等，见各服务代码
docker compose up -d --build
```

- 沙箱要等后台把家目录挂好才起得来（见 `docs/storage-layer.md`），所以第一次 `up` 时它报「找不到文件夹」是正常的，编排层起来后第一条命令会把它建好。
- 起完 11 个服务（本地 postgres 在 profile `offline-seed` 里，默认不起）；四个口映射到宿主机 170xx，由平台层（`docs/platform-layer.md`）守着 180xx；authd write 面与
  家目录 API 只绑 127.0.0.1（18081 / 18083）。
- 口令全部在根 `.env`，缺一个 compose 就拒绝启动：`tools/gen_secrets.sh` 补缺，`--rotate 名字` 换新。
- 建表只有一个入口：`agent-backend/.venv/bin/python db/migrate.py`，按序号执行 `db/migrations/`，
  执行过的记在 `schema_migrations`。`run-cluster.sh` 每次启动会先跑它；服务运行时只核对版本，不建表。
  要改结构就加一个新序号的文件，发布过的不许改。

## 2. 编排层（agent-backend）

```sh
cd agent-backend
uv sync
uv pip install --python .venv/bin/python "langgraph-cli[inmem]==0.5.2" "langgraph-api==0.20.7"
uv sync --inexact      # 必须：上一步会把 mcp 升到 2.x，这里换回锁定版本
cp .env.example .env   # 填 LLM_*、DATABASE_URL、EDGE_URL、
                       # MAIN_AGENT_TOKEN、HOME_API_* 等
bash cluster/run-cluster.sh start        # 先跑迁移，再起 4 副本 + Caddy LB(:2024)
```

- 副本必须逐个间隔启动（脚本已内置）；同时启动会静默死。
- MCP 服务器配置在 `agent-backend/mcp.local.json`（不入库，照 `mcp.json`
  写；可用环境变量 `MCP_CONFIG` 另指文件），见 [mcp-support.md](mcp-support.md)。
- Custom Agent 种子在 `seeds/agents/`，按其中 README 装进
  家目录后，主 agent 的 list_custom_agents 才看得到它们。
- LangGraph 线程库按 UID 过滤（`src/agent/api/thread_owner.py`）。从没有归属的旧版本升级时，
  先停集群，给 `.langgraph_api/core.sqlite` 里 `thread.metadata` 补上 `owner_uid`（= `AUTH_OWNER_UID`），
  否则旧对话会打不开。
- 沙箱技能在仓库根 `skills-examples/`，经 edge 的
  POST /sandbox/skills 装进沙箱卷（文件名带 .py）。

## 3. 前端（agent-chat-ui）

```sh
cd agent-chat-ui
pnpm install
cp .env.example .env.local  # NEXT_PUBLIC_API_URL=/api，HUB_API_URL 指向 LB(:2024)，
                            # 登录要填 Supabase 与 AUTH_* 几项（两边 .env 一致），
                            # 另填 VOICE_API_TOKEN、VAULT_ADMIN_TOKEN（主 agent 口令不在前端）
pnpm dev -H 127.0.0.1 -p 3080   # 只听本机；不写 -H 会对整个局域网开放
```

## 4. 语音（可选，agent-backend/voice）

```sh
cd agent-backend/voice
cp .env.example .env   # 填 VOICE_API_TOKEN；打电话另填 Twilio 三件
python -m piper_tts.download_voices zh_CN-huayan-medium
nohup .venv/bin/python callserver.py &   # :8091
nohup .venv/bin/python bot.py &          # :7860（WebRTC 测试页 /client/）
```

（voice 的 venv 按 voice/README.md 的方式单独建。）

## 5. 验收清单

- `curl localhost:2024/ok` 与 `curl localhost:18088/health` 均 200；
- 前端发一条消息，主 agent 能答（状态来自托管 PG 的 checkpoint）；
- 聊一句「派一个 researcher 子对话查汇率」，check_subconversations
  能看到 done 与回报，家目录 `agents/researcher/threads/` 下
  多出一个 summary.md；
- 杀掉一个副本进程，同一 thread 继续对话不丢上下文。
