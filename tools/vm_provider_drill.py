#!/usr/bin/env python3
"""VM provider 层验收：只经 provider 接口（agent.vmprovider）操作 cell，
不直接碰 docker / compose / 云端接口——与上层（agent/vmops.py）调用 provider 的是同一条路径。

模式：
  sprites       VM_BACKEND=sprites 全流程：建机 → exec → 写/读文件 →
                停机/启动验持久 → 检查点/恢复验 → 停机下恢复 →
                fork 验独立 → 销毁零残留。每步计时。会产生云费用。要先在 agent-backend/.env 填 SPRITES_TOKEN。
  graph-sprites 经 agent/vmops.py 走主链路（授权 → 审计 → provider）：
                执行、技能、建检查点、恢复，证明接线真的通到 provider。
  local         默认后端冒烟：probe/exec/文件分块进出/检查点建+列/
                fork 建+销，证明本地行为不变。

用法：agent-backend/.venv/bin/python tools/vm_provider_drill.py [sprites|graph-sprites|local]
证据：运行时把 stdout 留一份到 tools/evidence/ 下。退出码 0 = 每一步都过。
"""
import hashlib
import os
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))

MAIN = "sandbox"   # provider 眼里主沙箱的 cell 名
SMALL = b"sprites provider drill file A v1\n"
FAILURES = []


def load_env():
    """把仓库 .env 与 agent-backend/.env 读进进程环境（不打印值，环境里已有的不覆盖）。"""
    from dotenv import load_dotenv
    for f in (ROOT / ".env", ROOT / "agent-backend" / ".env"):
        load_dotenv(f)


def step(label, check, *args):
    """跑一步并计时。check 返回一句说明 = 过，抛异常 = 不过（记下来，接着跑后面的）。"""
    started = time.monotonic()
    try:
        result = check(*args)
    except Exception as exc:
        print(f"FAIL [{label}] {time.monotonic() - started:.1f}s — {exc}")
        FAILURES.append(label)
        return None
    print(f"PASS [{label}] {time.monotonic() - started:.1f}s — {result}")
    return result


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def home_of(p):
    return p.exec(MAIN, "echo $HOME")["output"].strip().splitlines()[-1]


def destroy_quietly(p, *cells):
    for cell in cells:
        try:
            p.destroy(cell)
        except Exception as exc:
            print(f"cleanup {cell}: {exc}")


def use_sprites(purpose):
    """切到 sprites 后端，主沙箱用一个随机名字。返回 (provider, 主机名)。"""
    main = f"hatch-vp-{purpose}-{uuid.uuid4().hex[:6]}"
    os.environ["VM_BACKEND"] = "sprites"
    os.environ["SPRITES_MAIN_CELL"] = main
    from agent import vmprovider
    return vmprovider.get_provider(), main


# ================= sprites 全流程 =================

def drill_sprites():
    p, main = use_sprites("drill")
    fork = f"{main}-fork"
    print(f"# sprites drill — provider={p.name} main={main} fork={fork}")
    check_dispatch(p)
    big = os.urandom(100_000)
    try:
        step("create", create_main, p)
        step("exec 真命令", exec_runs, p)
        step("exec 退出码", exec_passes_exit_code, p)
        base = f"{step('取 HOME', home_of, p)}/vp-drill"
        step("write_file", write_files, p, base, big)
        step("read_file 小文件", small_file_intact, p, base)
        step("read_file 100KB", big_file_intact, p, base, big)
        step("时限到了真停", timeout_kills, p)
        step("出网规则", egress_enforced, p)
        step("stop 停机", stop_main, p)
        step("start 开机", start_main, p)
        step("停机/开机后文件在", small_file_intact, p, base)
        step("装一个包、写一个文件", install_and_write, p)
        step("闲置自己停、来命令自己醒", idle_stop_and_wake, p)
        step("睡过之后包和文件都还在", package_and_file_survive, p)

        checkpoint = step("checkpoint", p.checkpoint, MAIN, "drill baseline")["id"]
        print(f"# 检查点 id={checkpoint}")
        step("破坏", damage_files, p, base)
        step("restore", p.restore, MAIN, checkpoint)
        step("恢复验真", files_restored, p, base, big)
        step("停机恢复", restore_while_stopped, p, base, checkpoint)

        step("fork 自检查点", p.fork, MAIN, fork, checkpoint)
        step("fork 验真+独立", fork_is_independent, p, fork, base)
        step("destroy fork", destroy_fork, p, fork)
    finally:
        destroy_quietly(p, fork, MAIN)
    step("destroy 主机+零残留", nothing_left, p, main, fork)


