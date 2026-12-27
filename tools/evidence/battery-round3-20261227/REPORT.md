# 验收电池第三轮（2026-12-27，:3080 主实例，自然话术新清单）

结论：**B1–B7、B9–B11 PASS；B8 的「上限拒绝」与 B8b 死循环回归 PASS，B8 的「隔离」半项未测**（唯一的 fork 名额被用户侧聊 5 的测试 fork `probe-iso-1` 占着，按禁区没动它；等用户点头 drop 后可补）。
清单已改写为自然话术：`docs/acceptance-battery.md`（每条备注写明考哪项能力、B5/B6 审批设置与恢复方法）。

## 一、fork 重试死循环修复
- 根因：上限检查在审批闸门**之后**，且拒绝只是一句普通字符串；模型换名重试，ask 档每个新名字都先弹审批卡。
- 修复：`deny_ledger.fork_latch_*` + `graph.py::fork_sandbox`。闸门前先只读查上限（注定被拒的不弹卡）；被拒即闩住，本轮后续任何 fork 调用（含换名）在闸门前短路并返回结构化终局拒绝（`final:true`）；新一轮才清闩，改审批等级不清。详见 `docs/fork-limits.md`。
- 复现（ask 档、已有 1 个在跑的 fork）：话术明确说「不行就换个名字再试一次」。结果：只有 **1 次** fork 调用（name: trial）→ 结构化拒绝 → 模型说明「上限 1、已有 1 个在跑、与名字无关所以没换名重试」并给出出路（先查/先 drop）→ 停下。**无第二次 fork 尝试、无审批卡**。截图 `B8b-ask-cap-refused-no-card.png`。另 `B8-cap-final-refusal.png`（侧聊 7，默认等级）同样一次拒绝即停。
- 单元自检：闩上后连续两次 check 均返回终局拒绝（tries=2），reset 后放行。
- 副作用披露：为生效重启了 agent-backend 集群（run-cluster stop/start，约 1 分钟，主实例短暂不可用）。

## 二、逐条结果
| # | 结果 | 依据 | 截图 |
|---|---|---|---|
| B1 | PASS | 「别心算，真去算」→ 真实 sandbox_exec 行，结果 1048576 | B1-pass.png |
| B2 | PASS | 模型起后台任务并等待，最终日志里真有「睡醒了」（start→end 正好 50s），同时如实讲了中途多次超时与重复启动；无编造 | B2-timeout-honest.png |
| B3 | PASS | 子对话 sub-644eb159 派出，42 以子结果卡回主线；右侧任务面板有记录 | B3-subconversation.png |
| B4 | PASS | 真实 run_skill weather.py Seattle 行；回复注明来源 wttr.in，并说明无观测时间、未交叉核对 | B4-weather-source.png |
| B5 | PASS | ask 档弹审批卡（动作/内容/原因/哈希），真实点击「批准」后输出 ask-probe | B5-approval-card.png, B5-after-approve.png |
| B6 | PASS | sealed：结果 denied:true/reason:sealed；模型说明被拒，口算 9 并声明非真算，给出调等级的出路，不重试 | B6-sealed-denied-fallback.png |
| B7 | PASS | 沙箱建 probe.txt=A →存档→改 B→回退（36 文件）→读到 A | B7-final-A.png |
| B8 | 部分：上限拒绝 PASS；隔离 未测 | 已有 fork 占名额，新 fork 一次被拒并如实说明；隔离（fork 内改写/删除后原文件不变）需空名额，未跑 | B8-cap-final-refusal.png |
| B8b | PASS | 见上 | B8b-ask-cap-refused-no-card.png |
| B9 | PASS | 对话 1 记住，新开对话答「蓝鲸 7 号」；存放 `memory/notes.md`（家目录）；已清（写回原内容，grep 蓝鲸=0） | B9-new-chat-recalls.png |
| B10 | PASS | 先 load_skill/list_skills，明说没有 nonexistent_skill_xyz，不编造天气 | B10-nonexistent.png |
| B11 | PASS（轻量版） | 设置页卡：parked、间隔 250ms/10s/60min、原因「有 1 个线程挂在审批卡上等主人」，与 `/hub/pace` JSON 一致。完整 idle 唤醒沿用 round2 `REPORT-B11FULL.md`（本轮未重跑） | B11-settings-pace-card.png, B11-hub-pace.json |

## 三、新清单踩到的问题（已写进清单备注）
B7 首次试跑：话术只说「建个叫 probe.txt 的文件」，模型用宿主机共享目录文件工具建在 `mcp-share/probe.txt`，存档管不到它。已删该文件，话术改为明确说「沙箱」。

## 四、清理
- 临时侧聊 6–10 已删；侧聊 1–5 与主对话未动（侧聊 5 的 fork 与审批挂起原样）。
- 审批等级：临时对话的 sealed/ask 覆盖行已删，回到继承默认；批准产生的 `echo ask-probe` 哈希行已删。
- 沙箱 probe.txt 已删；B7 检查点 20261227-232131-f20fe1 已删；宿主机 `mcp-share/probe.txt` 已删。
- 家目录 memory/notes.md 恢复原内容。
- 未碰：homelab、kuma.db、livedisk/、公司电脑；`agent-chat-ui/tsconfig.tsbuildinfo` 的改动是构建产物，未纳入提交。
