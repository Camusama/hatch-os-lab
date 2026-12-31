"""启动时核对库的版本。运行时从不建表：建表只有 db/migrate.py 一个入口。"""
from agent.common import db
from integrations.hatchos import docker_cli


def missing() -> list[str]:
    """库里还没执行过的迁移。需要 Supabase 的那类，在没有用户表的库上不算缺。"""
    files = sorted((docker_cli.REPO_ROOT / "db" / "migrations").glob("[0-9]*.sql"))
    with db.connect(autocommit=True) as c:
        if not c.execute("select to_regclass('public.schema_migrations')").fetchone()[0]:
            return [f.name for f in files]
        done = {r[0] for r in c.execute("select name from schema_migrations").fetchall()}
        supabase = c.execute("select to_regclass('auth.users')").fetchone()[0]
    return [f.name for f in files if f.name not in done
            and (supabase or not f.read_text(encoding="utf-8").startswith("-- requires: supabase"))]


def check() -> None:
    left = missing()
    if left:
        raise RuntimeError(f"库的结构落后，先执行 db/migrate.py：{'、'.join(left)}")
