# 生产容器重建：报告（2026-12-27）

**结论：12 个 hatch 容器已按 `557ebea` 重建并上线，两处修复都在运行的容器里，数据未变。**
容器重建约 26 秒（17:08:43–17:09:09）；后端集群随后重启。

## 做了什么
1. `git pull --ff-only`，本地从 `176f908` 到 `557ebea`（4 个提交）。
2. 确认没有正在跑的对话，停后端集群。
3. 先停 runtime，优雅卸载活盘并释放租约，再 `up -d --no-build --force-recreate`（含 offline-seed 的 postgres）。没有用 `-v`。
4. 启动后端集群：4 副本 + Caddy。

11 个容器换了新构建的镜像；**fileserver 只换容器，沿用原镜像**，原因见「需要知道的」。

## 验收
| 项 | 结果 | 证据 |
|---|---|---|
| 18088 / 18083 / 18082 / 18081 | 200 / 200（带口令）/ 200 / 403（无口令，与重建前相同；没有带口令测） | `before-health.txt`、`after-health.txt` |
| :2024、四个副本、:3080 | 全部 200 | 同上 |
| B1 | 网页上真实 `sandbox_exec`，得 1048576 | `B1-pass.png` |
| 出口门新代码 | 容器内 `app.py` 的 sha256 与仓库一致（`1766379752d6…`），第 46 行是优先 IPv4 | `code-evidence.txt` |
| 出口门实测 | huggingface.co、pypi.org 各 5 次全部 200；非白名单的 example.com 5 次全部 403 | 执行时输出，无单独日志 |
| 初始化脚本新代码 | 容器内 `10-init.sql` 的 sha256 与仓库一致（`9b6e2da412a9…`） | `code-evidence.txt` |
| 其余容器的代码 | `/app` 与 HEAD 逐文件一致 | `code-evidence.txt` |

顺带更新：旧 sandbox 容器里的 `checkpoints.py` 也落后于仓库，这次一并换新。

## 数据
重建前后对各卷和家目录做了内容哈希，**全部相同**（`before-data.txt` / `after-data.txt`）：
- 家目录 66 个文件（不计心跳文件 `.vm-alive`）、家目录检查点、写暂存记录、沙箱工作区与技能、沙箱检查点、密钥卷。
- 两个 fork（`605a47dd`、`27e62296`）的容器和卷没动，仍是重建前的停机状态。
- 跑完 B1 后只有 `state_data` 变了（`after-b1-data.txt`），这个卷存 sentinel 的审批登记和审计日志。
- `pg_data` 没有做哈希（数据库在跑），卷保留，重建后能正常查询。
- Supabase：没有手工改动；B1 的临时侧聊经网页正常写入，测完已删。

## 需要知道的
1. **初始化脚本不会改已有的库。** 它只在空库首次启动时执行。本地 postgres 沿用旧卷，里面 main-agent 仍是 8 条权限。它只作离线播种，生产读的是 Supabase；VPS 那单核对过 Supabase 权限齐全，本次没有重查。
2. **fileserver 的底座镜像 `hatchos/fileserver-livedisk:1.0` 在这台 VM 上不存在**，直接 `docker compose build` 会在这一步失败。它的应用文件、启动脚本和 `ganesha.conf` 与仓库一致，所以没有重建，避免给存着家目录的活盘换工具链。活盘插件是编译产物，没有与源码比对。
3. 后端集群上次启动（16:39:48）与 `hub.py` 的修改时间是同一秒，判断不了跑的是不是旧代码，所以直接重启。

## 回滚
旧镜像都打了 `:pre-rebuild-20261227` 标签。把对应镜像 `docker tag` 回原标签，再 `docker compose --profile offline-seed up -d --no-build --force-recreate <服务>`。
换 fileserver 前先停 runtime，并执行 `docker exec hatch-fileserver /app/prod-inside.sh detach`。

没有碰 homelab、kuma.db、`livedisk/`、公司电脑，也没有动用户的主对话和侧聊 4、5、6。
