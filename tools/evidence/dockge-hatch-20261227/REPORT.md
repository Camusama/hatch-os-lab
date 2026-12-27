# Dockge 分身（hatch）— 2026-12-27

## 结论
- 分身 `dockge-hatch` 已在 ~/.colima-hatch 的 VM 里 Up/healthy，http://localhost:5002 返回创建管理员页（/setup 200，管理员未代建）。
- 12 个 hatch 容器与改前逐个对照：状态未变，仅 uptime 增长。`hatch-sandbox` 在我动手前就已是 Exited (137)（约 5 分钟前退出，非本单所致），原样未动。
- 主 Dockge（VM-B 里的 dockge）能够到分身：**http://192.168.5.2:5002**（也可用 host.docker.internal:5002、host.lima.internal:5002，都解析到 192.168.5.2）。配对由用户在 UI 里点。

## 与指令的偏差（重要）
指令要求把 ~/hatch-os-lab 以别名挂进 stacks 根。实测 **hatch 这台 VM 没有挂载宿主机 home**（colima mounts: null，VM 里 /Users/marcusyang 不存在），按别名挂载 docker 只会在 VM 内建空目录，容器里看不到仓库。我已把这些误建的空目录从 VM 里清掉。
改用：VM 本地目录 /srv/dockge-hatch/{data,stacks}；stacks/hatch-os-lab/ 里放仓库 `docker-compose.yml` 与 `docker-compose.override.yml` 的**只读拷贝**（用 docker cp 从仓库读出，仓库文件未改）。**未拷 `.env`**（含密钥可能）。
后果：目录名 hatch-os-lab = 在跑的 project 名，所以 Dockge 能认出这 12 个容器；但这是静态拷贝，仓库 compose 改了需重拷；且 build 上下文不在 VM 里，所以在 Dockge 里对该栈做 up/重建/改写会失败或不一致——把它当「查看 / 日志 / 终端 / 启停」用，不要在里面编辑部署。

## compose 全文（~/dockge-hatch/compose.yaml）
```yaml
services:
  dockge:
    image: louislam/dockge:1
    container_name: dockge-hatch
    restart: unless-stopped
    ports:
      - 5002:5001
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      # VM-local dirs (this VM has no host-home mount); same path inside and outside (Dockge requirement)
      - /srv/dockge-hatch/data:/app/data
      - /srv/dockge-hatch/stacks:/srv/dockge-hatch/stacks
    environment:
      - DOCKGE_STACKS_DIR=/srv/dockge-hatch/stacks
```
所有 docker 命令均显式 `DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock`。

## 验证
| 项 | 结果 |
|---|---|
| dockge-hatch | Up, healthy |
| localhost:5002 | 200，日志 "No user, need setup" |
| 12 个 hatch 容器 | 改前改后对照一致（11 Up，postgres healthy，sandbox 原本就 Exited） |
| stacks 内可见 | hatch-os-lab/{docker-compose.yml, docker-compose.override.yml} |

## 配对可达性（只读，从 VM-B 的 dockge 容器内 curl :5002/setup）
- 192.168.5.2 → 200 ✅（推荐填这个）
- host.docker.internal → 200 ✅
- host.lima.internal → 200 ✅
- 172.17.0.1 → 不通；localhost → 不通（容器自身）
退路：两个标签页（:5001 homelab、:5002 hatch）。
配对步骤（用户做）：先在 :5002 创建管理员；再在主 Dockge Settings → Agents 填 `http://192.168.5.2:5002` + 该账号密码。
