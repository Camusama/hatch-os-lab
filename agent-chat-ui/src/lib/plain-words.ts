/**
 * 界面用词：后台的内部词 → 用户看得懂的说法。
 * 只在显示时换，库里的记录、工具名、参数、日志都不动，所以旧记录也一起变好懂。
 * 只认后台固定产出的句式；模型或用户自己写的字原样显示，
 * 例外是派单正文，见 plainTaskText：任务步骤「开始处理：」后面回显的那段，以及任务标题（早期任务直接拿派单正文当标题）。
 * 审批档位的说法与后端 agent/prompts.py 系统提示词【用词】一致，改一处要改两处。
 */

const LEVEL_LABEL: Record<string, string> = {
  full: "全部放行",
  "approve-for-me": "敏感的先问你",
  ask: "动手前都先问你",
  sealed: "一律拒绝",
};
export const levelLabel = (l?: string | null) => (l ? (LEVEL_LABEL[l] ?? l) : "—");

const TOOL_LABEL: Record<string, string> = {
  sandbox_exec: "运行命令",
  run_skill: "使用技能",
  save_skill: "保存技能",
  list_skills: "查看有哪些技能",
  list_home_skills: "查看技能清单",
  load_skill: "查看技能说明",
  fetch_url: "上网取数据",
  fork_sandbox: "复制一台电脑",
  list_forks: "查看复制出来的电脑",
  drop_fork: "删掉复制出来的电脑",
  create_checkpoint: "留底",
  list_checkpoints: "查看留底",
  restore_checkpoint: "恢复到留底",
  read_home_file: "读你的文件",
  write_home_file: "写你的文件",
  check_order: "登录网站查订单",
  ask_peer: "问同伴助手",
  message_peer: "请同伴助手发消息",
  spawn_subconversation: "另开一个任务",
  check_subconversations: "查看任务进展",
  stop_subconversation: "叫停任务",
  message_subconversation: "给任务补一句话",
  answer_subconversation: "答复任务的提问",
  ask_requester: "问主对话",
  continue_subconversation: "接着之前的任务做",
  list_custom_agents: "查看有哪些帮手",
  list_teammates: "查看有哪些帮手",
  reset_teammate: "让帮手从头开始",
  set_thread_level: "改审批等级",
  get_thread_level: "查看审批等级",
  switch_compute: "看或换命令在哪跑",
  run_routine_now: "立即运行定时任务",
  voice_agent: "打电话",
};
/** 没登记的工具（如外接工具）原样显示名字 */
export const toolLabel = (name?: string | null) => (name ? (TOOL_LABEL[name] ?? name) : "—");

const KIND_LABEL: Record<string, string> = {
  subconversation: "另开的任务",
  peer: "同伴助手",
  fork: "复制电脑",
  worker: "后台任务",
};
export const kindLabel = (kind: string) => KIND_LABEL[kind] ?? kind;

export const taskTitle = (kind: string, title: string) =>
  kind === "fork" ? title.replace(/^fork 沙箱\s*/, "复制一台电脑：").replace(/：$/, "") : plainTaskText(title);

const DENIED: Record<string, string> = {
  fork_cap_reached: "没有新建：复制出来的电脑数量已经到上限了。先删掉不用的那台，再说一次就能建。",
  owner_denied: "没有执行：你没有批准这个动作。",
  sealed: "没有执行：这条对话的权限设置不许动手。",
};