def check_dispatch(p):
    from agent import vmprovider
    expect(p.name == "sprites", "provider 不是 sprites")
    expect(vmprovider.provider_for("peer-bob").name == "local",
           "sprites 模式下 peer cell 应落回本地 provider")
    print("PASS [dispatch] provider_for(peer-bob)=local, provider_for(sandbox)=sprites")


def create_main(p):
    p.create(MAIN)
    return p.info(MAIN)["status"]


def exec_runs(p):
    expect("drill-ok" in p.exec(MAIN, "echo drill-ok && python3 --version")["output"], "输出里没有 drill-ok")
    return "output 含 drill-ok 与 python 版本"


def exec_passes_exit_code(p):
    expect(p.exec(MAIN, "exit 3")["exit"] == 3, "退出码不是 3")
    return "exit=3 透传"


def write_files(p, base, big):
    p.exec(MAIN, f"mkdir -p {base}")
    p.write_file(MAIN, f"{base}/a.txt", SMALL)
    p.write_file(MAIN, f"{base}/big.bin", big)
    return f"a.txt 与 big.bin({len(big)}B) 已写"


def small_file_intact(p, base):
    expect(p.read_file(MAIN, f"{base}/a.txt") == SMALL, "a.txt 变了")
    return "a.txt 逐字节一致"


def big_file_intact(p, base, big):
    expect(sha256(p.read_file(MAIN, f"{base}/big.bin")) == sha256(big), "sha256 不一致")
    return f"sha256={sha256(big)[:16]}… 一致"


def stop_main(p):
    expect(p.stop(MAIN) is None and p.state(MAIN) == "sleeping", "停后仍显示运行中")
    return f"平台状态={p.probe(MAIN).get('status')}"


def start_main(p):
    expect(p.start(MAIN) is None and p.state(MAIN) == "running", "启动后没有在运行")
    return "运行中"


def idle_stop_and_wake(p):
    """什么都不做，等平台自己停；再来一条命令，看它自己醒。"""
    p.exec(MAIN, "nohup sleep 3000 >/dev/null 2>&1 & echo $! > /workspace/pid")
    t0 = time.monotonic()
    while p.state(MAIN) != "sleeping":
        expect(time.monotonic() - t0 < 180, f"180 秒还没停，状态 {p.state(MAIN)}")
        time.sleep(5)
    slept = time.monotonic() - t0
    status, t1 = p.probe(MAIN).get("status"), time.monotonic()
    alive = p.exec(MAIN, "kill -0 $(cat /workspace/pid) 2>/dev/null && echo alive || echo gone")["stdout"].strip()
    return f"闲置 {slept:.0f} 秒后停（{status}），下一条命令 {time.monotonic() - t1:.1f} 秒出结果，停之前的后台进程：{alive}"


def install_and_write(p):
    r = p.exec(MAIN, "python3 -m venv /workspace/venv && /workspace/venv/bin/pip install -q cowsay==6.1 "
                     "&& echo 'home is here' > /workspace/note.txt", timeout=120)
    expect(r["exit"] == 0, f"没装上：{r}")
    return "cowsay 6.1 与 note.txt"


def package_and_file_survive(p):
    r = p.exec(MAIN, "/workspace/venv/bin/python -c 'import cowsay, importlib.metadata as m; print(m.version(\"cowsay\"))'; cat /workspace/note.txt")
    expect(r["stdout"].split("\n")[:2] == ["6.1", "home is here"], f"不在了：{r}")
    return "包能导入，文件内容没变"


