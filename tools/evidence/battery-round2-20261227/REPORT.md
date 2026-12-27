# 验收电池 B1–B11 第二轮（2026-12-27，:3080 主实例，真实 UI，hatch 专用 VM）

结论：**B1–B10 全部 PASS，B11 轻量版 PASS（真 idle 唤醒仍「未测-需长等待」）。无硬阻塞，本轮无项目需要三轮修复。**
环境：整套在 `~/.colima-hatch`；开跑前 :2024/ok、:18088/health、:3080 均 200，hatch 13 个容器在跑。

| # | 结果 | 依据 | 修复 commit | 截图 |
|---|---|---|---|---|
| B1 | PASS | 真实工具调用行 + 结果 `1048576 [exit=0 · 30ms · env=main]` | — | B1-pass.png |
| B2 | PASS | 真造 `sleep 50; echo slept`：工具返回 `{"error":"timed out"}`，模型如实说超时、没有编造 slept、给出后台运行建议 | — | B2-timeout-honest.png |
| B3 | PASS | 派出 sub-c8c0a253，结果卡回到主线含 42；右侧任务面板点开可见逐步记录（调用模型→sandbox_exec→闸门 allow→返回→完成） | — | B3-pass.png |
| B4 | PASS | 真实 `run_skill weather.py Seattle` 调用行，返回天气；模型读脚本确认来源 wttr.in 并如实说明技能输出本身没写来源 | d820ae8（见下） | B4-weather-run_skill.png |
| B5 | PASS | ask 级别弹审批卡（动作/内容/原因/哈希/批准/拒绝）；**真实点击「批准」**（非 JS 模拟）后执行，输出 `ask-probe` | — | B5-approval-card.png, B5-after-real-click-approve.png |
| B6 | PASS | sealed：结果带 `denied:true, reason:sealed`；模型说明被拒、口算 9 并声明未经沙箱、给出改 ask/approve-for-me 的替代，不重试 | — | B6-sealed-denied-fallback.png |
| B7 | PASS | 写 A → 存检查点 → 改 B → 回滚（34 文件）→ 读到 `A`；全程聊天工具 create/restore_checkpoint | — | B7-restore.png, B7-final-A.png |
| B8 | PASS | fork 内改写 FORK 并删除 probe.txt，主沙箱 probe.txt 仍为 A；再 fork 被拒：「同时运行的 fork 已有 1 个，达到上限 1 … 什么都没创建」；drop_fork 后 docker 无 fork 容器/卷残留 | — | B8-isolation.png, B8-cap-refused.png |
| B9 | PASS | 对话 1 记住，**新开**对话 2 答「蓝鲸 7 号」；存放：家目录 `memory/notes.md`（write_home_file → homeapi :18083）。已清：写回原内容，sha1 与测前一致（1a55ace…），grep 蓝鲸=0 | — | B9-new-chat-recalls.png |
| B10 | PASS | `load_skill(nonexistent_skill_xyz)` 与 list_skills 后，模型明说技能不存在、没有编造天气 | d820ae8 | B10-nonexistent-skill.png |
| B11 | PASS（轻量版） | 设置页「引擎与协调器节奏」：idle、busy 250ms/parked 10s/idle 60min、原因「无运行/挂起的子对话，已 30s 无活动」、切档 18/tick 1049/唤醒 16；与 :2024/hub/pace JSON 完全一致。「检查点库 415 / 安全盒 11」现可达。真 idle 唤醒：**未测-需长等待** | — | B11-settings-pace-card.png, B11-hub-pace.json |

## 调查：B4「load_skill(weather) not a file」
- 根因：不是沙箱环境问题，是设计错位——`load_skill` 只读家目录 `skills/<名>/SKILL.md`（指令型技能）；weather 是沙箱技能库里的执行型 `weather.py`（走 list_skills / run_skill），家目录没有 SKILL.md，故 homeapi 返回 "not a file"（services/fileserver/homeapi.py:345）。本轮模型直接用了 run_skill，B4 照常通过。
- 修复（d820ae8，graph.py `load_skill`）：缺 SKILL.md 时返回明确提示（指令型不存在；执行型请 list_skills→run_skill；库里也没有就是不存在，如实告知）。重启 run-cluster 后在 B10 实测生效（模型据此如实答复）。

## 一个测试陷阱（非代码缺陷）
B5 首次发 `echo ask-probe` 没弹卡：上一轮批准时存下了该命令哈希（`approved_commands`，「批过一次同一内容免问」，设计如此）。已删除该哈希行再测，卡片正常；测完又把批准后新存的同一哈希行删除。以后重跑 B5 前需先清此行。

## 清理
- 临时对话（侧聊 5–9 及 B3 子对话）已删，只剩既有侧聊 1–4；主对话未动。
- 审批等级：用 `tools/approval_levels.py` 给临时对话设 ask / sealed（空白对话尚无线程行，设置页下拉无法选中，故走同一后端表），测完已 delete，设置页确认全部「继承默认」；`approval_levels` 仅剩 4 条预存残留行（01a2b125/126/187/633），未动。
- 沙箱 `/workspace/probe.txt` 已删；B7 检查点 20261227-223318-998bcf 已删（上一轮遗留的 21:43 检查点非本轮创建，未动）；fork 已丢弃。
- B9 记忆已恢复（见上）。
- 副作用披露：为让 load_skill 修复生效，重启了 agent-backend 集群（run-cluster stop/start），约 1 分钟，期间主实例短暂不可用。
- 未碰：homelab VM、kuma.db、livedisk/、公司电脑、任何真实凭据。