const RESULT_PHRASES: [RegExp, string | ((...m: string[]) => string)][] = [
  [
    /^已建好独立沙箱 \S+?（(.*?)(?:，Sprites 后端)?），来源：(.*?)，用时 ([\d.]+) 秒。[\s\S]*$/,
    (_, name, from, s) =>
      `已复制好一台电脑「${name}」，内容和${from.startsWith("检查点") ? "你选的那份留底" : "原来那台现在的"}一样，用了 ${s} 秒。两台互不影响，不用了说一声就能删。`,
  ],
  [/^fork 被拒：[\s\S]*$/, DENIED.fork_cap_reached],
  [
    /^fork 失败：[\s\S]*$/,
    (all) => "没有复制成功。" + (all.includes("没有清理干净") ? "有些东西没清理干净，可以让助手再删一次。" : ""),
  ],
  [/^from_checkpoint 格式不对[\s\S]*$/, "没有复制：指定的那份留底找不到。"],
  [/^cell 唤醒(失败|超时)：[\s\S]*$/, "没有执行：要用的电脑没能启动。"],
  [/^(审查通过|用户已批准)，已发送并投递。[\s\S]*$/, "消息已经送达。"],
  [/^(审查通过|用户已批准)，但发送失败，没有送达：[\s\S]*$/, "消息没有送达：发送时出错了。"],
  [/^(审查通过|用户已批准)，但对方暂时收不到，还没有送达。[\s\S]*$/, "消息还没送到：对方暂时收不到。已经存好，会自动重试，最多一天。"],
  [/^用户拒绝了这条消息，未发送[\s\S]*$/, "没有发送：你拒绝了这条消息。"],
  [/^(提议|批准登记)失败：[\s\S]*$/, "消息没有发出去：发送前的检查没有完成。"],
  [/^问 (\S+) 出错：[\s\S]*$/, "没有问到 $1：对方没有回应。"],
  [/^排队期间被主人叫停，没有开始执行。$/, "排队时就被你叫停了，没有开始。"],
  [/^（用户点了停止，这次调用没有拿到结果。[\s\S]*$/, "你点了停止，没有等到结果。命令可能已经发出，做没做完不知道。"],
  [/^子对话被主人叫停。$/, "被你叫停了。"],
  [/^等主人审批超时，子对话没有继续执行。$/, "等你批准等得太久，没有继续做。"],
  [/^等主对话答复超时，子对话没有继续执行。$/, "等主对话答复等得太久，没有继续做。"],
  [/^子对话超时（(.*?)）未完成。$/, "超过时间（$1）还没做完，已停下。"],
  [/^子对话未产出文字回报（(.*?)）。[\s\S]*$/, "任务结束了，但没有带回结果（$1）。"],
  [/^子对话的 run 以 \S+ 结束，未产出完整回报。$/, "任务中途断了，没有带回完整结果。"],
  [/^子对话执行失败：[\s\S]*$/, "任务没能执行：中途出错了。"],
  [/^（子对话没有产出文字结果）$/, "（没有文字结果）"],
];

const AMEND_MISSED = "（中途补的话没来得及用上。）"; // 与后端 dispatch.AMEND_MISSED 一致

export function plainResult(text: string): string {
  const s = text.trim();
  if (s.endsWith(AMEND_MISSED)) return plainResult(s.slice(0, -AMEND_MISSED.length)) + "\n\n" + AMEND_MISSED;
  if (s.startsWith("{")) {
    try {
      const d = JSON.parse(s);
      if (d?.denied === true) return DENIED[d.reason] ?? "没有执行：被拦下了。";
    } catch {
      // 入库时截断过的旧拒绝记录解析不了
      if (/^\{"denied": ?true/.test(s))
        return DENIED[/"reason": ?"(\w+)"/.exec(s)?.[1] ?? ""] ?? "没有执行：被拦下了。";
    }
    return text;
  }
  for (const [re, to] of RESULT_PHRASES)
    if (re.test(s)) return typeof to === "string" ? s.replace(re, to) : s.replace(re, to as any);
  return text;
}

/** 聊天里收起的工具结果：先给人看的说法，展开后仍是原文 */
export function plainToolResult(text: string): string {
  const s = text.trim();
  if (/^已派出子对话 sub-\w+/.test(s)) {
    if (s.includes("回报方式 poll")) return "任务已经派出去了。做完不打扰你，下次说话时再告诉你结果。";
    if (s.includes("回报方式 none")) return "任务已经派出去了。做完不会回来报告，结果看右侧面板。";
    return "任务已经派出去了，做完会把结果发回来。";
  }
  if (/^已补给 sub-\w+/.test(s)) return "话已经带给那个任务，它做完手头这一步会照着调整。";
  if (/^已答复 sub-\w+/.test(s)) return "已经答复那个任务，它接着做了。";
  if (/^没有补上：sub-\w+ 已经结束/.test(s)) return "没有带到：那个任务已经结束了。";
  if (/^已删除 fork-\w+：/.test(s)) return "复制出来的那台已经删掉了。";
  return plainResult(text)
    .replace(/^\$ skill /, "$ ")
    .replace(/\n?\[exit=(-?\d+) · [\d?]+ms · [^\]]*env=[^\]]*\]\s*$/, (_, c) => (c === "0" ? "" : `\n（出错，代码 ${c}）`));
}

