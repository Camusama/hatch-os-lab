"""在 VM 里动手的工具：跑命令、脚本型技能、存档与回滚。"""
import json
import time
from typing import Annotated

from langchain_core.tools import InjectedToolArg, InjectedToolCallId, tool

from agent.common import runctx
from agent.compute import cells, computes, forks, live, vmops
from agent.policy import approval
from agent.tools import spec
from integrations.r2 import files_client, home_client

# 在哪台机器上做由 pin 定死，不给模型填
Where = Annotated[str, InjectedToolArg]
# 这次调用的编号，框架填；停止、边跑边看都靠它找到这条命令
CallId = Annotated[str, InjectedToolCallId]


def _record_use(env: str, op: str, detail: str) -> None:
    """真的跑过之后：刷新活动时间；主 VM 的动作另记一笔给「架构状态」。"""
    if env == "main":
        cells.touch(cells.VM)
        runctx.record_touch("vm", op, detail)
    elif env in computes.LABEL:
        runctx.record_touch(env, op, detail)
    elif env.startswith("fork-"):
        cells.touch(env)


def _own_window(session: str) -> str:
    """命令窗口按对话分开：别的对话一条慢命令，不会让这条对话碰上「窗口正忙」，cwd 和变量也不会串。"""
    return f"{session}@{runctx.thread_id()[-8:]}"


def _said(r: dict) -> str:
    """命令说了什么：两路分开给，分得清报错和正常输出。没分开的后端给合在一起的那份。"""
    if not r.get("stderr"):
        return r.get("output", "")
    out = r.get("stdout", "")
    return out + ("\n" if out and not out.endswith("\n") else "") + "[错误输出]\n" + r["stderr"]


def _exec_error(r: dict) -> str:
    """沙箱回了 error 又带着已有输出（超时、会话忙）时，把原因写进结果，别只剩 exit=None。机器断过的，连同怎么接着做一起说。"""
    return (f"\n[没有正常跑完：{r['error']}]" if r.get("error") else "") + _recovery(r)


def _recovery(r: dict) -> str:
    return f"\n{r['recovery']}" if r.get("recovery") else ""


@tool
@spec.declare("write",
              content=lambda command, env, timeout, **_: approval.action_content(
                  "sandbox_exec", {"cmd": command, "timeout": timeout}, env or "main"),
              pin=computes.pin_env)
def sandbox_exec(command: str, session: str = "main", env: str = "main", timeout: int = 15,
                 call_id: CallId = "", **_extra) -> str:
    """执行一条 shell 命令。在哪跑由这条对话现在的算力端决定，结果末尾的 env 写明是哪一端。哪一端都从 /workspace 开始，
    都是隔离的机器，碰不到密钥，也看不见用户的家目录（备忘、记忆那些）：
    microvm = E2B（默认）：机器随时会换，~ 整个是持久的：/workspace 就是 ~/workspace，装在 ~ 里的工具、登录文件换了机器都在；
      pip install、npm install -g 默认就装进 ~，用 apt 装到系统里的会随机器没；
    cloud = Sprites 云端机器（hostname 答 hatch-sbx- 开头的名字，就是它）：文件和装过的软件都在它自己的盘上，睡了醒了都在；
    hatch_cloud = HatchOS（Sprites）：整套 HatchOS 装在另一台 Sprites 里，命令在它里面的沙箱跑，文件在那台机器的盘上；
    main = HatchOS VM：本机的虚拟机，~ 和 E2B 一样整个是持久的。换端用 switch_compute。
    timeout 是最多跑几秒，默认 15，最长 120；估计要跑更久才加大，要用户批准的会写在卡上。
    session 只对 HatchOS VM 和 HatchOS（Sprites）有意义：同一 session 里 cwd、环境变量跨调用保留；另外两端每条命令独立，都不保留。
    结果里 [错误输出] 后面的是标准错误，前面的是标准输出；太长会截断，要看全就存成文件分段看。
    env 不用填；只有要在 fork_sandbox 建的独立沙箱里跑时才填 fork-<id>。"""
    env = env or "main"
    asleep = forks.awake(env)
    if asleep:
        return asleep
    r = vmops.execute(env, command, _own_window(session), timeout, **live.of_this_call(call_id))
    if "error" in r and "output" not in r:
        return f"执行失败：{r['error']}{_recovery(r)}"
    _record_use(env, "exec", command)
    return (f"$ {command}\n{_said(r)}{_exec_error(r)}"
            f"\n[exit={r.get('exit')} · {r.get('ms', '?')}ms · session={session} · env={env}]")


