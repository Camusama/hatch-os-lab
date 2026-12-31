# 租来的机器：E2B 和 Sprites 对齐同一套接口（2026-12-31）

抽象停在公共服务的接口上：沙箱用 E2B、Sprites，存储用 R2。我们不模拟文件系统，只把几家的接口对齐。

## 一、先说清楚一件事：两家都不能「传个参数就把桶挂上」

| 服务 | 挂对象存储 | 出处 |
|---|---|---|
| E2B | 没有挂载接口。官方文档教的是在沙箱里自己跑 FUSE（s3fs），专门有一节写 R2 | docs.e2b.dev/storage/cloud-buckets |
| Sprites | 官方文档里没有提到挂桶 | docs.fly.io/sprites |
| Cloudflare Sandbox | 有，`mountBucket()` | developers.cloudflare.com/sandbox |

所以「挂 R2」落在机器里的一条挂载命令上。两家用的是同一条，`tanstack-sandbox-lab` 也是这么做的。

## 二、接口

`integrations/rented.py` 写一遍共用的，每家只接上几个动作：

| 每家自己写的 | E2B（`integrations/e2b/vm.py`） | Sprites（`integrations/sprites/vm.py`） |
|---|---|---|
| 连上主机器，没有就建 | SDK `connect` / `create` | HTTP `GET/POST /sprites` |
| 用 root 跑一句、放一个小文件 | `commands.run`、`files.write` | `/exec`、`/fs/write` |
| 跑用户的命令 | `commands.run` | `/exec` |
| 机器是不是没了 | `is_running` | `GET /sprites/{name}` |
| 挂之前的准备 | 名字写进 hosts | 第一次装 rclone 和 fuse3，装完收回临时放行的下载源 |

共用的：换临时凭证和重新挂、命令前看到外面的改动、跑完等改动传到 R2、没挂上就不跑、机器断了怎么说、脚本型技能、留底和恢复。
页面和助手看、改文件走文件服务直接调 S3 接口，不经过机器。

R2 里：`sandbox-users/main/` 是 E2B 的，`sprites/main/` 是 Sprites 的，各是各的。

## 三、Sprites 多出来的

- **留底是两份**：文件在 R2 留一版；软件用平台的检查点，备注里写上文件那一版的编号。恢复时一起退回，再清掉检查点里带着的旧凭证和没传完的缓存。
- **复制出来的机器不挂 R2**：文件抄一份在它自己盘上，免得和主机器抢着写。
- 命令的账号能用 sudo（装系统软件要它），所以读得到那份临时凭证。凭证只能碰 `sprites/main/files/`、12 小时作废，历史版本在旁边它够不着；主密钥不进机器。E2B 的账号没有 sudo，读不到。

## 四、实测（2026-12-30 深夜，真机，同一份用例）

| 事情 | E2B | Sprites |
|---|---|---|
| 第一条命令，连挂目录 | 2.8 秒（机器已在） | 8.2 秒（机器已在，工具已装） |
| 睡着时页面写的文件，醒来第一条命令读到 | 1.7 秒 | 4.9 秒 |
| 写 100 个小文件并等全部传完 | 4.9 秒 | 5.0 秒 |
| 退回留底 | 3.2 秒 | 6.2 秒（连软件一起） |
| 杀掉挂载程序后，下一条命令 | 没单独测 | 4.6 秒，自动挂回，文件还在 |
| 整机冷启动后，下一条命令 | 换一台新的，见 microvm-sandbox.md | 6.7 秒 |
| 复制一台 | 做不到 | 6.5 秒 |

## 五、剩下哪些是自己写的

| 代码 | 做什么 | 说明 |
|---|---|---|
| `services/r2mount/hatch_fs.py`（约 170 行） | 在机器里跑 rclone 挂载，等它传完 | 两家和 HatchOS VM 共用；挂载本身是 rclone |
| `services/fileserver/r2api.py` 等 | 页面用的增删改查、历史版本、签临时凭证 | 薄薄一层，底下全是 S3 接口 |
| `services/fileserver/` 里的 NFS、NBD 和 `livedisk/`、`storage/up.sh` | 以前自己模拟的那套 | 本机已不用，只有 VPS 部署还引用 |
