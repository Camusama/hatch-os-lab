# approval-levels-20261227 记录（实例 localhost:3080 主实例，内置浏览器）

## 放哪、怎么做
- 设置页「权限」分类顶部新增「审批等级（Supabase · approval_levels）」卡：默认等级下拉 + 每条对话一行（未单独设过的显示“继承默认：xxx”，下拉第一项为“继承默认”，选它即清除覆盖）+ 「残留的等级行」（approval_levels 里有、但线程已不存在的行，带清理按钮；本单没有动这 4 条既有残留）。
- 后端接口：`GET/POST /api/approval-levels`（Next 服务端路由）→ `tools/approval_levels.py`（agent-backend venv，psycopg 读写 Supabase，DSN 只在服务端 .env）。前端不直连数据库。
- 等级枚举：脚本运行时从 `agent-backend/src/agent/graph.py` 的 `LEVELS` 读取（full / approve-for-me / ask / sealed），没有新造。
- 缓存：无。graph.py `_effective_level()` 每次工具调用现查 approval_levels，改完下一次调用即生效，无需重启集群（验收 3 即是改完立刻发操作就弹卡）。
- 级联：`hub.delete_conversation` 新增删 `thread:<id>` 行；设置页「数据控制」的删线程也同样清。
- 额外补的一处缺口（验收 3 逼出来的）：原前端对 `approval_request` 中断只渲染通用的 “Human Interrupt” JSON 表，**没有批准/拒绝按钮**（03a 截图为证）。新增 `approval-card.tsx`，显示动作、内容、原因、内容哈希和「批准 / 拒绝」按钮，按钮用 resume `{decision: approve|reject}` 回后端。

## 与验收逐条对应
1. 01-settings-levels-dark.png：默认等级 + 对话列表及各自等级（深色）。浅色见 02b、05。
2. 新建侧聊（侧聊 6，thread 01a2b6f5-…），先发一句“收到”让它有检查点（设置页列表来自 checkpoints），设置页改为 ask：02-set-ask-dark.png / 02b-set-ask-light.png；Supabase 里读回 `thread:01a2b6f5… = ask`。
3. 发 `rm -rf /tmp/approval-ui-test-nonexistent`：03a 为修复前的通用卡（无按钮），03-approval-card-dark.png 为修复后的完整审批卡（动作、内容、原因、哈希、批准/拒绝按钮）。**浅色没有审批卡截图**（卡片在点拒绝前才截了深色，切浅色时已处理完）。
4. 点拒绝：04-rejected-not-executed-dark.png / 04b-rejected-light.png：工具结果 denied=true, reason=owner_denied，助手说明未执行。sentinel 审计里今天没有新的 sandbox_exec ALLOW（最新一条是昨晚 22:48）。
5. 删侧聊 6 后：Supabase 读回该 thread 的覆盖行为空、检查点列表也没有它；设置页该行消失，对话数 12→11，单独设过的 0 条：05-after-delete-row-gone-light.png。清理由 hub 的级联完成（hub.py 改后 langgraph dev 热重载生效，没重启集群）。
- 顺带：操作中误点多建了一条空白侧聊（侧聊 5），也已删除。
