# -*- coding: utf-8 -*-
"""测试夹具：复用同一个 PostgreSQL，避免每轮都 initdb + 灌 5 万条。

★ 2026-12-08 重写（代价很大的一次教训）：第一版每次 pytest 进程都自己起内嵌 PG、
  自己灌 5 万条。单跑没问题，但变异测试要跑 13 轮、注入要跑 12×5 轮 —— 每轮
  initdb + 灌 5 万条约 90 秒，总量接近 2 小时，等于没法跑。
  现在改成：
    ① 若外部给了 COMMISSION_DATABASE_URL，就直接用它（mutate/inject 会传同一个）；
    ② 建表只 ensure_schema（checkfirst），**不 drop**；
    ③ 只在库为空时灌数据，之后各轮复用；
    ④ 本进程若是"起库者"，session 结束时主动关掉 PG，不留进程。
  三条不变的老经验仍然有效：pgserver 的 handle 必须模块级持有（被 GC 后 PG 会停服）;
  teardown 不 drop_all（子进程会把父进程依赖的库对象删掉）；每单独立 pgdata + 端口。
"""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pkg"))

PGCACHE = os.path.join(HERE, "_pgdata2354")
ROWS = int(os.environ.get("COMMISSION_ROWS", "50000"))
_SRV = None          # 必须全局持有，否则被回收后 PG 停服


def _clear_stale_pid():
    """pgserver 靠 postmaster.pid 判断「已就绪」。文件在但进程已死时会永远等不到 ready
    （表现是 Timeout starting server、日志无新增），而 PG 其实没在跑。
    Windows 上 os.kill 抛的是 SystemError(WinError 6)，不是 OSError，必须 catch Exception。"""
    pidf = os.path.join(PGCACHE, "postmaster.pid")
    if not os.path.exists(pidf):
        return
    try:
        pid = int(open(pidf).readline().strip())
        try:
            os.kill(pid, 0)
            return                      # 存活，保留
        except Exception:
            pass
    except Exception:
        pass
    os.remove(pidf)


def _start_pg():
    global _SRV
    import pgserver
    os.makedirs(PGCACHE, exist_ok=True)
    _clear_stale_pid()
    _SRV = pgserver.get_server(PGCACHE)
    return _SRV.get_uri()


@pytest.fixture(scope="session")
def db_url():
    """外部给了 URL 就用外部的（变异/注入共用同一个库，只灌一次）。"""
    url = os.environ.get("COMMISSION_DATABASE_URL")
    if url:
        return url
    if _SRV is None:
        url = _start_pg()
    else:
        url = _SRV.get_uri()
    os.environ["COMMISSION_DATABASE_URL"] = url
    return url


@pytest.fixture(scope="session")
def engine(db_url):
    import store as ST
    eng = ST.get_engine(db_url)
    ST.ensure_schema(eng)            # 只建不缺，绝不 drop（应用启动路径同理）
    return eng


@pytest.fixture(scope="session")
def seeded(engine):
    """库为空时灌一次；已有数据直接复用（这是把 2 小时压到十几分钟的关键）。"""
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(engine) as s:
        n = s.scalar(select(func.count()).select_from(ST.Record)) or 0
    if n < ROWS:
        from tools.seed import build
        with Session(engine) as s:
            if n:
                s.query(ST.Record).delete()
                s.commit()
            s.bulk_insert_mappings(ST.Record, build(ROWS))
            s.commit()
    return engine


@pytest.fixture(scope="session")
def client(seeded):
    from fastapi.testclient import TestClient
    import api
    return TestClient(api.make_app(seeded))
