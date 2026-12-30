# Dockge 假状态 + VM 弹窗讲不清（2026-12-29）

**两处都修好并上线，验收①②③过，回归 B15、B11（快速版）过。** 全量电池没跑，按派单只跑这两条。动线上之前，task93 的电池已跑完并清场。

## 一、Dockge

**为什么显示「已退出」**：不是连接或刷新问题，是 Dockge 1.5.0 自己的算法（`backend/stack.ts`）：
- 整栈：`docker compose ls` 报 `exited(1), running(11)`，它只要看见 exited 就标整栈「已退出」。
- 单个服务：它不查停着的容器，所以 sandbox 只显示「N/A」。

另查到 stacks 里的 compose 副本停在 12-27，还是教学口令和对外开放的端口。它不影响状态，但**在 Dockge 点「启动」会拿这份旧配置重建线上容器**。

**怎么修**（`deploy/dockge/`，开头注释写了原因）：
- 官方镜像上打小补丁：有在跑的就算在跑，全停了才算已退出；停着的服务也列出来。官方源码对不上时构建直接失败，不会悄悄漏改。
- 日志、终端、停止、重启改为按项目名找容器；「启动」只开已有的容器，不再重建。
- compose 副本已同步。副本不带口令，所以在 Dockge 点「部署」「更新」「下线」「删除」会报缺口令并停下。分工没变：部署在仓库里做，Dockge 用来看和启停。

**以后怎么保持同步**：改了仓库的 `docker-compose.yml` 或 `docker-compose.override.yml`，部署完跑一次 `deploy/dockge/sync.sh`；只比对用 `--check`。**没有自动同步**，忘了跑的后果是服务清单旧，状态仍然是现查的。

`~/dockge-hatch/compose.yaml` 改成只引用仓库这份，旧命令照样能用。

**137**：休眠用的是正常的 `docker compose stop`，不是 kill。sandbox 的主进程是 Python，又是容器里的 1 号进程，默认不理停机信号，等满 10 秒被 Docker 强杀。现在停机改发它会响应的信号（Dockerfile 的 `STOPSIGNAL SIGINT`），退出码 0，点「休眠」到睡下约 2 秒（原来 10 秒以上）。没有改成响应默认信号：那样在沙箱里跑一句 `pkill python3` 就会把它一起带走。

**vigorous_carver**：17:07 重建 sentinel 镜像时，构建最后一步留下的临时容器。从没启动过，没有挂卷，不属于任何项目。已删。

## 二、VM 弹窗（FS 弹窗一并改齐）

顺序：一条命令的路（8 步）→ 另一条路：读写文件 →「休眠」停的是什么 → 会休眠的 / 一直开着的（实时状态）→ 几端、端口、路径。

和派单写法不同的两处，按代码实况写：
- **审批卡是后端弹的，在命令到 edge 之前**；sentinel 是第二道，再核对一遍。派单写的是到了 sentinel 才弹卡。
- **「会休眠的」有 3 个**：sandbox，加上同伴 alice、bob，它们闲久了也会自己停。「休眠」按钮只停 sandbox，弹窗里写明了。

唤醒时间原想写「一两秒」，日志里今晚实测 1.0 到 17.3 秒，改成「通常几秒，电脑忙的时候会久一点」。

## 三、验收（真页面 replica.896324.xyz 与 localhost:5002）

| 项 | 结果 | 证据 |
|---|---|---|
| 修之前复现 | 点休眠后整栈红色 exited，sandbox 显示 N/A | `0-before-dockge.jpg` |
| ① 点休眠 → :5002 | 过。整栈 active，sandbox exited，其余 11 个在跑 | `1-dockge-asleep.jpg` |
| ② 发话唤醒 → :5002 | 过。sandbox 回到 running | `2-dockge-awake.jpg` |
| ③ 通读 VM 弹窗 | 过。三个问题都能在里面找到答案 | `3-vm-dialog-top.jpg`、`4-vm-dialog-containers-asleep.jpg`（睡着时拍）、`5-fs-dialog.jpg` |
| B15 | 过。睡下、唤醒、3^100 正确；办事中点休眠被拒并说明原因，50 秒那件照常办完；FS 全程已连接 | `6-b15-refused.jpg` |
| B11 快速版 | 过。睡下后退出码 0，回来答 9592，自动回到运行中 | `7-b11-woken.jpg` |
| 状态算法（假栈） | 全开 = 在跑，停一个 = 在跑，全停 = 已退出 | `status-logic.txt` |

离线测试全过，类型检查过。eslint 没跑成：它还不支持仓库用的 TypeScript 7。

## 四、留意

- :5002 多出一行 **peer-carol，显示 N/A**：只在演练时才起的测试同伴，平时没有这个容器。
- alice、bob 登记的是「睡着」，容器却开着：上次重建把它们带起来了，登记没跟上。下次用到会自动对齐，这次没动。
- alice、bob 停下时应该也是 137（同样的写法），这次只改了 sandbox。

## 五、回退

没有留备份目录和 `pre-*` 镜像标签。`git revert` 对应提交后：Dockge 按 `deploy/dockge/README.md` 重新构建；sandbox 用 `docker compose up -d --build sandbox`；前后端随代码自动重载。

测试用的侧聊、沙箱里的 `count_primes.py`、临时容器和临时镜像都已清掉。
