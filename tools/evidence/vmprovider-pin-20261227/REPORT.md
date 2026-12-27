# vmprovider 落点钉死（2026-12-27）

## 1. grep 清单（docker 子进程）
agent-backend 内（`grep subprocess|docker`）：
| 位置 | 调用 | 归属 | 处理 |
|---|---|---|---|
| vmprovider.py `_compose`（start/stop；fork 用 `docker start/stop hatch-sandbox-<id>`） | docker / docker compose | hatch | 已修 |
| vmprovider.py `create`（compose up -d） | docker compose | hatch | 已修 |
| vmprovider.py `list_cells`（docker ps） | docker | hatch | 已修 |
| vmprovider.py `_docker`（fork：run/volume/rm/compose config 等的统一入口） | docker | hatch | 已修 |
| vmprovider.py 两处 `fly sprites`（SpritesProvider） | fly CLI | 非 docker | 不涉及 |
| graph.py | 仅 `import subprocess`，无调用；docker 细节全在 provider 层 | — | 无需改 |
仓库其他位置（**只记录未改**，均为人工运行的演练/工具，不属于后端进程）：`tools/m7-watcher.py`（docker compose pause）、`tools/fork_cap_drill.py`、`demo*.sh`、`m2-drill*.sh`、`demo-vault.sh` 里的裸 docker。运行前须按 docs/vm-topology.md 先 export DOCKER_HOST。`services/*` 的 subprocess 是容器内 /bin/sh，非 docker。

## 2. 改法
- `vmprovider.py`：新增 `_DEFAULT_DOCKER_HOST` 与 `_docker_env()`（取 os.environ 的 DOCKER_HOST，无则默认新 VM socket），上述 4 处 `subprocess.run` 全部 `env=_docker_env()`。
- 启动路径：后端 4 副本由 `agent-backend/cluster/run-cluster.sh` 拉起（4× `langgraph dev` :2124-2127 + caddy :2024，nohup，无 launchd）。该脚本加 `export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"`；`agent-backend/.env`（gitignored，langgraph.json 的 env 文件）追加同值一行。
- 未动系统默认 docker context（仍为 colima / VM-B 的 homelab 指向）。
- 重启：`run-cluster.sh stop` 后重启，4 副本 + LB 的 /ok 均 healthy，:3080 返回 200；`ps eww` 确认副本与 caddy 进程环境含 DOCKER_HOST=新 VM socket。会话状态在 PG，未动。

## 3. 验收证据
(a) B1：:3080 新建临时侧聊（侧聊 5），prompt 同 B1，sandbox_exec 工具行真实输出 `1048576`，`[exit=0 · 22ms · env=main]`。截图 `a-B1-1048576.png`。
(b) 走 vmprovider 的路径：同一临时侧聊里 `fork_sandbox`→`sandbox_exec echo forked`→`drop_fork`，截图 `b-fork-ui.png`。新 VM docker events（`b-events.txt`）：21:48:41 create / 21:48:42 start / 21:48:47 kill+die+destroy `hatch-sandbox-acaebd89`。VM-B（默认 context）：测试前 `hatch-sandbox` Exited(137)，StartedAt=21:41:25Z（即验收期间那次误启）、FinishedAt=21:45:45Z；重启后端与测试期间（21:48–21:49）VM-B 的 hatch 事件为零，测后仍 Exited、FinishedAt 不变，VM-B 无 hatch 容器在跑。
   诚实说明：VM-B 的「前后对照」基线是重启时 21:48:37Z 的状态；基线前那次误启是旧进程所为，非本次。
(c) 临时侧聊 5 已删除（刷新后侧栏只剩原有侧聊 1–4，`c-temp-chat-deleted.png`）；主对话未发任何消息；fork 已 drop，新 VM 无 hatch.fork 卷残留。

## 4. 未覆盖
- vmprovider 的 start/stop/create 路径（休眠/唤醒）本次未单独触发，只有 `_docker`（fork）与启动后 env 验证；它们用同一 `_docker_env()`。
- 若后端以别的方式拉起（非 run-cluster.sh），仍有代码内默认值兜底。