def timeout_kills(p):
    r = p.exec(MAIN, "echo part; sleep 20; touch /workspace/late", timeout=3)
    expect(r["timed_out"] and r["stdout"] == "part\n", f"没按时限停：{r}")
    time.sleep(20)
    expect(p.exec(MAIN, "test ! -e /workspace/late")["exit"] == 0, "命令没有真的停掉")
    return "3 秒停掉，后半截没有跑"


def egress_enforced(p):
    r = p.exec(MAIN, "curl -sS -m 10 -o /dev/null -w '%{http_code}\\n' https://pypi.org/; "
                     "curl -sS -m 10 https://example.org/ >/dev/null 2>&1 && echo open || echo blocked; "
                     "timeout 8 bash -c '</dev/tcp/1.1.1.1/22' 2>/dev/null && echo open || echo blocked", timeout=60)
    expect(r["stdout"].split() == ["200", "blocked", "blocked"], f"出网规则不对：{r}")
    return "白名单里的通，白名单外的域名和直连 IP 都不通"


def damage_files(p, base):
    p.exec(MAIN, f"rm {base}/a.txt && printf x >> {base}/big.bin && echo new > {base}/c.txt")
    return "已删 a、改 big、建 c"


def files_restored(p, base, big):
    small_file_intact(p, base)
    big_file_intact(p, base, big)
    expect(p.exec(MAIN, f"test ! -e {base}/c.txt")["exit"] == 0, "c.txt 还在")
    return "a 回来、big 哈希回正、c 消失"


def restore_while_stopped(p, base, checkpoint):
    err = p.stop(MAIN)
    expect(err is None, f"stop 失败：{err}")
    try:
        p.restore(MAIN, checkpoint)
        how = "停机状态下直接 restore 成功"
    except Exception:
        p.start(MAIN)
        p.restore(MAIN, checkpoint)
        how = "停机下 restore 不行，先 start 再 restore 成功"
    expect(p.start(MAIN) is None, "start 失败")
    small_file_intact(p, base)
    return how


def fork_is_independent(p, fork, base):
    expect(p.read_file(fork, f"{base}/a.txt") == SMALL, "fork 里 a.txt 不对")
    p.write_file(fork, f"{base}/fork-only.txt", b"only in fork\n")
    expect(p.exec(MAIN, f"test ! -e {base}/fork-only.txt")["exit"] == 0, "fork 写的文件回流到了主机")
    return "fork 里 a.txt 一致，fork 写的文件不回流"


def destroy_fork(p, fork):
    expect(p.destroy(fork) is None and p.info(fork) is None, "fork 没销毁干净")
    return "fork 已销毁"


def nothing_left(p, main, fork):
    expect(p.info(MAIN) is None and p.info(fork) is None
           and main not in " ".join(p.list_cells()), "还有残留")
    return "info 均为空，list 无残留"


# ================= vmops 主链路接线 =================

def drill_vmops():
    load_env()
    p, main = use_sprites("graph")
    from agent import vmops
    print(f"# graph-sprites drill — main={main}")
    p.create(MAIN)
    try:
        step("vmops 执行（授权 + 审计 + provider）", vmops_execute, vmops)
        step("技能：存、列、跑", vmops_skills, vmops)
        path = f"{home_of(p)}/vp-graph/f.txt"
        content = b"graph checkpoint test\n"
        p.write_file(MAIN, path, content)
        checkpoint = step("vmops 建检查点", vmops_checkpoint, vmops)
        expect(checkpoint, "没建成检查点，后面测不了")
        p.exec(MAIN, f"rm {path}")
        step("vmops 恢复", vmops_restore, vmops, checkpoint)
        expect(p.read_file(MAIN, path) == content, "恢复后文件内容不对")
        print("PASS [恢复验真] 文件回到检查点状态")
    finally:
        destroy_quietly(p, MAIN)
    expect(p.info(MAIN) is None, "主机没销毁干净")
    print("PASS [cleanup] 主 sprite 已销毁")


def vmops_execute(vmops):
    result = vmops.execute(env="main", cmd="echo ops-path-ok", session="main")
    expect("ops-path-ok" in result.get("output", ""), f"输出异常：{result}")
    return result


