# 架构状态面板：VM 和文件（FS）的 info 浮层（2026-12-28 晚，太平洋时间）

**结论，待派单方定论：** 两行各有一个 info 图标，在 replica.896324.xyz 上点验通过。平板真机没有试。

## 做法
- 后端新增 `GET /hub/arch/info`（`archinfo.py`），现查容器；查不到就显示「暂时查不到容器信息」，没有写死的备用值。
- 浮层打开时才查，开着时每 5 秒查一次，不进面板的每秒刷新。
- 鼠标悬停显示；手指点一下开，再点图标或别处关；Esc 只关浮层，不关抽屉。
- 容器环境变量里有口令，只取 `DEV`、`VOL`、`HTTP_PROXY` 三项。

## 浮层与直接查容器对照（原始输出见 docker-direct.txt）
| 浮层显示 | 直接查到 |
|---|---|
| hatch-sandbox · hatchos/sandbox:1.0 | 一致 |
| hatch-edge · hatchos/edge:1.0 | 一致 |
| hatch-sentinel · hatchos/sentinel:1.0 | 一致 |
| hatch-egress · hatchos/egressgate:1.0 | 一致 |
| hatch-fileserver · hatchos/fileserver-livedisk-r2:1.0 | 一致 |
| hatch-runtime · hatchos/runtime-cell:1.0 | 一致 |
| 命令入口 0.0.0.0:18088 → 8006 | `docker port`：8006/tcp -> 0.0.0.0:18088（另有同端口的 IPv6） |
| VM 服务 8009 | 醒着时容器内监听 8009 |
| VM 没有映射宿主机端口 | PortBindings 为空 |
| 上网出口 3128 | egress 监听 3128 |
| 读写接口 127.0.0.1:18083 → 8499 | `docker port`：8499/tcp -> 127.0.0.1:18083 |
| NFS 2049 | fileserver 监听 2049，没有映射 |
| 家目录 /export/home（ext4，/dev/nbd0） | 挂载表一致 |
| hatch-runtime 的 /home ← hatch-fileserver:/home | 挂载表一致 |
| /run/livedisk.sock | 存在 |

跟着变：叫醒 VM 后，浮层从「停着 / 没在监听」变成「开着 / 正在监听」（图 4）；按「休眠」后变回「停着」。

## 与派单说法不同的两处，按真实实现写
- **写文件不是直接写**：先进暂存队列，再由文件服务落盘，并且要 runtime-cell 的心跳在。
- **「VM」是一个 Docker 容器**，没有挂家目录。

## 要知道的
- VM 睡着时没有进程可查，8009 取自 sentinel 容器里转发命令的地址；醒着时再核对是否真在监听。
- 「怎么提供服务」是固定文案（只有闲置分钟数是实时的），实现变了要手动改 `archinfo.py`。
- 图 3 是实际窗口 1504×630，内容比窗口高，浮层内可滚动；800×1280 一屏放得下。
- 800 宽用内嵌框模拟，触摸事件由脚本发出，不是真手指。测试页临时设为可见，产品代码没有为此改动。
- cells 离线测试与类型检查通过；lint 工具与当前 TypeScript 版本不兼容，没跑成。
- 测试时叫醒过一次 VM，已睡回。homelab、kuma.db、`livedisk/`、公司电脑没有碰；docker 显式指定 `~/.colima-hatch`。
