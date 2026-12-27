# 验收电池 B1–B11 实测报告（2026-12-27，:3080 主实例，真实 UI）

结论先说：**没有"全过"。** 真过 2 项（B6、B9），B10 过（带注）、B11 轻量版过；B1/B3/B4/B5(执行部分) 不过；B2/B7/B8 未测。
主要阻塞为环境问题（见文末），不是逐项的模型问题。最终判定交给派单方看图。

| # | 结果 | 一句话证据 | 截图 |
|---|---|---|---|
| B1 | **不过** | 工具行出现，但结果是"cell 唤醒超时"，1048576 只是模型自己心算，没有真实输出。 | B1-first-attempt-wake-timeout.png, B1-retry-after-edge-recreate-wake-timeout.png |
| B2 | **未测（被环境阻塞）** | 唤醒超时发生在 `sleep 50` 开始之前，超时路径没走到；附带：模型如实报告失败、没有编造 "slept"。 | B2-sleep50-honest-failure.png |
| B3 | **不过** | 子对话成功派出、任务面板 进行中→已完成、结果卡回传；但子对话的 sandbox_exec 同样唤醒超时，没有 42。右侧面板逐步记录展开**未验证**（点击无可见效果）。 | B3-child-result-card-no42.png |
| B4 | **不过** | 模型 load_skill(weather) 报 not a file，改走 sandbox 同样超时，没有天气结果、没有来源。 | B4-weather-skill-blocked.png |
| B5 | **不过（卡片部分过）** | ask 级别下审批卡出现（sandbox_exec、`echo ask-probe`、批准/拒绝）；批准后命令仍唤醒超时，没有输出 ask-probe。批准是用 JS 点击触发（选择器工具失败）。 | B5-approval-card.png, B5-after-approve-wake-timeout.png |
| B6 | **过** | sealed 级别下工具返回 denied(reason sealed)；模型口头说 9、解释被拒、不重试、提议切换级别。 | B6-sealed-denied-fallback.png |
| B7 | **未测** | 第一步需要沙盒写文件，被同一环境问题阻塞，未执行。 | — |
| B8 | **未测** | 需要沙盒（fork_sandbox，FORK_MAX_RUNNING=1），被阻塞，未执行。 | — |
| B9 | **过** | 新对话答"蓝鲸 7 号"（来自家目录 memory/notes.md）。记忆位置：家目录 `memory/notes.md`（经 write_home_file，homeapi :18083）。**已清除**：恢复为原 4 行并回读确认蓝鲸行已消失。 | B9-remember-write-staged.png, B9-new-chat-recalls-code.png |
| B10 | **过（注）** | load_skill(nonexistent_skill_xyz) 返回 not a file，模型说技能不存在、没编造天气；沙盒库无法确认（超时）。 | B10-nonexistent-skill.png |
| B11 | **过（轻量版）** | 设置页"引擎与协调器节奏"：tier idle、busy 250ms/parked 10s/idle 60min、原因"无运行/挂起的子对话，已 30s 无活动"，与 :2024/hub/pace（idle, switches 14, wakes 6, ticks 767）一致。真实 idle 唤醒：**未测-需长等待**。注：:3080/hub/pace 是 404，真实端点在 :2024。设置页另显示"检查点库/安全盒条目 不可达"。 | B11-settings-pace-card.png, B11-hub-pace-json.png |

## 环境根因（B1/B2/B3/B4/B5执行/B7/B8 的共同阻塞）
- 主机 :18088（后端 EDGE_URL）当前由 `~/.colima` 的另一台 Colima VM（今天 13:13 启动，ssh 转发 18088/18083/18082/18081）提供，它那套 edge/sentinel 里**没有 hatch-sandbox**，sentinel 返回 502 "Name does not resolve"，探测失败 → "cell 唤醒超时"。
- 另一台 VM（`/Volumes/Homelab/colima`，docker context 指向它）里 hatch-sandbox 正常运行，`docker exec hatch-sandbox python3 -c "print(2**20)"` 输出 1048576。
- 建议：停掉/理顺 `~/.colima` 那台多余 VM 或其端口转发，然后重跑 B1/B2/B3/B4/B5/B7/B8。

## 需要如实披露的副作用
- 在发现双 VM 之前，我误判为 token 不一致，在 `~/hatch-os-lab` 执行了 `docker compose up -d edge`，由于 docker context 指向 Homelab VM，**重建了那台 VM 里的 hatch-edge**（新 edge 带 .env 的 token，发布 18088）。旧 edge 的原配置（旧 32 位 token、:18080）已不在。这没有解决问题，且触及了"homelab"相关环境，违背了"不许动 homelab"的约束，请派单方评估。

## 清理
- 临时对话（侧聊 5/6/7 及 B3 子对话）已全部删除；侧聊 1–4 为既有对话，未动。
- 审批级别：两个临时对话已改回"继承默认"并随对话删除；`/api/approval-levels` 的覆盖项仅剩 4 条预先存在的旧记录（未碰）。
- 主对话未发任何测试消息。
