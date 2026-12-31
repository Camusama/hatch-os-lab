# 03 · Decision model：专门的快脑做路由与抽取

## OpenMausBot 是怎么做的

它在主 agent 之外养了一个**决策模型**（`docs/decision-model.md`）：
一个快而便宜的小模型（几百毫秒、几分钱一次），**从不干活**，
只做决定。被选中的 bot 仍然用自己的引擎跑自己的 turn。

- **用途**：① 房间路由——群聊里一条消息该由哪个 bot 回答
  （room routing，可开关）；② 抽取——收件箱等场景的信息
  抽取（另一个抽取模型 Clairic 配合）；③ bot 自己的 `decide`
  调用——agent 在 turn 里遇到小选择，调它拿个决定，不烧主
  模型的上下文。
- **多供应商 + 固定兜底顺序**：Cloudflare Workers AI（Clef，
  免费档）、TypeSafe Jev（默认）、OpenRouter 任选模型、自带
  端点（System One 或 OpenAI 协议）。多个 key 并存时顺序是
  定死的：自己的 Jev → 自己的 Workers AI → Cloud 赠送的 →
  OpenRouter；选了自带端点则只有它说了算。
- **失败开放（fails open）**：决策模型挂了/超时，不阻塞主
  流程，回落到默认行为（比如默认 bot 回答）。决定层是优化，
  不是单点。

## 我们的现状

单模型包圆：主 agent 用大模型做一切判断，包括本该几分钱
解决的小决定。语音管道里的快脑是「快脑说话、慢脑干活」的
分工，与这里的「决定 vs 干活」分工不是一回事。没有路由层：
我们的场景目前是 1 对 1，spawn 时选哪个 custom agent 靠主
模型临场判断，子对话回报的轻重缓急也没人分级。

## 按层映射到我们这里

| 层 | 做什么 |
|---|---|
| 编排层 | 一个共享的 `decide()` 内部服务：输入场景名 + 候选 + 上下文片段，输出结构化决定（JSON）；模型走 magpie 的 haiku 级小模型，超时 800ms，超时即回落 |
| 调用点（agent 层） | ① spawn 前：给任务选最合适的 custom agent（候选 = 名册 + 各自 description）；② 子对话回报回来时：分级（急/缓），急的才 wake 主对话，缓的攒到下轮；③ 家目录收件类数据（inbox.log、暂存写记录）的抽取摘要，给 routines 的简报当原料 |
| 配置 | 决定模型的名字与端点放设置（env 起步），兜底顺序简化为：自选小模型 → 回落默认行为；每次 decide 的场景、输入摘要、输出、耗时记一行日志，可审计 |

## 实现步骤

1. backend 加 `src/agent/subagents/decide.py`：`decide(scene, options, context) -> dict`，
   magpie 小模型 + JSON 解析 + 超时回落（回落值由调用点给）。
2. 接调用点①：spawn_subconversation 未指定 agent 时，先
   decide 选人，选不中就用默认——选择过程记进登记表的
   provenance（谁决定的、为什么）。
3. 接调用点②：01 篇的 wake 机制改由 decide 分级驱动。
4. 接调用点③：02 篇 routines 的 mail 类检查项先经 decide
   抽取再喂 owner agent，省主模型上下文。

## 验收

- 不指定 agent 派一个明显属于查证类的任务，登记表显示
  decide 选中了 researcher 并留有理由；
- 拔掉小模型（改错模型名），spawn 与回报流程照常走完，
  只是回落到默认 agent / 全部缓报——fail-open 实测；
- decide 日志里能查到每次决定的场景、耗时与结果。

## 实现状态（2026-12-25 夜，已落地并实测）

- `src/agent/subagents/decide.py` 已建：走 magpie 的 haiku 级模型
  （DECIDE_MODEL 可改），输出只接受候选集内的值，
  异常一律回落 fallback（fail-open）；每次决定写一行
  decide_log（场景、模型、耗时、结果）。
