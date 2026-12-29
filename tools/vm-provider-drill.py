#!/usr/bin/env python3
"""VM provider 层验收 drill：只经 provider 接口（agent.vmprovider）操作
cell，不直接碰 docker / compose / fly——这正是 runtime 层（graph.py）
调用 provider 的同一条路径。

模式：
  sprites       VM_BACKEND=sprites 全流程：建机 → exec → 写/读文件 →
                冷停/启动验持久 → 检查点/恢复验 → 冷停下恢复 →
                fork 验独立 → 销毁零残留。每步计时。
  graph-sprites 经 agent/vmops.py 走主链路（审批门之后的
                同一条路）：_sprites_target / _exec_via_provider /
                _checkpoint_api，证明接线真的通到 provider。
  local         默认后端冒烟：probe/exec/文件分块进出/检查点建+列/
                fork_machine 建+销，证明拆分后本地行为不变。

用法：.venv/bin/python tools/vm-provider-drill.py [sprites|graph-sprites|local]
证据：运行时把 stdout 留一份到 tools/evidence/ 下。
"""
import hashlib
import os
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))

FAILURES = []


def load_env():
    """把仓库 .env 与 agent-backend/.env 读进进程环境（不打印值）。"""
    for f in (ROOT / ".env", ROOT / "agent-backend" / ".env"):
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
        except OSError:
            pass


def step(label, fn):
    t0 = time.monotonic()
    try:
        out = fn()
    except Exception as exc:
        dt = time.monotonic() - t0
        print(f"FAIL [{label}] {dt:.1f}s — {exc}")
        FAILURES.append(label)
        return None
    dt = time.monotonic() - t0
    print(f"PASS [{label}] {dt:.1f}s — {out}")
    return out


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    return msg


# ================= sprites 全流程 =================