@tool
@spec.declare("write", content=lambda name, content, env, **_: vmops.content_of(
    "sandbox_skill_save", {"name": name, "content": content}, env), pin=computes.pin_env)
def save_skill(name: str, content: str, env: Where = "main") -> str:
    """把一个脚本存进技能库（持久存储），以后用 run_skill 在沙箱里跑。
    name 带扩展名：.py 用 python3 跑，其余按 shell 脚本跑。"""
    asleep = forks.awake(env)
    if asleep:
        return asleep
    r = vmops.save_skill(name, content, env)
    if "saved" not in r:
        return f"保存失败：{r}"
    stem = name.rsplit(".", 1)[0]
    ts = time.strftime("%Y%m%d-%H%M%S")
    home_client.archive(f"skills/{stem}/revisions/{ts}-{name}", content)
    home_client.archive(f"skills/{stem}/current", content)
    return f"技能已保存：{r}（家目录存档 skills/{stem}/，含修订 {ts}）"


def _skill_args(skill_args: str, extra: dict) -> str:
    if not skill_args and isinstance(extra.get("v__args"), list):  # 兼容旧调用
        return " ".join(str(x) for x in extra["v__args"])
    return skill_args


@tool
@spec.declare("write", content=lambda name, skill_args, env, **kw: approval.action_content(
    "sandbox_skill_run", {"name": name, "args": _skill_args(skill_args, kw)}, env or "main"),
              pin=computes.pin_env)
def run_skill(name: str, skill_args: str = "", env: str = "main", call_id: CallId = "", **_extra) -> str:
    """在沙箱里运行技能库中的一个技能，skill_args 是传给技能脚本的命令行参数字符串（参数名不能叫 args：LangChain 会把它改名成 v__args 导致参数丢失）。
    env 选在哪个沙箱里跑：main 是主沙箱，fork-<id> 是 fork_sandbox 建的独立沙箱
    （它有自己的一份技能库，是 fork 那一刻的副本）。"""
    skill_args = _skill_args(skill_args, _extra)
    env = env or "main"
    asleep = forks.awake(env)
    if asleep:
        return asleep
    r = vmops.run_skill(env, name, skill_args, **live.of_this_call(call_id))
    if "error" in r and "output" not in r:
        return f"运行失败：{r['error']}{_recovery(r)}"
    _record_use(env, "skill", f"{name} {skill_args}".strip())
    return (f"$ skill {name} {skill_args}\n{_said(r)}{_exec_error(r)}"
            f"\n[exit={r.get('exit')} · {r.get('ms', '?')}ms · env={env}]")


@tool
@spec.declare("read", pin=computes.pin_env)
def list_skills(env: Where = "main") -> str:
    """列出技能库里已保存的脚本型技能（<名>.py），要用 run_skill 才跑得起来。
    技能库在机器里，看一眼也会叫醒它。
    找技能先用 list_home_skills，那里没有对得上的、又确实要跑脚本时才用这个。"""
    asleep = forks.awake(env)
    if asleep:
        return asleep
    d = vmops.skills(env)
    if "error" in d:
        return f"列技能失败：{d['error']}"
    found = [f"{s['name']}（{s['bytes']}B）" for s in d.get("skills", [])]
    return "技能库：" + "，".join(found) if found else "技能库是空的"


