// 跑法：node --experimental-strip-types scripts/plain-words.test.mts
import * as p from "../src/lib/plain-words.ts";
import assert from "node:assert/strict";
const eq=(a:any,b:any)=>assert.equal(a,b);
eq(p.taskTitle("fork","fork 沙箱 试验用"),"复制一台电脑：试验用");
eq(p.taskTitle("fork","fork 沙箱 "),"复制一台电脑");
// 任务标题：早期任务直接拿派单正文当标题，也换词；引用的命令、用户起的副本名不动
eq(p.taskTitle("subconversation","等50秒后报睡醒了"),"等50秒后报睡醒了");
eq(p.taskTitle("subconversation","[researcher] 算2^200有几位"),"[researcher] 算2^200有几位");
eq(p.taskTitle("subconversation",'计算 2 的 20 次方。用 sandbox_exec 运行 `python3 -c "print(2**20)"` 得出结果'),'计算 2 的 20 次方。运行 `python3 -c "print(2**20)"` 得出结果');
eq(p.taskTitle("subconversation","你是被派出的子对话，请自己完成，不要再派子对话。注意：sandbox_exec 默认超时约 15 秒"),"你是另开的任务，请自己完成，不要再另开任务。注意：「运行命令」默认超时约 15 秒");
eq(p.taskTitle("fork","fork 沙箱 sandbox_exec"),"复制一台电脑：sandbox_exec");
eq(p.plainResult('已建好独立沙箱 fork-605a47dd（a（b）c），来源：主沙箱当前状态，用时 1.4 秒。调用 sandbox_exec / run_skill 时传 env="fork-605a47dd"；用完 drop_fork。'),"已复制好一台电脑「a（b）c」，内容和原来那台现在的一样，用了 1.4 秒。两台互不影响，不用了说一声就能删。");
assert.match(p.plainResult('{"denied": true, "reason": "fork_cap_reached", "hint": "fo'),/^没有新建/);
assert.match(p.plainResult('{"denied": true, "reason": "sealed"}'),/权限设置/);
eq(p.plainResult('{"a":1}'),'{"a":1}');
eq(p.plainResult("子对话是什么？这是模型写的"),"子对话是什么？这是模型写的");
eq(p.plainStep("模型决定调用：sandbox_exec、run_skill"),"决定动手：运行命令、使用技能");
eq(p.plainStep(`执行工具 sandbox_exec：{'command': 'python3 -c "print(1)"', 'env': 'main'}`),'运行命令：python3 -c "print(1)"');
eq(p.plainStep("执行工具 list_skills：{}"),"查看有哪些技能");
eq(p.plainStep("工具 run_skill 返回（失败）"),"使用技能：没有成功");
eq(p.plainStep("闸门裁决 sandbox_exec：ask"),"权限检查「运行命令」：要先问你");
eq(p.approvalContent("sandbox_exec","[env=main] skill x; rm -rf $1 [env=a]"),"skill x; rm -rf $1 [env=a]");
eq(p.approvalContent("run_skill","[env=main] skill weather.py Seattle"),"weather.py Seattle");
eq(p.approvalContent("sandbox_exec","[env=fork-1] ls\n$& b"),"（在复制出来的那台上，编号 fork-1）ls\n$& b");
eq(p.approvalContent("fork_sandbox","fork_sandbox 试验用 20261228-010101-abcdef"),"试验用 20261228-010101-abcdef");
eq(p.approvalContent("message_peer","fork_sandbox a"),"fork_sandbox a");
eq(p.paceReason("刚有活动（run_started，3s 前，余温 30s）"),"3 秒前刚有活动（有新消息要处理），30 秒内仍算忙");
eq(p.auditVerdict("DENY-sandbox-initiated"),"拦下");
eq(p.plainToolResult("$ skill weather.py X\n9°C\n[exit=0 · 887ms · env=main]"),"$ weather.py X\n9°C");
eq(p.plainToolResult("$ ls\nno\n[exit=2 · 8ms · env=main]"),"$ ls\nno\n（出错，代码 2）");
eq(p.plainToolResult('{"a": 1}'),'{"a": 1}');
eq(p.plainToolResult("已派出子对话 sub-05a5de90（agent：x）。"),"任务已经派出去了，做完会把结果发回来。");
eq(p.plainToolResult("hi\n[exit=0 · ?ms · session=main · env=fork-1]"),"hi");
eq(p.plainStep("开始处理：【自定义 agent 身份】你现在是 ⏎ x"),"开始处理");
eq(p.plainStep("开始处理：查天气"),"开始处理：查天气");
// 派单正文：内部词换掉，引用的命令不动
eq(p.plainStep("开始处理：任务：目标：在沙箱里真实等待 50 秒，然后输出“睡醒了”。 ⏎  ⏎ 步骤： ⏎ 1. 用 sandbox_exec"),"开始处理：任务：目标：在工作环境里真实等待 50 秒，然后输出“睡醒了”。 ⏎  ⏎ 步骤： ⏎ 1. 用「运行命令」");
eq(p.plainStep("开始处理：任务：步骤：用 sandbox_ex"),"开始处理：任务：步骤：用「运行命令」");
eq(p.plainTaskText("用 sandbox_exec 运行 `echo 沙箱; ls sandbox`，再用 `run_skill`"),"运行 `echo 沙箱; ls sandbox`，再用「使用技能」");
eq(p.plainTaskText("用 sandbox_exec 运行 python3 fork.py --env=main sandbox，在主沙箱里"),"运行 python3 fork.py --env=main sandbox，在工作环境里");
eq(p.plainTaskText("运行 `echo 沙箱; sandbox_ex"),"运行 `echo 沙箱; sandbox_ex");
eq(p.plainTaskText("你是被派出的子对话，不要再派子对话。"),"你是另开的任务，不要再另开任务。");
eq(p.plainTaskText("本任务的沙箱环境是 env=fork-605a47dd，"),"本任务的工作环境是 复制出来的那台，");
eq(p.plainTaskText("读 /home/sandbox/a.txt 和 my_file_x"),"读 /home/sandbox/a.txt 和 my_file_x");
// 实际跑过的命令、工具原始结果不许换词
eq(p.plainStep("执行工具 sandbox_exec：{'command': 'echo 沙箱 sandbox_exec 子对话', 'env': 'main'}"),"运行命令：echo 沙箱 sandbox_exec 子对话");
eq(p.plainToolResult("$ echo 沙箱\n沙箱 sandbox_exec\n[exit=0 · 8ms · env=main]"),"$ echo 沙箱\n沙箱 sandbox_exec");
eq(p.approvalContent("sandbox_exec","[env=main] echo 沙箱 sandbox_exec"),"echo 沙箱 sandbox_exec");
// 回报三档、补话
eq(p.plainToolResult("已派出子对话 sub-05a5de90（agent：默认，继承等级 full，回报方式 poll：x）。"),"任务已经派出去了。做完不打扰你，下次说话时再告诉你结果。");
eq(p.plainToolResult("已派出子对话 sub-05a5de90（agent：默认，继承等级 full，回报方式 none：x）。"),"任务已经派出去了。做完不会回来报告，结果看右侧面板。");
eq(p.plainToolResult("已补给 sub-05a5de90：它做完"),"话已经带给那个任务，它做完手头这一步会照着调整。");
eq(p.plainResult("子对话被主人叫停。\n\n（中途补的话没来得及用上。）"),"被你叫停了。\n\n（中途补的话没来得及用上。）");
eq(p.plainStep("开始处理：主对话在你干活期间补充了下面的话（后面"),"带着补充的要求接着做");
eq(p.plainStep("主对话补充了要求：用 sandbox_exec 跑"),"主对话补充了要求：跑");
console.log("ok");
