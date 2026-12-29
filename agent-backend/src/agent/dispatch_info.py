"""「任务」标题旁 info 弹窗的内容：子任务和主对话怎么通信。

数字都取自真正在用的常量，改了那边这里跟着变。句子是固定文案，改了实现要跟着改：
- 派出去、上限：spawning.py、policy/decisions.py；任务能看到什么：subagents.py、custom_agents.py
- 进度：tasks.py、task_progress.py；结果卡与合成答复：child_reports.py、dispatch.py
- 审批：tasks.decide_task、policy/gate.py；叫停：tools/dispatching.py；共用 VM：vmops.py
"""
from agent import child_reports, dispatch
from agent.policy import decisions


def plain_duration(seconds: float) -> str:
    """600 → 10 分钟；整天、整小时用大单位。"""
    for size, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if seconds >= size and seconds % size == 0:
            return f"{seconds // size:g} {unit}"
    return f"{seconds:g} 秒"


def info() -> dict:
    work, approval, delivery = map(plain_duration, (
        decisions.WORK_LIMIT_S, decisions.APPROVAL_WAIT_S, child_reports.PARENT_WAIT_S))
    return {"sections": [
        {"title": "怎么派出去", "items": [
            "主对话写一份任务说明，再另开一条单独的对话去做。这里说的是标着「另开的任务」的卡片。",
            "任务看不到你和主对话聊过什么，也看不到你传的附件。需要的背景，要由主对话写进说明里。",
            "交给有名字的帮手时，会带上它自己的设定和记忆，它也记得以前做过的任务；同一个帮手的几件事排队做。",
            f"一条对话最多同时跑 {decisions.MAX_PARALLEL} 个任务。任务自己不能再往下派。"]},
        {"title": "怎么知道进度", "items": [
            "任务每走一步都会记下来。这个面板直接读这些记录，自动刷新，不靠主对话转告。",
            "主对话平时不盯进度。你问它做到哪了，它才去查。",
            f"一个任务最多干 {work}，超时就停下，算失败。等你批准的时间不算在内。"]},
        {"title": "结果怎么回来", "items": [
            "任务做完会自己写一段汇报，做成结果卡放回派它的那条对话。卡片上是任务的原话，主对话没有改过。",
            "同一次派出的都结束后，主对话读完这些汇报，通常会再用自己的话给你一个总的答复。那是转述，会有取舍，要核对就看卡片。",
            f"汇报太长会截短：卡片最多放 {child_reports.CARD_MAX_CHARS} 字，主对话最多读到 {dispatch.RESULT_MAX_CHARS} 字，全文另存在你的文件里。",
            f"主对话正忙，或正等你批准别的事，结果会先等着，最长 {delivery}。等不到就不发卡片了，只留在这个面板里。"]},
        {"title": "要你批准时", "items": [
            "任务会停下，批准的按钮出现在这个面板的任务卡里，标着「等你处理」。主对话里不会出现。",
            "只有你登录后能点，主对话不能替你点。",
            "你的决定直接送到那个任务，不经过主对话。批准了，它从停下的地方接着做；拒绝了，那一步不做，它换个办法或照实汇报。",
            f"最长等 {approval}，过了算失败。"]},
        {"title": "中途改主意", "items": [
            "任务派出去以后，主对话没法给它补话。要改方向，就让主对话叫停它，再重新派一个。",
            "任务在跑的时候，你可以照常和主对话聊别的。"]},
        {"title": "任务之间", "items": [
            "互相看不到对方的对话和进度，结果只交给派它的那条对话。",
            "但默认共用同一台 VM 和你的文件，不是各有一台：一个任务改了文件，别的任务会看到；同时跑命令也可能撞上，其中一个要稍后再试。",
            "只有派的时候指定用复制出来的那台 VM，命令才分开跑；你的文件仍是同一份。"]},
    ]}
