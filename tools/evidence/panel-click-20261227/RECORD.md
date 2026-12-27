# panel-click-20261227 (localhost:3080 dev, 内置浏览器, 真实点击 human:true)

## 覆盖层真实身份
- 组件:agent-chat-ui/src/components/thread/index.tsx 里的 **Artifact 侧栏槽位**
  (`<div className="relative flex flex-col border-l"><div className="absolute inset-0 flex min-w-[30vw] flex-col">`,
  内含 ArtifactTitle / 关闭按钮 / ArtifactContent),是上游 agent-chat-ui 自带的,不是 OMB 占位层。
- 为什么盖住任务面板:外层网格 `grid-cols-[minmax(0,1fr)_0fr]`,产物未打开时这一列宽 0;
  但内层 absolute 层 `min-w-[30vw]` 不受 0 宽约束,且外层槽位没有 overflow 裁剪,于是向右溢出约 384px,
  正好叠在 320px 的 TaskPanel 上(TaskPanel 是网格的后一个兄弟,DOM 顺序在后但该层是 absolute 溢出且命中测试在上)。
- 修法:槽位外层加 `min-w-0 overflow-hidden`,未打开产物时 `pointer-events-none` + `inert` + `aria-hidden`,
  并只在打开时才画 `border-l`。没用 z-index。

## 验证
- V1-01 浅色:真实点击任务卡 → 展开,步骤明细可见。
- V1-02 浅色:切到侧聊 1 再切回主对话 → 再点同一卡,仍能展开。
- V1-03 深色:折叠再展开,步骤明细可见。
- 命中测试:任务面板内取点 elementFromPoint 命中 task 卡标题 div,不再是覆盖层。
- 局限:用的是已结束的既有任务(4 条),没有新开 loop 产生新任务。

## V3 审批卡:未完成
- hatch-postgres 已启动,approval_levels 结构符合预期(subject text pk, level text)。
- 给临时侧聊写入 thread:<id>=ask 后发 `rm -rf /tmp/approval-test-dir`,**没有弹卡,直接执行**(目录本就不存在,无实际影响)。
- 原因:agent-backend/.env 的 DATABASE_URL 指向 Supabase 云库,不是本地 hatch-postgres 容器,后端读不到我写的本地行。
  把等级写进云库不在授权范围,停手。
- 已清理:本地写入的行已删除;两条临时侧聊已删(含一次误触发多建的一条);hatch-postgres 已 stop 回 Exited。
