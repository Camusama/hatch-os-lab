# final-polish-20261227 记录(实例 localhost:3080 主实例,内置浏览器,浅色主题)
结论一律留给派单方看图定论;下面只写现象和实测数字。

## 小修:任务卡预览纯文本
- 改动:agent-chat-ui/src/components/thread/task-panel.tsx,新增 stripMarkdown(),仅在卡片「收起」时对 result 预览使用(剥 ** # > - ` 链接等标记符号)。展开后的完整结果仍是原文(含 **),未改,因为任务只要求预览。
- 截图:01-preview-dark.png(深色)、02-preview-light.png(浅色)。预览里 [researcher] 卡原文以 `**西雅图现在…**` 开头,预览中已无星号。
- commit dd7dbb0 已 push。

## V1 切对话后点任务 —— 不通过
- 主对话里、刷新后的初始状态下,三张旧任务卡和新任务卡,真实点击全部被拦:点击目标被 `div.absolute.inset-0.flex.min-w-[30vw].flex-col` 盖住(位置 x=960 宽 384 高 720,内容为空,pointer-events:auto,与右侧任务栏完全重叠)。浏览器工具对真实点击做命中检测,报 "covered by div.absolute.inset-0",点击没有落到任务卡上。
- 切到侧聊 1 再切回主对话后,再次真实点击新任务卡:同样被拦(V1-05 为切回后的画面,覆盖层不可见但存在)。
- 对照:用脚本 .click() 代点(仅作诊断,不算通过)可以展开。老的 3 张任务展开后显示「暂无逐步记录」;本次新发的任务(sandbox_exec print(7*6))展开后有步骤明细:「第 2 步 · 已用 5/60 步额度、用时 7 秒」,逐行「+1 秒 开始处理 / +1 秒 调用模型 / +4 秒 模型决定调用 sandbox_exec / …」(V1-04)。即后端数据对,前端真人点击被覆盖层挡住 = 旧界面同一个缺陷仍在。
- 未改代码(约束)。线索:覆盖层看起来是对话区右侧的 artifact 侧栏(grid-cols-[1fr_0fr] 里 min-w-[30vw] 的 absolute 子元素),溢出到任务栏上方。

## V2 删除即时性
- 新建侧聊 2 → 点删除 → 确认。在页面里挂了捕获阶段 click 监听和 MutationObserver,从确认按钮点击到列表中该条目消失:409 ms(单次实测)。小于 1 秒,不标待优化。
- 截图:V2-01-delete-confirm.png(确认条)、V2-02-after-confirm.png(删除后,列表只剩侧聊 1)。
- 附带现象:删除后主对话区瞬间是空白(V2-02),随后恢复。轻微,待你判断。

## V3
- 语音模式入口:点开后是居中弹窗,标题/红色按钮/提示文字/「结束语音模式」均完整,无裁切(V3-02-voice-mode.png)。附带现象:弹窗开着时,输入框的消息仍能发出去,弹窗不拦输入。
- 审批卡:没能弹出来。让 agent 用 sandbox_exec 跑 `rm -rf … && curl …`,直接执行了(V3-01),agent 说当前对话等级是 approve-for-me,弹卡要把等级设为 ask。设置界面「权限」页没有等级开关,只能写库里 approval_levels(subject=thread:<id>=ask)。但 hatch-postgres 容器 4 小时前已 Exited(0),设置页也显示「检查点库 不可达」;按 spec,读不到等级会落回 approve-for-me,所以现在不可能弹卡。启动 postgres 并改表属于改实例状态,超出本单约束,没动。需要审批卡截图的话,请你决定是否允许我 `docker start hatch-postgres` 并把一个临时侧聊的等级设为 ask(用完删)。

## 附带
- 为测 V1,向主对话发了 2 条消息(派 7*6 子任务;rm/curl 测试),产生了对应的任务与 /tmp/approval-test-dir 的 rm -rf(目录不存在,无实际影响)。
