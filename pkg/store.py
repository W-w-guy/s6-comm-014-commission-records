# -*- coding: utf-8 -*-
"""数据层：SQLAlchemy 2 + 真实 PostgreSQL。表结构与索引都在这里。

★ 建表权归 ensure_schema()（create_all 自带 checkfirst，绝不 drop）：
  #2168 的教训——把 reset_schema() 放进应用启动路径，默认内存库看不出问题，
  买家一旦指向文件库，起服务就把已灌的 5 万条记录清空。
"""
import os
import sys

from sqlalchemy import (JSON, DateTime, Integer, String, Uuid,
                        create_engine, func, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)          # 允许 pkg/replay.py 被平铺 import（python -m 时）

DEFAULT_URL = os.environ.get("COMMISSION_DATABASE_URL", "")


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "commission_record"
    # 工单【统一技术约定】：业务表统一含 id(UUID)。用 Uuid(as_uuid=False) 让 PG 侧
    # 落成真正的 uuid 类型，Python 侧仍是 str —— 接口与测试代码不用改。
    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), index=True)
    site_id: Mapped[str] = mapped_column(String(36), index=True)
    staff_id: Mapped[str] = mapped_column(String(36), index=True)
    staff_role: Mapped[str] = mapped_column(String(16))
    period: Mapped[str] = mapped_column(String(7), index=True)     # YYYY-MM
    paid_on: Mapped[str] = mapped_column(String(10), index=True)   # 回款日期
    contract_no: Mapped[str] = mapped_column(String(40), index=True)
    company_short: Mapped[str] = mapped_column(String(60))
    role_name: Mapped[str] = mapped_column(String(20))
    base_fen: Mapped[int] = mapped_column(Integer)
    amount_fen: Mapped[int] = mapped_column(Integer)
    rule_version: Mapped[int] = mapped_column(Integer, index=True)
    rule_code: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    contract_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(String(36), index=True)
    supersedes_id: Mapped[str] = mapped_column(String(36), nullable=True, index=True)
    inputs: Mapped[dict] = mapped_column(JSON)
    trace: Mapped[list] = mapped_column(JSON)
    # 统一约定里的审计四列 + 软删除。时间一律 timestamptz（带时区），
    # 不用 String —— 字符串排序在跨时区数据上是错的。
    created_by: Mapped[str] = mapped_column(String(36), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[object] = mapped_column(DateTime(timezone=True),
                                               nullable=True, index=True)


def _pick_driver(url):
    """驱动选择：装了 psycopg2 就用它，否则用 psycopg(3)。

    SQLAlchemy 2.1 默认挑 psycopg3，而本机只有 psycopg2 → ModuleNotFoundError。
    两侧都装哪一个不确定，所以按可用性显式指定，避免「本机能跑、买家不能跑」。
    """
    if url.startswith("postgresql://"):
        try:
            import psycopg2  # noqa: F401
            return url.replace("postgresql://", "postgresql+psycopg2://", 1)
        except ImportError:
            pass
    return url


def get_engine(url=None):
    url = url or os.environ.get("COMMISSION_DATABASE_URL") or DEFAULT_URL
    if not url:
        raise RuntimeError("COMMISSION_DATABASE_URL 未设置（见 README「起库」一节）")
    return create_engine(_pick_driver(url), pool_size=5, max_overflow=5, future=True)


def ensure_schema(engine):
    """只建不缺的表，绝不 drop —— 统计/只读服务在启动路径里清库是破坏性缺陷。"""
    Base.metadata.create_all(engine, checkfirst=True)
    return True


def reset_schema(engine):
    """仅供测试与种子脚本使用；应用启动路径禁止调用。"""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    return True


def alive():
    """软删除过滤条件：所有业务查询都必须带它。

    工单【统一技术约定】要求 deleted_at 软删除；只在表里加一列而不在查询里过滤，
    等于删掉的记录照样能查出来（本轮已写成断言与注入项验证）。
    """
    return Record.deleted_at.is_(None)


def session(engine):
    return Session(engine)
