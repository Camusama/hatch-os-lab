# 04 · 审批分级：等级属于 agent，被对话覆盖，被子对话继承

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## OpenMausBot 是怎么做的

`docs/approval-levels.md` 是它最细的一篇产品文档之一。要点：

- **等级是刻度，不是开关**：每个等级对应引擎原生的一种权限
  模式（如 Full access / Approve for me / Ask）。默认新 bot、
  新对话都是 Full access；公司托管工作区默认 Ask。
- **归属与覆盖**：等级属于 bot，但**对话可以有自己的等级**；
  一个 bot 从某对话里开出的 thread，取**那个对话的等级**
  （解析器在 `server/host/spawn-level.ts`）：对话设了 Full，
  它在 Ask 的 bot 上开的 thread 也是 Full，反之亦然——人当场
  在哪个对话里选的，就按哪个算。等级存在 thread 上，之后
  不随 bot 默认值的修改而变。
- **永不问的自留地**：bot 读**自己的文件**在任何等级下都不
  问——它的常驻指令（SOUL.md）、带全部修订的 skills、记忆、
  对话文件夹；且只限纯读命令（cat/grep/ls 这类、路径在跟随
  链接后仍在自有目录内、命令里不带管道/重定向/变量）。客人
  的 turn 里读则照样要问（那是主人的记忆）。
- **存量豁免**：人批过的**精确命令**或不外发的 MCP 工具调用
  会被存下来，下次同命令免问；Approve for me 等级下还有一个
  内置的联网搜索窄豁免。
- **执行点**：等级作用于 bot 的**下一次 provider turn**，
  干活中途改等级也生效；只有人的显式批准能让它放行，它自己
  从不从「大概可以」里推断批准。

## 我们的现状

二元制：只有 message_peer 的敏感内容走审批卡，其余全放行；
sandbox 更是调用方级别一刀切。**我们有一处比它强**：审批卡
与内容 SHA-256 哈希绑定、批文一次性——它的卡不绑内容哈希。
缺的是刻度、归属、继承、豁免这四套产品逻辑。好在执法点
现成：sentinel 每次决策都查 PG grants，分级就是给这套执法
加一个 level 维度。

## 按层映射到我们这里

| 层 | 做什么 |
|---|---|
| 状态层（PG） | `rules` 表加 level 定义；`grants` 扩到 (caller, level)；新表 `approved_commands`（命令哈希 + 作用域 + 批准人 + 时间）存精确豁免 |
| 定义 | 四档：`full`（全放行，但审计照记）/ `approve-for-me`（只读与已知安全模式自动过、其余扣卡）/ `ask`（一切对外动作扣卡）/ `sealed`（对外动作一律拒） |
| 归属与继承 | 主 agent 与每个 custom agent 在家目录定义里有默认 level；thread 可被用户在对话里改档（存 thread 元数据）；子对话的 level = **派出时父 thread 的 level**，由 spawn 工具在登记行里写死，执行时 sentinel 按登记行执法——照抄它的 spawn-level 解析规则 |
| 自留地 | agent 读自己家目录子树（agents/<自己>/ 与 memory/、skills/ 的读）任何档位免审；写仍按档位走（我们的 staged write 本来就异步，正好对齐） |
| 执法点 | sentinel /call 与 /propose 的决策输入加 level：先查 caller 的生效 level，再查 approved_commands 精确豁免（哈希比对——比它的原文比对多一层内容绑定），最后才决定 ALLOW / held / DENY |

## 实现步骤

1. PG：level 枚举 + approved_commands 表；sentinel 的
   PolicyProvider 快照里带上 level 与豁免表。
2. graph.py：spawn 时把父 thread 当前 level 写入登记行；
   thread level 的读写工具各一（get/set_thread_level，用户
   改档走聊天里一句话即可）。
3. sentinel：决策链改成 level → 豁免 → 规则 三段；审计行
   加 level 字段。
4. 设置页：权限分类里展示各 agent 的默认档与当前 thread
   的档位（读 PG，真实数据）。

## 验收

- 把某 thread 设为 ask 后派子对话，子对话的 sandbox 写操作
  被扣卡；父 thread 改回 approve-for-me 再派，同一动作自动
  过——继承实测；
- 一条命令被批过一次后，approved_commands 里有它的哈希，
  第二次同命令免卡；改一个字符则重新扣卡（哈希绑定）；
- researcher 在任何档位读自己的 memory 文件不触发任何审批
  审计行；读别人（alice 的 share）则按档处理。

## 实现状态（2026-12-25 夜，已落地并实测）

