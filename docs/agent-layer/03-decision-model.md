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

1. backend 加 `src/agent/decide.py`：`decide(scene, options, context) -> dict`，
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