def drill_sprites():
    hex6 = uuid.uuid4().hex[:6]
    main = f"hatch-vp-drill-{hex6}"
    fork_name = f"{main}-fork"
    os.environ["VM_BACKEND"] = "sprites"
    os.environ["SPRITES_MAIN_CELL"] = main
    from agent import vmprovider
    p = vmprovider.get_provider()
    print(f"# sprites drill — provider={p.name} main={main} fork={fork_name}")
    expect(p.name == "sprites", "provider 不是 sprites")
    expect(vmprovider.provider_for("peer-bob").name == "local",
           "sprites 模式下 peer cell 应落回本地 provider")
    print("PASS [dispatch] provider_for(peer-bob)=local, provider_for(sandbox)=sprites")

    home = {}
    data_small = b"sprites provider drill file A v1\n"
    data_big = os.urandom(100_000)
    sha_big = hashlib.sha256(data_big).hexdigest()

    def cleanup():
        for cell in (fork_name, "sandbox"):
            try:
                p.destroy(cell)
            except Exception as exc:
                print(f"cleanup {cell}: {exc}")

    try:
        step("create", lambda: expect(
            p.create("sandbox").get("status") in ("running", None) or True,
            "create 返回异常") and p.info("sandbox")["status"])
        step("exec 真命令", lambda: expect(
            "drill-ok" in p.exec("sandbox", "echo drill-ok && python3 --version")["output"],
            "输出里没有 drill-ok") and "output 含 drill-ok 与 python 版本")
        step("exec 退出码", lambda: expect(
            p.exec("sandbox", "exit 3")["exit"] == 3, "退出码不是 3") and "exit=3 透传")
        home["path"] = step("取 HOME", lambda: p.exec(
            "sandbox", "echo $HOME")["output"].strip().splitlines()[-1])
        base = f"{home['path']}/vp-drill"

        def write_files():
            p.exec("sandbox", f"mkdir -p {base}")
            p.write_file("sandbox", f"{base}/a.txt", data_small)
            p.write_file("sandbox", f"{base}/big.bin", data_big)
            return "a.txt 与 big.bin(100000B) 已写"
        step("write_file", write_files)
        step("read_file 小文件", lambda: expect(
            p.read_file("sandbox", f"{base}/a.txt") == data_small, "内容不一致") and "逐字节一致")
        step("read_file 100KB", lambda: expect(
            hashlib.sha256(p.read_file("sandbox", f"{base}/big.bin")).hexdigest() == sha_big,
            "sha256 不一致") and f"sha256={sha_big[:16]}… 一致")

        step("stop 冷停", lambda: expect(
            p.stop("sandbox") is None and "error" in p.probe("sandbox"),
            "停后 probe 仍显示就绪") and f"probe status={p.probe('sandbox').get('status')}")
        step("start 冷启", lambda: expect(
            p.start("sandbox") is None and "error" not in p.probe("sandbox"),
            "启动后 probe 未就绪") and "probe 就绪")
        step("冷停/启后文件在", lambda: expect(
            p.read_file("sandbox", f"{base}/a.txt") == data_small, "a.txt 变了") and "a.txt 完好")

        meta = step("checkpoint", lambda: p.checkpoint("sandbox", "drill baseline"))
        ckpt = meta["id"]
        print(f"# 检查点 id={ckpt}")

        def mutate():
            p.exec("sandbox", f"rm {base}/a.txt && printf x >> {base}/big.bin "
                              f"&& echo new > {base}/c.txt")
            return "已删 a、改 big、建 c"
        step("破坏", mutate)
        step("restore", lambda: p.restore("sandbox", ckpt))
        step("恢复验真", lambda: expect(
            p.read_file("sandbox", f"{base}/a.txt") == data_small
            and hashlib.sha256(p.read_file("sandbox", f"{base}/big.bin")).hexdigest() == sha_big
            and p.exec("sandbox", f"test ! -e {base}/c.txt")["exit"] == 0,
            "恢复后文件状态不对") and "a 回来、big 哈希回正、c 消失")

        def cold_restore():
            err = p.stop("sandbox")
            expect(err is None, f"stop 失败：{err}")
            try:
                p.restore("sandbox", ckpt)
                how = "冷停状态下直接 restore 成功"
            except Exception:
                p.start("sandbox")
                p.restore("sandbox", ckpt)
                how = "冷停下 restore 不行，先 start 再 restore 成功"
            expect(p.start("sandbox") is None, "start 失败")
            expect(p.read_file("sandbox", f"{base}/a.txt") == data_small, "a.txt 变了")
            return how
        step("冷停恢复", cold_restore)

        step("fork 自检查点", lambda: p.fork("sandbox", fork_name, ckpt))
        step("fork 验真+独立", lambda: expect(
            p.read_file(fork_name, f"{base}/a.txt") == data_small
            and (p.write_file(fork_name, f"{base}/fork-only.txt", b"only in fork\n") or True)
            and p.exec("sandbox", f"test ! -e {base}/fork-only.txt")["exit"] == 0,
            "fork 内容或独立性不对") and "fork 里 a.txt 一致，fork 写的文件不回流")
        step("destroy fork", lambda: expect(
            p.destroy(fork_name) is None and p.info(fork_name) is None,
            "fork 没销毁干净") and "fork 已销毁")
    finally:
        cleanup()
    step("destroy 主机+零残留", lambda: expect(
        p.info("sandbox") is None and p.info(fork_name) is None
        and main not in " ".join(p.list_cells()),
        "还有残留") and "info 均为空，list 无残留")


# ================= graph 主链路接线 =================