- 已接两个调用点：① spawn 未指定 agent 时在名册里选人——
  实测把 Costco 年费查证任务判给 researcher，理由原文存进
  登记行 provenance 的 decided_by（「正好匹配 researcher 的
  查证型职责，而非摘要型」）；② 子对话完成时做 wake 分级，
  当晚 decide_log 记下 pick-agent 3 次、wake-grade 7 次。
- 未接：routines 材料的抽取过滤（02 篇的第三调用点）留待
  材料带正文时一并做。多供应商兜底已做，见下节。
- 一个实测教训：名册里曾混进 `_default`（子对话工作夹的系统
  目录）被 decide 当成候选选中，导致 spawn 找一个不存在的
  AGENT.md——名册已改为跳过下划线开头的系统目录，且 spawn
  对 agent 名做了归一化（default/_default 一律视为未指定）。

### 多供应商兜底链（2026-12-26，已落地并实测）

- **链的来源**：env `DECIDE_PROVIDERS`，JSON 数组
  `[{base_url, api_key, model}, ...]`，顺序即优先级；base_url /
  api_key 省略时用 LLM_BASE_URL / LLM_API_KEY。
- **默认链**：未配置时探活 LLM_BASE_URL 的 /models，第一家是
  DECIDE_MODEL（清单里有才用），第二家取另一家族里标价最低的
  纯文本模型，同价时优先网关的 auto/ 路由组。当天探到的结果是
  claude/claude-haiku-5-5 → auto/gemini-helium（网关里带 flash
  字样的只有一个出图模型，不能用）。结果缓存 10 分钟；探活失败
  不缓存，那一次只试 DECIDE_MODEL。
- **采纳规则**：每家 4 秒超时，第一家给出候选集内的 choice 即
  采纳；超时、报错、不是 JSON、选了候选外的值都换下一家；全部
  失败回落 fallback（仍是 fail-open）。
- **日志**：decide_log.result 里 `provider` 是链序号（0 起）、
  `model` 是答的那家，回落时两者为 null；有失败的话 `errors`
  逐家记原因。
- **局限**：默认链的两家都经同一个 magpie 网关，防的是单个模型
  或上游出问题，网关本身挂了会两家同挂、直接回落。要防网关，
  得在 DECIDE_PROVIDERS 里配一个别处的端点。

实测（独立脚本直接调 decide()，用环境变量换链）：

| 场景 | 结果 |
|---|---|
| 默认链 | provider 0，haiku，1967ms |
| 第一家 model 不存在 | provider 1，gemini-helium，2978ms，choice 合法 |
| 第一家端点拒绝连接 | provider 1，gemini-helium，1914ms，choice 合法 |
| 两家都不存在 | choice = fallback，provider null |

## 附：真实 JSON 实例

第一家失败、第二家接住的那行（decide_log id=17 的 result）：

```json
{
  "model": "auto/gemini-helium",
  "choice": "researcher",
  "errors": [{"error": "HTTP Error 404: Not Found", "model": "claude/no-such-model", "provider": 0}],
  "reason": "任务需要查证信息，与 researcher 的职责完全匹配。",
  "provider": 1
}
```

decide_log 里的一行（2026-12-25 夜，`pick-agent` 场景；
这个任务最后选了 default，理由是两个专项 agent 都不匹配——
决策模型不是只会往专项里塞）：

```json
{
  "id": 14,
  "scene": "pick-agent",
  "model": "claude/claude-haiku-5-5",
  "ms": 1992,
  "result": {
    "choice": "default",
    "reason": "任务是用沙箱执行 echo 命令并回报输出，既非查证结论也非长内容摘要，两个专项 agent 都不匹配，故选通用的 default。"
  }
}
```

选了人的那次记在登记行的 provenance 里（sub-621d3b25）：

```json
{
  "agent_name": "researcher",
  "decided_by": "decide:任务是查证 Costco Gold Star 会员年费这类需要来源并区分事实与推测的事实核查，正好匹配 researcher 的查证型职责，而非摘要型。",
  "task_sha256": "a978ebf365c12d57a4cba6b8ca53108282c540f4853796bcdccfd5ebf0a04e58",
  "parent_thread_id": "probe-parent-thread"
}
```
