# E2B：用完就停的微型虚拟机，文件在 R2（2026-12-30）

命令在哪跑的一个选项。和 Sprites 共用同一套接法，见 [rented-machines.md](rented-machines.md)。机器是租来的、随时可以没有；文件一直在 R2，不开机器也能增删改查。

## 一、思路从哪来

- [火山引擎：豆包工作的存算分离](https://developer.volcengine.com/articles/7717867918767177764)：微型虚拟机加一份按用户划的文件目录，既能挂进沙箱当普通文件夹用，也能不开沙箱直接用 S3 接口增删改查。
- 主人 2026-12-30 定：自己运维 Firecracker 太重，机器用外部服务（E2B），存储用 R2，挂成 POSIX 由这边做。完整 Linux 的那条路是 HatchOS VM 和 Sprites，各是各的选项。

## 二、现在的样子

```
设置页 / 助手的文件工具 ──→ 文件服务 127.0.0.1:18085 ──S3──→ R2  sandbox-users/main/files/
                                    │ 签一份临时凭证                    ↑
助手的命令 ──→ E2B 微型虚拟机 ── /workspace（rclone 挂载）──────────────┘
```

| 部分 | 在哪 |
|---|---|
| 机器的开、停、跑命令 | `agent-backend/src/agent/compute/vm_microvm.py` |
| 挂 R2、存完才算、留底（和 Sprites 共用） | `agent-backend/src/agent/compute/vm_rented.py` |
| 机器里的挂载工具 | `services/r2mount/hatch_fs.py`，和 HatchOS VM、Sprites 共用（每次准备机器时写进去） |
| 模板（装了 rclone 等工具，没有密钥） | `services/microvm/build_template.py`，改了才要重建 |
| 不开机器的增删改查、历史版本、临时凭证 | `services/fileserver/` 的 `objectfiles.py`、`objectversions.py`、`r2api.py` |

脚本型技能在用户目录的 `.hatch-skills/` 里，和文件一起走。

## 三、规矩

- **主密钥不进沙箱。** 沙箱只拿一份 12 小时到期的临时凭证，只能读写 `sandbox-users/main/files/`；历史版本在旁边的 `versions/`，它碰不到。跑命令的账号没有管理员权限，也读不到这份凭证。
- **命令跑完，等改动传到 R2 才算完。** 45 秒内没传完会在结果里说。
- **页面和助手改过文件，下一条命令开始前先让机器重新看一遍目录**，免得读到旧的。
- **写入语义**（照 [fs-as-state-guidance.md](fs-as-state-guidance.md)）：设置页和助手写文件是直写，带读到的那一版，中间被改过就报冲突；命令是直写，不带版本，后写的算数，所以每一轮动手前先记一版。退回是把整处文件换回旧版本，换之前先卸下目录，正在用文件的程序会停。
- **出网**和另外几端同一份白名单，再加 R2。不放行 DNS，名字写在 hosts 里，由平台在机器外面执行。
- 各端的文件互相看不见；备忘和记忆不给命令看。
- 闲 2 分钟停机，下一条命令自动叫醒。机器被删了会重建，装过的软件包跟着没，文件还在；命令跑到一半断的，见 [interrupted-tasks.md](interrupted-tasks.md)。

## 四、实测（2026-12-30，真的 E2B 和 R2）

| 事情 | 结果 |
|---|---|
| 第一条命令，连建机器带挂目录 | 5–6 秒 |
| 醒着时，一条命令比它本身多花 | 约 0.35 秒 |
| 停机 | 0.7 秒 |
| 停着时跑一条命令（叫醒 + 挂载可用 + 跑完） | 1.4–1.7 秒 |
| 页面和命令轮流改同一个文件 12 次 | 没有一次读到旧的、丢改动 |
| 删掉机器再跑命令 | 新机器，文件都在 |
| `git init` 加一次空提交 | 12–13 秒 |

「叫醒」和「挂载可用」没有分开计时，只有上面的合计。

## 五、做不到的

- 目录不是完整的本地盘：没有硬链接，文件权限位不保留，大量小文件慢（看上面 git 那行）。虚拟环境没测过。要编译、装依赖，先放在机器自己的 `/tmp`，或者换 HatchOS VM、Sprites。
- 不能复制出另一台 E2B。
- 旧版本最多留多少见 `objectversions.py`；没有冷热分层。

## 六、装和换

1. `agent-backend/.env` 填 `E2B_API_KEY`（没填就标「未配置」，不能选），重启副本。
2. 文件服务：平台层会拉起来，见 [storage-layer.md](storage-layer.md)。
3. 换 E2B 账号，或改了模板：`cd agent-backend && .venv/bin/python ../services/microvm/build_template.py`，约半分钟。

`e2b` 这个包会把 `opentelemetry-api` 带到和 LangGraph 不合的版本，后端起不来，所以 `pyproject.toml` 里钉在 1.46 以下。

## 七、测试

离线：`agent-backend/tests/microvm_tests.py`、`objectfiles_tests.py`。改了挂载或 provider，还要在 :3080 用临时侧聊走一遍（电池 B28）：替身测不出挂载的缓存问题。