def vmops_skills(vmops):
    expect("saved" in vmops.save_skill("hi.py", "import sys; print('hi', sys.argv[1])"), "技能没存上")
    expect(any(s["name"] == "hi.py" for s in vmops.skills()["skills"]), "技能没列出来")
    expect("hi 1" in vmops.run_skill("main", "hi", "1")["output"], "技能没跑通")
    return "hi.py"


def vmops_checkpoint(vmops):
    made = vmops.checkpoint("graph-drill")
    expect(made.get("id"), f"返回无 id：{made}")
    expect(any(c["id"] == made["id"] for c in vmops.checkpoints().get("checkpoints", [])),
           "列表里没有刚建的检查点")
    return made["id"]


def vmops_restore(vmops, checkpoint):
    result = vmops.restore(checkpoint)
    expect(result.get("restored") == checkpoint, f"恢复返回异常：{result}")
    return result


# ================= local 冒烟 =================

def drill_local():
    load_env()
    os.environ.pop("VM_BACKEND", None)
    from agent import vmprovider
    p = vmprovider.provider_for(MAIN)
    print(f"# local drill — provider={p.name}")
    expect(p.name == "local", "默认 provider 不是 local")
    step("probe sandbox", local_probe, p)
    step("start 幂等", local_start, p)
    step("exec", local_exec, p)
    step("write/read_file", local_files, p)
    checkpoint = step("checkpoint 建", p.checkpoint, MAIN, "vp-drill")
    step("checkpoint 列", local_checkpoint_listed, p, checkpoint)

    fork_id = f"fork-{uuid.uuid4().hex[:8]}"
    handle = p.fork_handle(fork_id)
    try:
        step("fork 建/用/销", local_fork, p, fork_id, handle)
    finally:
        if handle in p.list_cells():
            p.destroy_fork(handle)


def local_probe(p):
    result = p.probe(MAIN)
    expect("error" not in result, f"probe 返回 {result}")
    return "edge 探活通"


def local_start(p):
    expect(p.start(MAIN) is None, "start 返回错误")
    return "compose start 成功（已运行）"


def local_exec(p):
    expect("local-provider-ok" in p.exec(MAIN, "echo local-provider-ok")["output"], "输出不对")
    return "echo 透传"


def local_files(p):
    small, big = b"local drill\n", os.urandom(30_000)
    p.write_file(MAIN, "/workspace/vp-drill.txt", small)
    p.write_file(MAIN, "/workspace/vp-drill-big.bin", big)
    intact = (p.read_file(MAIN, "/workspace/vp-drill.txt") == small
              and sha256(p.read_file(MAIN, "/workspace/vp-drill-big.bin")) == sha256(big))
    p.exec(MAIN, "rm -f /workspace/vp-drill.txt /workspace/vp-drill-big.bin")
    expect(intact, "文件内容不一致")
    return "小文件逐字节一致，30KB sha256 一致（分块绕开守护进程截断）"


def local_checkpoint_listed(p, checkpoint):
    expect(any(c["id"] == checkpoint["id"] for c in p.list_checkpoints(MAIN)), "列表里没有")
    return f"含 {checkpoint['id']}（只建+列，不动现网恢复）"


def local_fork(p, fork_id, handle):
    p.fork(MAIN, handle)
    expect(handle in p.list_cells(), "容器没起来")
    # 未登记的 fork 被 sentinel 拒绝路由：机器活归 provider，登记与路由归 agent/forks.py
    result = p.exec(handle, "echo fork-ok")
    expect("error" in result and "not available" in str(result), f"未登记 fork 不该被路由，却返回了：{result}")
    p.destroy_fork(handle)
    expect(handle not in p.list_cells(), "容器还在")
    return f"{fork_id} 机器建成；未登记时 sentinel 拒绝路由；销毁后无残留"


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sprites"
    {"sprites": drill_sprites, "graph-sprites": drill_vmops, "local": drill_local}[mode]()
    print("# FAILURES:", FAILURES or "无")
    sys.exit(1 if FAILURES else 0)