/* 派单正文：主助手写给另开任务的话，会原样回显在任务步骤里。换词与 agent/prompts.py【用词】一致。 */
const TASK_TEXT_WORDS: [RegExp, string][] = [
  [/(?:fork 出来的|fork 的|独立|fork )沙箱/g, "复制出来的那台"],
  [/主沙箱|沙箱环境|沙箱/g, "工作环境"],
  [/(?<![\w./=-])sandbox(?![\w./=-])/gi, "工作环境"],
  [/(?<![\w./-])env=["']?fork-\w*["']?/g, "复制出来的那台"],
  [/(?<![\w./-])env=["']?main["']?(?!\w)/g, "原来那台"],
  [/(?<![\w./=-])fork-[0-9a-f]+(?![\w./-])/g, "复制出来的那台"],
  [/(?<![\w./=-])fork(?![\w./=-])/gi, "复制"],
  [/被派出的子对话/g, "另开的任务"],
  [/(?:派出?|另开)子对话/g, "另开任务"],
  [/子对话/g, "另开的任务"],
  [/派单/g, "另开任务"],
  [/(?:子|自定义) ?agent(?!\w)/gi, "帮手"],
  [/检查点|(?<![\w./=-])checkpoint(?![\w./=-])/gi, "留底"],
  [/(?:家目录(?:里)?的? ?)?(?<![\w./-])memory\/notes\.md/g, "备忘"],
  [/家目录/g, "你的文件"],
  [/(?<![\w./=-])approve-for-me(?![\w./=-])/g, "敏感的先问你"],
  [/(?<![\w./=-])sealed(?![\w./=-])/g, "一律拒绝"],
  [/(?<![\w./=-])denied(?![\w./=-])/g, "被拦下"],
];
const TOOL_WORD = new RegExp(`(?<![\\w./=-])(?:${Object.keys(TOOL_LABEL).join("|")})(?![\\w./=-])`, "g");
// 正文里引用的命令：反引号里的，或以常见命令开头的一串英文
const QUOTED_COMMAND =
  /(```[\s\S]*?(?:```|$)|`[^`]*(?:`|$)|(?<![\w./-])(?:python3?|node|bash|sh|nohup|cat|ls|echo|sleep|curl|grep|git|cd|rm|cp|mv|mkdir)\s[\x20-\x7e]+)/;

function plainWords(s: string): string {
  let out = s
    .replace(/(?:用|使用|通过|调用) ?sandbox_exec ?(?=运行|执行|跑)/g, "")
    .replace(TOOL_WORD, (t) => `「${toolLabel(t)}」`);
  for (const [re, to] of TASK_TEXT_WORDS) out = out.replace(re, to);
  return out.replace(/ ?(「[^」]*」) ?/g, "$1");
}

/** 派单正文换成大白话；里面引用的命令一字不动。后台只给前 60 个字，末尾可能是半个工具名。 */
export function plainTaskText(text: string): string {
  const s = text.replace(/`(\w+)`/g, (all, w) => (w in TOOL_LABEL ? w : all));
  return s
    .split(QUOTED_COMMAND)
    .map((part, i, all) => {
      if (i % 2) return part;
      if (i === all.length - 1)
        part = part.replace(/(?<![\w./=-])[a-z]+_[a-z_]*$/, (w) => Object.keys(TOOL_LABEL).find((t) => t.startsWith(w)) ?? w);
      return plainWords(part);
    })
    .join("");
}

const VERDICT: Record<string, string> = { allow: "放行", deny: "拦下了", ask: "要先问你" };
/** 「a、b」这样一串工具名 */
const toolNames = (s: string) => s.split(/、|, /).map(toolLabel).join("、");

const STEP_PHRASES: [RegExp, (...m: string[]) => string][] = [
  [/^调用模型（上下文 (\S+) 条消息）$/, (_, n) => `正在思考（已看 ${n} 条消息）`],
  [/^模型决定调用：(.+)$/, (_, t) => `决定动手：${toolNames(t)}`],
  [/^开始处理：【自定义 agent 身份】[\s\S]*$/, () => "开始处理"],
  [/^开始处理：主对话在你干活期间补充了下面的话[\s\S]*$/, () => "带着补充的要求接着做"],
  [/^开始处理：([\s\S]+)$/, (_, body) => `开始处理：${plainTaskText(body)}`],
  [/^模型给出回复$/, () => "写出回复"],
  [/^执行工具 (\S+?)：([\s\S]*)$/, (_, t, input) => {
    // 入参是一段字典文本，只取第一个值给人看；完整入参在工具记录里
    const v = /^\{\s*['"]\w+['"]:\s*(['"])([\s\S]*?)(?:\1\s*[,}]|$)/.exec(input)?.[2];
    return toolLabel(t) + (v ? `：${v}` : "");
  }],
  [/^工具 (\S+) 返回(（失败）)?$/, (_, t, bad) => `${toolLabel(t)}：${bad ? "没有成功" : "有结果了"}`],
  [/^工具返回(（失败）)?$/, (_, bad) => (bad ? "这一步没有成功" : "这一步有结果了")],
  [/^闸门裁决 (\S+)：(\S+)$/, (_, t, v) => `权限检查「${toolLabel(t)}」：${VERDICT[v] ?? v}`],
  [/^第 (\d+) 步：调用 (.+)$/, (_, n, t) => `第 ${n} 步：${toolNames(t)}`],
  [/^第 (\d+) 步：工具 (\S+) 已返回$/, (_, n, t) => `第 ${n} 步：${toolLabel(t)}，有结果了`],
  [/^已产出阶段性文字$/, () => "已写出一部分内容"],
  [/^折叠历史$/, () => "整理较早的聊天记录"],
  [/^主对话动手次数用完，要求派单$/, () => "改为另开任务来做"],
  [/^临近\/触达步数上限$/, () => "快到步数上限了"],
  [/^触达步数上限$/, () => "到步数上限，停下了"],
  [/^(向主对话提问|主对话答复)：([\s\S]*)$/, (_, who, body) => `${who}：${plainTaskText(body)}`],
  [/^主对话补充了要求：([\s\S]*)$/, (_, body) => `主对话补充了要求：${plainTaskText(body)}`],
  [/^等审批中断$|^等用户审批$|^停下等你审批$|^等待审批$|^等你审批$/, () => "停下等你批准"],
  [/^审批已处理，继续(执行)?$/, () => "你已处理，继续"],
  [/^子对话(完成|失败|已叫停)$/, (_, s) => s],
  [/^工具异常$/, () => "中途出错了"],
];

export function plainStep(label: string): string {
  for (const [re, to] of STEP_PHRASES) if (re.test(label)) return label.replace(re, to as any);
  return label;
}

/** 审批卡上的内容：命令和正文必须一字不少，只换掉后台加的前缀 */
export function approvalContent(action: unknown, content: unknown): string {
  const s = String(content ?? "");
  let m: RegExpExecArray | null;
  if (action === "fork_sandbox" && (m = /^fork_sandbox ([\s\S]*?)\s*$/.exec(s))) return m[1];
  if (action === "drop_fork" && (m = /^drop_fork (\S+)$/.exec(s))) return `编号 ${m[1]}`;
  if ((action === "sandbox_exec" || action === "run_skill") && (m = /^\[env=([^\]\s]*)[^\]]*\] ([\s\S]*)$/.exec(s))) {
    const body = action === "run_skill" ? m[2].replace(/^skill /, "") : m[2];
    if (m[1] === "host") return `（直接在你的 Mac 上跑）${body}`;
    if (m[1] === "cloud") return `（在云端机器上）${body}`;
    return m[1] === "main" ? body : `（在复制出来的那台上，编号 ${m[1]}）${body}`;
  }
  return s;
}

export const approvalReason = (reason: unknown) =>
  /^当前审批等级 ask：/.test(String(reason ?? ""))
    ? "审批等级是「动手前都先问你」。"
    : String(reason ?? "").replace(/（批过一次后[^）]*）$/, "");

const PLACE_LABEL: Record<string, string> = {
  sandbox: "沙箱（它那边的电脑）",
  host: "本地电脑（直接在你的 Mac 上）",
  cloud: "云端",
};
/** 审批卡、批准清单上的「在哪跑」；空 = 写你的文件、发消息这类，不是在哪台电脑上跑命令 */
export const placeLabel = (place?: string | null) =>
  place ? (PLACE_LABEL[place] ?? place) : "不在电脑上跑命令，由助手后台直接办";

/* ---------------------------------------------------------------- 设置页 */

export const PACE_TIER: Record<string, string> = {
  busy: "忙时",
  parked: "等你批准时",
  idle: "空闲时",
};

export function wakeReason(r?: string | null): string {
  if (!r) return "—";
  if (r.startsWith("run_routine_now:")) return "有定时任务要立即运行";
  if (r.startsWith("routine_retry:")) return "定时任务失败，重新安排时间";
  return (
    {
      run_started: "有新消息要处理",
      child_spawned: "另开了一个任务",
      stop_subconversation: "叫停了一个任务",
      cell_woken: "VM 被唤醒",
      fork_registered: "复制了一台电脑",
      startup: "刚启动",
      wake: "有新活动",
    }[r] ?? r
  );
}

export function paceReason(r?: string | null): string {
  if (!r) return "—";
  return r
    .replace(/^有 (\d+) 个子对话在运行$/, "有 $1 个任务在进行")
    .replace(/^刚有活动（(.*)，(\d+)s 前，余温 (\d+)s）$/, (_, w, a, b) => `${a} 秒前刚有活动（${wakeReason(w)}），${b} 秒内仍算忙`)
    .replace(/^有 (\d+) 个线程挂在审批卡上等主人$/, "有 $1 条对话在等你批准")
    .replace(/^有 (\d+) 个线程停着等批准或答复$/, "有 $1 条对话停着，在等批准或等答复")
    .replace(/^无运行\/挂起的子对话，已 (\d+)s 无活动$/, "没有任务在进行，已经 $1 秒没有活动");
}

const ACTION_LABEL: Record<string, string> = {
  infer: "使用 AI 模型",
  safety: "做安全检查",
  verify_proof: "核对消息真伪",
  verify_ticket: "核对通行证",
  propose: "提交要发的消息",
  send: "发送消息",
  "human-decision": "记录你的决定",
  "call-sentinel": "冒用身份发请求",
  sandbox_exec: "运行命令",
  sandbox_skills: "查看技能",
  sandbox_skill_save: "保存技能",
  sandbox_skill_run: "使用技能",
  sandbox_files: "查看电脑里的文件",
  sandbox_journal: "查看运行记录",
  sandbox_sessions: "查看命令窗口",
  sandbox_processes: "查看正在运行的程序",
  sandbox_checkpoint_create: "给电脑留底",
  sandbox_checkpoint_list: "查看电脑的留底",
  sandbox_checkpoint_restore: "把电脑恢复到留底",
  sandbox_checkpoint_delete: "删除电脑的留底",
  home_checkpoint_create: "给你的文件留底",
  home_checkpoint_list: "查看文件的留底",
  home_checkpoint_restore: "把文件恢复到留底",
  home_checkpoint_delete: "删除文件的留底",
  vm_fork: "复制一台电脑",
  vm_fork_drop: "删除复制的电脑",
};
export const actionLabel = (a: string) => ACTION_LABEL[a] ?? a;

const WHO: Record<string, string> = {
  "main-agent": "主助手",
  runtime: "收件箱服务",
  sandbox: "VM 里的程序",
  user: "你",
  bob: "同伴助手 bob",
  alice: "同伴助手 alice",
};
export const whoLabel = (w: string) => WHO[w] ?? w;

export function auditVerdict(v: string): string {
  if (v === "ALLOW") return "放行";
  if (v === "approved") return "通过";
  if (v === "held") return "先扣下，等你决定";
  if (v === "human-approved") return "你批准了";
  if (v === "human-rejected") return "你拒绝了";
  if (v === "DENY-level-sealed") return "拦下：审批等级是一律拒绝";
  if (v === "DENY-level-ask-unapproved") return "拦下：还没经你批准";
  if (v === "DENY-no-or-spent-approval") return "拦下：没有有效的批准";
  if (v === "DENY-env") return "拦下：要用的电脑不存在";
  return v.startsWith("DENY") ? "拦下" : v;
}

/** compose 里的服务名 → 说法。没登记的原样显示 */
const SERVICE_LABEL: Record<string, string> = {
  authd: "钥匙保管",
  edge: "消息进出口",
  "egress-gate": "上网出口",
  fileserver: "文件服务",
  hostsvc: "本机服务",
  loginagent: "代登录服务",
  "peer-alice": "同伴助手 alice",
  "peer-bob": "同伴助手 bob",
  postgres: "数据库",
  "runtime-cell": "收件箱服务",
  sentinel: "权限检查",
  sandbox: "VM",
};
export const serviceLabel = (s: string) => SERVICE_LABEL[s] ?? s;
