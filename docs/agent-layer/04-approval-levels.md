# 04 · 审批分级：等级属于 agent，被对话覆盖，被子对话继承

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
