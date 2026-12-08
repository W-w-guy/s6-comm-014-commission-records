# -*- coding: utf-8 -*-
"""Alembic environment. Database URL comes from COMMISSION_DATABASE_URL only."""
import os
import sys

from alembic import context
from sqlalchemy import create_engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "pkg"))
import store as ST  # noqa: E402

target_metadata = ST.Base.metadata


def _url():
    u = os.environ.get("COMMISSION_DATABASE_URL")
    if not u:
        raise RuntimeError("COMMISSION_DATABASE_URL not set (see README)")
    return ST._pick_driver(u)


def run_migrations_offline():
    context.configure(url=_url(), target_metadata=target_metadata,
                      literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    eng = create_engine(_url(), future=True)
    with eng.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata,
                          compare_type=True, compare_server_default=True)
        with context.begin_transaction():
            context.run_migrations()
    eng.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
