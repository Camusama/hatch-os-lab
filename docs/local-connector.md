# 本机连接器

让「本地电脑」端成为一个独立进程：跑在用户的 Mac 上，主动连后端，收命令、回结果。依据是 [muse-community-findings.md](muse-community-findings.md) 6.1，消息形状照官方 `meta/muse-gadget-sdk` 的 `link.*`。

## 组成

| 在哪 | 是什么 |
|---|---|
| `connector/hatch_connector.py` | 连接器。用主人的账号跑，拿着配对口令，自己不执行命令 |
| `connector/root/` | 执行器和安装脚本。装到 `/usr/local/libexec/hatch-connector`，归 root 所有，以 `_hatchrun` 账号执行命令 |
| `agent-backend/src/agent/links.py` 等 | 后端：配对、撤销、审计、命令编号与状态 |
| 迁移 `0010_connector.sql` | 四张表：配对码、已配对的电脑、命令、审计 |

后端有几个副本，连接器连到哪个都行，交接全在库里。

## 消息

连接器只发请求、不监听端口。官方用一条长连接双向传，这里用 HTTP 长轮询，消息内容相同：

| 接口 | 内容 |
|---|---|
| `POST /link/pair` | `{code, node_id, display_name}` → `{token}` |
| `POST /link/register` | `link.register {node_id, platform, version, device_family, commands_v2}`，另带还在跑的编号 |
| `POST /link/poll` | `{free}` → 若干条 `link.invoke {id, command, params, timeout_ms}`，或 `link.unpaired` |
| `POST /link/start` | 动手前核对 `{id, sha256}` |
| `POST /link/result` | `link.result {id, ok, payload 或 error}` |

命令四个：`system.run`、`file.read`、`file.write`、`device.health`。助手目前只用 `system.run`；`device.health` 在设置页用；两个文件命令已实现并测过，还没有给助手的工具。

上限照官方：同时 4 条，单条消息 256 KB，默认 120 秒、最长 600 秒。`system.run` 另有更紧的一档，和审批卡上写的是同一个数：默认 15 秒、最长 120 秒。连接器只看批过的参数，不看信封上的 `timeout_ms`。

## 安全

1. **配对**：主人登录后在设置页生成配对码，5 分钟有效、只能用一次、库里只存哈希。换到的口令只在 Mac 的 `~/.hatch-connector/pairing.json`（0600），库里同样只有哈希。口令只进得了 `/link/*`。做法对应 authd 的票据：短时、一次性、先核销再判断。
2. **撤销**：马上生效。没开始的命令取消；在跑的叫停并记成结果不明；连接器删掉口令退出。
3. **审批仍在后端**。连接器动手前，自己按命令内容重算哈希，和批准的比；再请后端确认配对有效、批文有效并核销。后端在同一个事务里锁住配对那一行，不会一边撤销一边开始。
4. **低权限账号**：`_hatchrun` 不能登录，不在 admin 和 staff 组。外面再套一层 `sandbox-exec` 规则，挡住主人的家目录、`/Volumes` 和后端写在 `/tmp` 的日志；需要这层是因为有的磁盘挂载时不认文件归属。sudo 规则只放行执行器这一个文件，不许带参数。
5. **没装好就不跑**：连接器上线时会真跑一次 `device.health`，发现执行器用的是主人自己的账号就拒绝。

## 命令的状态

`sent 已发出 → started 已开始 → done 已结束 / unknown 结果不明`，只往前走。

- 还没开始就断线，或 60 秒没开始：取消，确定没有执行。
- 已经开始又断线超过 30 秒，或过了时限没有结果：结果不明。连接器突然没了时，它最后那次长轮询要先走完，所以最多约 50 秒才判断线。命令本身可能还在跑，不去动它，也不重跑。
- 判成不明之后结果才到：状态不改，审计里补一笔。
- 同一次工具调用从头重跑（后端重启、流程恢复）：认出是同一次，取回原来那条。

## 停进程的规矩

只许停自己起的那一个：执行器每条命令单开一个进程组，结束、超时、撤销时停的是这个组。**不许按账号、按名字或用 `kill(-1)` 一把停掉**，收拾残留也不行。2026-12-29 16:28 有一版执行器带了 `kill(-1)`，测试时以主人的账号跑到，停掉了主人的全部程序（`tools/evidence/local-connector-20261229/REPORT.md`）。`tests/connector_tests.py` 在动任何进程之前先扫一遍代码，出现这类写法就拒绝往下跑。

## 跨网络还差什么

**只在后端和连接器同一台 Mac 上跑通过，跨网络没有试过。** 要做还差：

- 公网入口：现在 `/link/*` 只在本机的 :2024 上，网页入口不转发它。要单独开一条 https 路由，只放行 `/link/*`，并加请求频率限制。
- 连接器只接受 https 或本机地址，这一点已经做了；但没有官方那层端到端的 Noise 加密，中间的代理看得到命令内容。
- 长轮询在代理和隧道后面的空闲超时没有测过。
- 口令没有到期和自动轮换，只能撤销后重新配对。

## 已知的边界

- 命令能上网，能访问本机端口，能读系统里人人可读的文件。
- 命令如果故意脱离自己的进程组（`setsid`），结束或撤销时停不掉它，要手动处理：`ps -U _hatchrun` 找到那个编号，只停那一个。
- 工作文件夹 `/Users/Shared/hatch-workspace` 里的文件，这台 Mac 上别的账号也能看。
