"""LangGraph 自带线程库（threads / runs，不在 Supabase，RLS 管不到）的 UID 归属。

谁在请求由 auth.py 的中间件先判定；这里只把那个 UID 交给 LangGraph：建线程时写进
metadata.owner_uid，之后读、搜、改、删、跑、看检查点都只认同一 UID 的线程。
内部令牌没有 UID，按主人算，与 db/migrations/0004_owner_rls.sql 的 app_default_owner() 一致。
"""
import os

from langgraph_sdk import Auth

from agent import db

auth = Auth()


@auth.authenticate
async def identity(scope: dict) -> str:
    uid = db.current_uid.get() or os.environ.get("AUTH_OWNER_UID", "").strip()
    if not uid:
        raise Auth.exceptions.HTTPException(status_code=401, detail="auth_not_configured")
    return uid


@auth.on.threads
async def own_threads(ctx: Auth.types.AuthContext, value: dict):
    mine = {"owner_uid": ctx.user.identity}
    if ctx.action in ("create", "create_run", "update"):
        # 必须就地改：LangGraph 用的是原来那个 dict，换成新 dict 不生效
        if value.get("metadata") is None:
            value["metadata"] = {}
        value["metadata"].update(mine)
    return mine


@auth.on.crons
@auth.on.store
async def unused(ctx: Auth.types.AuthContext, value: dict):
    """本项目不用这两类；没有归属就不开放，将来要用先补归属。"""
    return False
