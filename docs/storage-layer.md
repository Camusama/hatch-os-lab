# 存储层：你的文件直接读写 R2，机器的 ~ 是 R2 上的一块盘

> 2026-12-31 起的样子。自己写的活盘（livedisk）、rclone 挂载、每天打包备份都去掉了，代码和文档在 `d3c6386` 里。

## 一、两种文件，两种办法

| | 你的文件 | 机器的家目录 `~` |
|---|---|---|
| 是什么 | 人设、记忆、备忘、说明书型技能 | 工作文件、脚本技能、装的工具、命令行的登录 |
| 怎么存 | 一个文件一个对象，文件服务直接用 S3 接口读写 | JuiceFS：切成小块存，挂出来是真磁盘 |
| 要不要开机器 | 不要，也不会叫醒谁 | 要，看一眼也会叫醒 |
| 怎么退回 | 每一轮动手前自动记一版 | 留底（`~` 整个另存一份） |
| 谁能碰 | 助手和设置页。机器里的命令看不到 | 那台机器，和经它看文件的页面 |

为什么 `~` 用 JuiceFS：登录文件要 600 权限，装工具要软硬链接，git 要文件锁。直接把桶挂出来的做法（rclone、s3fs）都没有。代价是去 R2 里看不到一个个文件，不开机器就读不了。主人 2027-01-01 定：接受这一点，换完整的家目录。

三端各是各的：

| 端 | `~` 在哪 | 换一台机器之后 |
|---|---|---|
| E2B | R2 `hatch-e2b-home/` | 在，约 10 秒接上 |
| HatchOS VM | R2 `hatch-vm-home/` | 在 |
| Sprites | 它自己的盘，睡了醒了都在 | 盘拔不下来，机器被删就没了 |

## 二、各部分

| 部分 | 在哪 | 说明 |
|---|---|---|
| 文件服务 | `services/fileserver/r2api.py` | Mac 上的一个小进程，平台层拉起来。18083 是你的文件；18085、18086 登记那两块盘归哪台机器用、发临时凭证 |
| 挂盘 | `services/homedisk/home_disk.py` | 在机器里用 root 跑：挂上、换凭证、发布、留底、退回。E2B 和 HatchOS VM 同一份 |
| 什么时候挂 | `integrations/home_disk.py` | 在后端。认领、换凭证、等传完，都从这里叫上面那个 |
| HatchOS VM 特有的 | `services/homedisk/keeper.sh`、`integrations/hatchos/vm_disk.py` | 单独一个容器 `hatch-home` 挂好，沙箱接过去当 `/root` |

## 三、规矩

- **主密钥不进机器。** 机器只拿 24 小时到期、只能碰自己那个目录的临时凭证，快到期就地换，不用重挂。HatchOS VM 的凭证只在 `hatch-home` 里，沙箱也拿不到。
- **一块盘同一时刻只归一台机器写。** 换机器时登记号加一，旧的那台先停掉或确认已经没了；它就算还活着，写的也进不了新的这一代。
- **命令跑完，等改动都进了 R2 才算完**，没传完会在结果里说。JuiceFS 的目录信息存在机器本地的 SQLite，每次发布把它压缩传上去；换机器时取最新的一份接着写。
- **没挂上就不跑。** HatchOS VM 的沙箱没有挂好的 `~` 起不来，不会拿一个空文件夹冒充。
- 你的文件：改的时候带上读到的那一版，中间被改过就报冲突，不覆盖。

## 四、装和更新

```bash
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock
docker compose build home sandbox
docker compose up -d home            # 沙箱由后台挂好盘之后再起
launchctl kickstart -k gui/$(id -u)/com.marcus.hatch-platform   # 改了文件服务之后
```

日志：`~/.hatch-platform/files.log`，`docker logs hatch-home`。

## 五、验过的（2026-12-31，真机，`tools/machine_check.py`）

- E2B、HatchOS VM：在 `~` 里装一个工具、放一个 600 的登录文件、建一个硬链接；**把机器和本地缓存全删掉重建**，都还在。HatchOS VM 整组 39 秒跑完，其中换一台 7 秒。
- HatchOS VM 整台睡下 14 秒，醒来 16 秒，文件还在。
- 留底、改坏、退回，三端都对。

**没有验过**：Mac 真断网、断电；VPS 上的这一套。

## 六、老地方留着的东西

都只抄没删，等主人再确认：

- 存储 VM（`COLIMA_HOME=~/.colima-hatch`，profile `fs`，已停）。
- R2：`hatchos-vm/`、`sandbox-users/`（搬家前 HatchOS VM 和 E2B 的文件）、`vol/home-prod/`（旧活盘）、`snapshots/`（旧 tar）。
- Docker 卷：`cell_home`、`r2mount_cache`、`sandbox_ws`、`sandbox_skills`、`home_data` 等。
- Cloudflare 上的 Worker `hatch-fs`（早先的文件服务试验）还开着，仓库里已经没有它的代码。