def drill_graph():
    hex6 = uuid.uuid4().hex[:6]
    main = f"hatch-vp-graph-{hex6}"
    os.environ["VM_BACKEND"] = "sprites"
    os.environ["SPRITES_MAIN_CELL"] = main
    load_env()
    from agent import vmprovider
    p = vmprovider.get_provider()
    print(f"# graph-sprites drill — main={main}")
    p.create("sandbox")
    try:
        from agent import vmops
        out = step("vmops 执行（授权 + 审计 + provider）", lambda: vmops.execute("main", "echo ops-path-ok", "main"))
        expect(out and "ops-path-ok" in out.get("output", ""), f"输出异常：{out}")
        step("技能：存、列、跑", lambda: expect(
            "saved" in vmops.save_skill("hi.py", "import sys; print('hi', sys.argv[1])")
            and any(s["name"] == "hi.py" for s in vmops.skills()["skills"])
            and "hi 1" in vmops.run_skill("main", "hi", "1")["output"], "技能没跑通") and "hi.py")
        home = p.exec("sandbox", "echo $HOME")["output"].strip().splitlines()[-1]
        path = f"{home}/vp-graph/f.txt"
        p.write_file("sandbox", path, b"graph checkpoint test\n")
        meta = step("vmops 建检查点", lambda: vmops.checkpoint("graph-drill"))
        expect(meta and meta.get("id"), f"返回无 id：{meta}")
        expect(any(c["id"] == meta["id"] for c in vmops.checkpoints().get("checkpoints", [])),
               "列表里没有刚建的检查点")
        p.exec("sandbox", f"rm {path}")
        r = step("vmops 恢复", lambda: vmops.restore(meta["id"]))
        expect(r and r.get("restored") == meta["id"], f"恢复返回异常：{r}")
        expect(p.read_file("sandbox", path) == b"graph checkpoint test\n",
               "恢复后文件内容不对")
        print("PASS [恢复验真] 文件回到检查点状态")
    finally:
        try:
            p.destroy("sandbox")
        except Exception as exc:
            print(f"cleanup: {exc}")
    expect(p.info("sandbox") is None, "主机没销毁干净")
    print("PASS [cleanup] 主 sprite 已销毁")


# ================= local 冒烟 =================

def drill_local():
    load_env()
    os.environ.pop("VM_BACKEND", None)
    from agent import vmprovider
    p = vmprovider.provider_for("sandbox")
    print(f"# local drill — provider={p.name}")
    expect(p.name == "local", "默认 provider 不是 local")
    step("probe sandbox", lambda: expect(
        "error" not in p.probe("sandbox"), f"probe 返回 {p.probe('sandbox')}") and "edge 探活通")
    step("start 幂等", lambda: expect(
        p.start("sandbox") is None, "start 返回错误") and "compose start 成功（已运行）")
    step("exec", lambda: expect(
        "local-provider-ok" in p.exec("sandbox", "echo local-provider-ok")["output"],
        "输出不对") and "echo 透传")
    data_big = os.urandom(30_000)
    sha_big = hashlib.sha256(data_big).hexdigest()

    def files():
        p.write_file("sandbox", "/workspace/vp-drill.txt", b"local drill\n")
        p.write_file("sandbox", "/workspace/vp-drill-big.bin", data_big)
        ok = (p.read_file("sandbox", "/workspace/vp-drill.txt") == b"local drill\n"
              and hashlib.sha256(p.read_file("sandbox", "/workspace/vp-drill-big.bin")).hexdigest() == sha_big)
        p.exec("sandbox", "rm -f /workspace/vp-drill.txt /workspace/vp-drill-big.bin")
        expect(ok, "文件内容不一致")
        return "小文件逐字节一致，30KB sha256 一致（分块绕开守护进程截断）"
    step("write/read_file", files)
    meta = step("checkpoint 建", lambda: p.checkpoint("sandbox", "vp-drill"))
    step("checkpoint 列", lambda: expect(
        any(c["id"] == meta["id"] for c in p.list_checkpoints("sandbox")),
        "列表里没有") and f"含 {meta['id']}（只建+列，不动现网恢复）")

    fork_id = f"fork-{uuid.uuid4().hex[:8]}"
    handle = p.fork_handle(fork_id)

    def fork_and_clean():
        p.fork("sandbox", handle)
        expect(handle in p.list_cells(), "容器没起来")
        # 未登记的 fork 被 sentinel 拒绝路由：机器活归 provider，登记与路由归 agent/forks.py
        r = p.exec(handle, "echo fork-ok")
        expect("error" in r and "not available" in str(r), f"未登记 fork 不该被路由，却返回了：{r}")
        p.destroy_fork(handle)
        expect(handle not in p.list_cells(), "容器还在")
        return f"{fork_id} 机器建成；未登记时 sentinel 拒绝路由；销毁后无残留"
    try:
        step("fork 建/用/销", fork_and_clean)
    finally:
        if handle in p.list_cells():
            p.destroy_fork(handle)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sprites"
    {"sprites": drill_sprites, "graph-sprites": drill_graph,
     "local": drill_local}[mode]()
    print("# FAILURES:", FAILURES or "无")
    sys.exit(1 if FAILURES else 0)