CHECKPOINT_TARGETS = ("sandbox", "home")


def _pin_target(target: str, **_) -> dict | str:
    """家目录的存档与算力端无关；sandbox 指这条对话用的那台机器（按这条对话选的那一端）。"""
    return computes.pin_env() if target == "sandbox" else {}


def _home_checkpoints(do, *args) -> dict:
    """家目录的存档归文件服务管，列和建直接找它，装沙箱的 VM 睡着也能做，不叫醒它。"""
    try:
        r = do(*args)
        return {"checkpoints": r} if isinstance(r, list) else r
    except files_client.FilesError as exc:
        return {"error": str(exc)}


def _awake_then(env: str, fn, *args) -> dict:
    asleep = forks.awake(env)
    return {"error": asleep} if asleep else fn(*args, env)


@tool
@spec.declare("additive", content=lambda target, name, **_: f"{target} 建存档 {name}".strip(), pin=_pin_target)
def create_checkpoint(target: str, name: str = "", env: Where = "main") -> str:
    """给一个环境建检查点（存档），以后可用 restore_checkpoint 回到这个时间点。
    target=sandbox：这条对话用的那台机器（E2B 和 HatchOS VM 是整个 ~，Sprites 是整块盘连软件）；target=home：家目录。
    只存文件，不存运行中的进程。name 是可选的说明。做有风险的改动（删文件、批量改、升级或卸载包）前先建一个。"""
    if target not in CHECKPOINT_TARGETS:
        return "target 只能是 sandbox 或 home。"
    r = _awake_then(env, vmops.checkpoint, name) if target == "sandbox" else _home_checkpoints(files_client.home.checkpoint, name)
    if "error" in r:
        return f"建检查点失败：{r['error']}"
    return "检查点已建：" + json.dumps(r, ensure_ascii=False)


@tool
@spec.declare("read")
def list_checkpoints(target: str = "") -> str:
    """列出已有的检查点。target 填 sandbox 或 home，留空则两个都列。"""
    if target and target not in CHECKPOINT_TARGETS:
        return "target 只能是 sandbox 或 home，或留空。"
    out = []
    for t in ([target] if target else CHECKPOINT_TARGETS):
        blocked = _pin_target(t)
        if isinstance(blocked, str):
            out.append(blocked)
            continue
        r = _awake_then(blocked.get("env", "main"), vmops.checkpoints) if t == "sandbox" else _home_checkpoints(files_client.home.checkpoints)
        if "error" in r:
            out.append(f"{t}：列检查点失败：{r['error']}")
        elif not r["checkpoints"]:
            out.append(f"{t}：没有检查点")
        else:
            out.append(f"{t}：\n" + "\n".join(
                json.dumps(c, ensure_ascii=False) for c in r["checkpoints"]))
    return "\n".join(out)


@tool
@spec.declare("write", content=lambda target, checkpoint_id, env, **_: vmops.content_of(
                  f"{target}_checkpoint_restore", {"checkpoint_id": checkpoint_id}, env),
              precheck=lambda target, **_: None if target in CHECKPOINT_TARGETS
              else "target 只能是 sandbox 或 home。", pin=_pin_target)
def restore_checkpoint(target: str, checkpoint_id: str, env: Where = "main") -> str:
    """把一个环境恢复到某个检查点。破坏性操作：检查点之后的改动全部丢失；
    target=sandbox 时沙箱里所有会话和进程也会被停掉。只在用户明确要求回滚时用；
    唯一的例外：你自己刚搞砸了、而且动手前刚留过底，可以退回那一份，再照实告诉用户退回了什么。
        checkpoint_id 从 list_checkpoints 取。另一个环境不受影响。"""
    r = (_awake_then(env, vmops.restore, checkpoint_id) if target == "sandbox" else
         vmops.restore_home(checkpoint_id))
    if "error" in r:
        return f"恢复失败：{r['error']}"
    return f"{target} 已恢复到检查点 {r['restored']}。"