- 四档已实现，执法点在编排层 graph 的工具闸门 `exec_gate`：
  sandbox_exec / run_skill / message_peer 三个动作类工具进门
  先过闸。等级解析顺序：thread 覆盖（approval_levels 表）→
  子对话继承派出时的等级（登记行 level 列）→ 全局默认
  approve-for-me；`set_thread_level` / `get_thread_level`
  两个工具可查可改。
- 实测全链：thread 设 ask 后执行 `echo hello-level` 被
  interrupt 扣下，审批负载带内容 SHA-256
  （183dc76f…）；批准后命令执行（exit 0）；批准同时把哈希
  写进 approved_commands，同一命令第二次直接放行——本轮
  测试里它甚至跨 thread 生效（豁免表是全局的，这点比设计
  稿的「作用域」更宽，记在这里）。sealed 档下同一工具被
  直接拒绝、命令未执行。spawn 的回执会写明子对话继承的
  等级，实测可见。
- **执法点已下沉 sentinel（2026-12-26）**：/propose 与 /call
  按 `caller:<name>` → `default` 查等级执法，peer 侧的动作也
  受管。编排层的 `exec_gate` 原样保留：它是 thread 维度的
  第一道闸（负责弹卡），sentinel 是 caller 维度的第二道闸
  （只核对哈希，不弹卡），两层并存。规则、真实输出与已知
  限制见 [human-loop-and-recovery.md](../human-loop-and-recovery.md)
  第四、五节。
- 与设计稿的出入（如实记）：等级的「自留地」条款
  在我们这里天然成立（读家目录的工具在任何档位都不设闸，
  因为它们本来就不经过 exec_gate），但没有单独的审计行
  标记这一点。

## 批准的范围（2026-12-29）

原先批一次就对同一内容永久放行，任何对话都不再问，界面上看不出也撤不掉。现在卡上选范围，默认只这一次：

| 范围 | 管多宽 | 怎么失效 |
|---|---|---|
| 只这一次 `once` | 就是弹卡的那一次调用 | 用掉就没了；批完 10 分钟没用上也作废 |
| 本对话内 `thread` | 这条对话和它派出去的任务，同样的内容 | 删对话，或在设置页撤销 |
| 以后都允许 `always` | 所有对话，同样的内容 | 在设置页撤销 |

- 直接在用户 Mac 上跑的命令没有「以后都允许」：卡上不给，后端不收，库里也有约束。被扣下的同伴消息只有「只这一次」。
- **谁来核销**：一条命令要过闸门、执行层（`vmops.py`）、sentinel 三处。闸门放行时把批文编号交给后两处，
  它们凭编号各自核对内容、期限、是否撤销。「只这一次」在后两处**各记一次**（`approved_commands.spent`）：
  共用一次的话，执行层先用掉，sentinel 就把自己人拦了。核对与记账是同一条 UPDATE，两边用的是同一句（`policy/approval.py` 的 `SPEND_GRANT`）。
- 同一次调用从头重跑（续跑、重试）拿到的还是原来那条批文，不会多出一次。
- HatchOS（Sprites）那台有自己的库，等级和批文随动作带过去，见 [muse-in-hatchos.md](../muse-in-hatchos.md) 第六节。
- 每次都现查库，撤销马上生效。范围和决定写在 `card_decisions` 的同一行。
- **期限**：主对话、侧聊的卡 24 小时（`APPROVAL_CARD_LIFE_S`），任务的卡 3 天，和它最长等的时间一样。过期由后端在放行前判，
  过期后只能点「拒绝」。同一轮里有几张卡时，先决定的那张会让其余的重弹，它们的期限从那时重新算。
- 迁移 `0008_approval_scope.sql` 把旧的永久放行全部作废，行留着备查。
- 测试：`agent-backend/tests/approval_scope_db_tests.py`。

## 附：真实 JSON 实例

ask 档下一次真实扣卡的 interrupt 负载（2026-12-25 23:00，
`echo hello-level`，原样）：

```json
{
  "type": "approval_request",
  "action": "sandbox_exec",
  "content": "echo hello-level",
  "hash": "183dc76fc935e4dd11f2bac6f151236f89c9af843352f482c8d59ebf69b44e6e",
  "reason": "当前审批等级 ask：该动作需主人批准（批过一次后，同一内容下次免问）"
}
```

批准之后，同一个哈希落进 approved_commands（PG 原样行）——
卡上的哈希与豁免表的键是同一个值，闭环可查：

```json
{
  "cmd_sha256": "183dc76fc935e4dd11f2bac6f151236f89c9af843352f482c8d59ebf69b44e6e",
  "action": "sandbox_exec",
  "created_at": "2026-12-25T23:00:21.997059-08:00"
}
```

等级表的默认行：

```json
{ "subject": "default", "level": "approve-for-me" }
```
