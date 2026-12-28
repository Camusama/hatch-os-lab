import json,urllib.request,urllib.error
def c(port,p,o=None,h={}):
    r=urllib.request.Request(f"http://127.0.0.1:{port}{p}",data=None if o is None else json.dumps(o).encode(),headers={"X-Admin-Token":"t",**h})
    try: return 200,json.loads(urllib.request.urlopen(r).read())
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read())
A=lambda p,o=None:c(8007,p,o)
def use(i,o):
    s,g=c(8001,"/request-use",{"entry_id":i,"origin":o,"op":"fill_login"}); return g
def red(g): return c(8001,"/redeem",{"use_token":g["use_token"],"session":g["session"]},{"X-Login-Agent-Token":"l"})
def ok(n,x): print("PASS" if x else "FAIL",n)
O,O2="https://a.example.com","https://b.example.com"
i=A("/admin/entries",{"label":"x","username":"user12@e.com","password":"p1","bound_origin":O})[1]["entry_id"]
blob=lambda:next(e for e in json.load(open("/secrets/entries.json")) if e["id"]==i)
b0=blob()
ok("label only",A("/admin/entries/update",{"entry_id":i,"label":"y"})[0]==200 and blob()["label"]=="y" and blob()["secret_blob"]==b0["secret_blob"])
g=use(i,O)
ok("origin change",A("/admin/entries/update",{"entry_id":i,"bound_origin":O2})[0]==200)
ok("DEK rotated",blob()["dek_wrapped"]!=b0["dek_wrapped"])
ok("old token dies on origin change",red(g)[1].get("error")=="denied_origin_mismatch")
ok("old origin refused",use(i,O).get("error")=="denied_origin_mismatch")
r=red(use(i,O2))[1]; ok("credential survives origin change",(r["username"],r["password"])==("user12@e.com","p1"))
A("/admin/entries/update",{"entry_id":i,"password":"p2"})
r=red(use(i,O2))[1]; ok("password overwritten, username kept",(r["username"],r["password"])==("user12@e.com","p2"))
ok("bad origin 400, unchanged",A("/admin/entries/update",{"entry_id":i,"bound_origin":"http://x"})[0]==400 and blob()["bound_origin"]==O2)
ok("empty field 400",A("/admin/entries/update",{"entry_id":i,"password":""})[0]==400)
ok("no change 400",A("/admin/entries/update",{"entry_id":i})[0]==400)
pl=[e for e in A("/admin/entries")[1]["entries"] if e["kind"]!="password"]
ok("builtin read-only",all(A("/admin/entries/"+op,{"entry_id":e["id"],"label":"z"})[0]==400 for e in pl for op in("update","delete")) and len(pl)==2)
g=use(i,O2)
ok("delete",A("/admin/entries/delete",{"entry_id":i})[1].get("deleted") is True)
ok("gone from disk",i not in open("/secrets/entries.json").read())
ok("old token dies on delete",red(g)==(403,{"error":"denied_revoked"}))
ok("request after delete",use(i,O2).get("error")=="denied_policy")
ok("delete twice 404",A("/admin/entries/delete",{"entry_id":i})[0]==404)
ok("no admin token 403",c(8007,"/admin/entries/delete",{"entry_id":i},{"X-Admin-Token":"no"})[0]==403)
a=A("/admin/audit")[1]; t=json.dumps(a)
ok("audit chain ok, tombstone, no secrets",a["chain_ok"] and "entry_deleted" in t and "p1" not in [x.get("reason") for x in a["audit"]] and "user12" not in t)
