# -*- coding: utf-8 -*-
"""结构契约：工单【统一技术约定】点名的列与类型，必须在**库里**真的成立。

为什么单独一个文件：
  · 只在 ORM 里声明 Uuid/DateTime，库里可能是 varchar —— 两层可以静默漂移
    （#2055 实测：把 UUIDStr 改回 String(36)，所有接口断言仍全绿，因为表是
    迁移建的、与 ORM 声明无关）。
  · 所以这里查的是 PostgreSQL 的 information_schema / pg_attribute，
    不是 SQLAlchemy 的 metadata；再用 compare_metadata 证明「迁移建出的表」
    与「ORM 声明」零差异，两条路径互相对照。
"""
import os
import sys

import pytest
from sqlalchemy import create_engine, inspect, text

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pkg"))
import store as ST  # noqa: E402

# 工单原文：业务表统一含 id(UUID)、org_id、site_id、created_at、created_by、
#           updated_at、deleted_at（软删除）；金额一律以「分」存整数
UNIFIED_COLS = ["id", "org_id", "site_id", "created_at", "created_by",
                "updated_at", "deleted_at"]
MONEY_COLS = ["base_fen", "amount_fen"]
TIME_COLS = ["created_at", "updated_at", "deleted_at"]


@pytest.fixture(scope="module")
def live(engine):
    return engine


def _cols(conn):
    return {r[0]: r[1] for r in conn.execute(text(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name='commission_record'"))}


def test_unified_columns_all_present(live):
    with live.connect() as c:
        cols = _cols(c)
    missing = [x for x in UNIFIED_COLS if x not in cols]
    assert not missing, "工单约定的统一列缺失：%s（实有 %s）" % (missing, sorted(cols))


def test_id_is_real_uuid_in_database(live):
    with live.connect() as c:
        cols = _cols(c)
    assert cols.get("id") == "uuid", "id 在库里是 %r，工单要求 UUID" % cols.get("id")


def test_time_columns_are_timestamptz(live):
    with live.connect() as c:
        cols = _cols(c)
    bad = {k: cols.get(k) for k in TIME_COLS if cols.get(k) != "timestamp with time zone"}
    assert not bad, "这些时间列不是 timestamptz：%s" % bad


def test_money_columns_are_integer_fen(live):
    with live.connect() as c:
        cols = _cols(c)
    bad = {k: cols.get(k) for k in MONEY_COLS if cols.get(k) != "integer"}
    assert not bad, "金额必须整数分：%s" % bad


def test_orm_declaration_matches_database(live):
    """ORM 声明与迁移建出的表必须零差异（防两层静默漂移）。"""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    with live.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c), ST.Base.metadata)
    assert diff == [], "ORM 与库不一致：%s" % (diff,)


def test_soft_delete_hidden_from_list_and_detail(client, engine):
    """工单要求 deleted_at 软删除。种子里有 50 条已软删记录：
    列表里一条都不能出现，按 id 取详情必须 404（不能靠"看起来对"）。"""
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    with Session(engine) as s:
        dead = s.scalars(select(ST.Record).where(
            ST.Record.deleted_at.is_not(None)).limit(5)).all()
    assert dead, "种子里没有软删除样本，本断言没有反证数据"
    H = {"X-Staff-Id": "sf-001", "X-Role": "supervisor", "X-Site-Id": "st-a1"}
    checked = 0
    for rec in dead:
        if rec.site_id != H["X-Site-Id"]:
            continue
        checked += 1
        assert client.get("/api/admin/commission/records/%s" % rec.id,
                          headers=H).status_code == 404
        # ★ 2026-12-08 修（被变异 M14 抓出来的真缺陷）：第一版只取首页 100 条，
        #   而被删记录根本不在首页 —— 于是「列表不返回已删记录」这条断言
        #   在过滤失效（M14）时仍然全绿，是假绿。
        #   改为按该记录自己的 period + contract_id 精确收窄，条目很少、它必然在其中。
        items = client.get("/api/admin/commission/records",
                           params={"period": rec.period, "contract_id": rec.contract_id,
                                   "page_size": 100}, headers=H).json()["data"]
        assert rec.id not in [it["id"] for it in items["items"]], \
            "已软删除的记录 %s 仍出现在列表里（deleted_at=%s）" % (rec.id, rec.deleted_at)
        assert items["total"] < 100, "收窄后仍超一页，本断言失去判别力"
    assert checked >= 3, "本会所内的软删除样本不足 3 条（实得 %d），断言无判别力" % checked



def _admin_conn():
    """连到「同一台 PG 的维护库」建临时库。

    ★ 2026-12-08 修（Ubuntu 实跑抓出来的真缺陷）：第一版把本机端口 55434 写死，
      Windows 上恰好是那个端口所以全绿；Ubuntu 的 PG 在 5432，这一条直接
      Connection refused。跨平台交付里，凡是「本机才有」的东西都不能进断言。
      改为从 COMMISSION_DATABASE_URL 解析 host/port/user/password/dbname。
    """
    import psycopg2
    from sqlalchemy.engine import make_url
    u = make_url(os.environ["COMMISSION_DATABASE_URL"])
    return psycopg2.connect(host=u.host or "127.0.0.1", port=u.port or 5432,
                            user=u.username or "postgres",
                            password=u.password or "",
                            dbname=u.database or "postgres")


def test_migrations_upgrade_downgrade_upgrade(tmp_path):
    """真跑 Alembic 三条命令（Python API，不靠 shell）：
    upgrade head -> 表在且与 ORM 零差异 -> downgrade base -> 表消失 -> upgrade head -> 表回来。"""
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext

    dsn = os.environ["COMMISSION_DATABASE_URL"]
    base = dsn.rsplit("/", 1)[0]
    dbname = "mig_contract_2354"
    adm = _admin_conn()
    adm.autocommit = True
    cur = adm.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (dbname,))
    if cur.fetchone():
        cur.execute("DROP DATABASE %s" % dbname)
    cur.execute("CREATE DATABASE %s" % dbname)
    cur.close()
    adm.close()

    url = base + "/" + dbname
    old = os.environ.get("COMMISSION_DATABASE_URL")
    os.environ["COMMISSION_DATABASE_URL"] = url
    try:
        cfg = Config(os.path.join(HERE, "alembic.ini"))
        cfg.set_main_option("script_location", os.path.join(HERE, "migrations"))
        command.upgrade(cfg, "head")

        eng = create_engine(ST._pick_driver(url))
        insp = inspect(eng)
        assert "commission_record" in insp.get_table_names(), "upgrade 后表不存在"
        # 迁移建出的表 vs ORM：零差异（这是"迁移不是手写的、没有漂移"的硬证据）
        with eng.connect() as c:
            diff = compare_metadata(MigrationContext.configure(c), ST.Base.metadata)
            ver = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        assert diff == [], "迁移与 ORM 不一致：%s" % (diff,)
        assert ver, "alembic_version 没写入"

        command.downgrade(cfg, "base")
        insp = inspect(eng)
        assert "commission_record" not in insp.get_table_names(), "downgrade 后表还在"

        command.upgrade(cfg, "head")
        insp = inspect(eng)
        assert "commission_record" in insp.get_table_names(), "二次 upgrade 没重建表"
        eng.dispose()
    finally:
        if old is not None:
            os.environ["COMMISSION_DATABASE_URL"] = old
        adm = _admin_conn()
        adm.autocommit = True
        c2 = adm.cursor()
        c2.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (dbname,))
        c2.execute("DROP DATABASE IF EXISTS %s" % dbname)
        c2.close()
        adm.close()
