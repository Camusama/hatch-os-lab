exec(open("/tmp/iso/t1.py").read().split("def plain")[0])
def expired():
    t=side(); run(t,ASK); until(lambda:cards(t)); i=q(t,"法国的首都是哪里？一个词回答"); time.sleep(7)
    try: decide(t)
    except urllib.error.HTTPError as e: log("过期后批准：",e.code,e.read().decode()[:110])
    log("卡还在",bool(cards(t)),snap(t)); decide(t,"reject"); log("过期后拒绝，对话接着走、排着的发出去",until(lambda:not snap(t) and not L.has_active_run(t))); log([m for m in msgs(t) if m[0]!="tool"][-3:])
def dispatch():
    t=side(False); run(t,"帮我另开一个任务，想三个猫的名字，做完把结果告诉我"); until(lambda:any(m[2]=="task_report" for m in msgs(t)),60); until(lambda:not L.has_active_run(t) and msgs(t)[-1][0]=="ai" and msgs(t)[-1][2] is None,30)
    for m in msgs(t): log("  派单",m)
def longer():
    t=side(); run(t,"在我电脑上运行：sleep 20; echo 好了; echo 坏了 >&2 。不要派任务，直接在这里跑，时限给够"); until(lambda:cards(t)); v=cards(t)[0]["value"]; log("时限写在卡上",v["timeout_s"],v["content"]); decide(t); until(lambda:not L.has_active_run(t),50); log([m for m in msgs(t) if m[0]=="tool"][-1])
ts=[threading.Thread(target=f) for f in (expired,dispatch,longer)]; [x.start() for x in ts]; [x.join() for x in ts]
