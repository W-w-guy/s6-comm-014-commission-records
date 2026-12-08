# -*- coding: utf-8 -*-
"""接口层：3 个端点 + IAM 桩。全部虚构数据。

数据范围（工单原文）：
  招商顾问 → 只能看本人记录（他人 staff_id → 403）
  招商主管 → 本会所全部
  财务     → 本会所全部，只读
  其他角色 → 无权限（403）
身份从请求头 X-Staff-Id / X-Role / X-Site-Id 取（S2-IAM 未就绪，用桩，README 写明对接点）。
★ 角色码一律 ASCII：中文进 HTTP header 会在 httpx 层 UnicodeEncodeError（#2059 实测）。
"""
import json
import os
import sys
from datetime import timedelta
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import replay as RP           # noqa: E402
import store as ST            # noqa: E402
from store import Record      # noqa: E402

READER_ROLES = ("consultant", "supervisor", "finance")
MAX_PAGE_SIZE = 100


def make_app(engine=None):
    app = FastAPI(title="commission records (S6-COMM-014)", version="1.0.0")
    eng = engine or ST.get_engine()
    ST.ensure_schema(eng)

    def who(x_staff_id: Optional[str], x_role: Optional[str], x_site_id: Optional[str]):
        if not (x_staff_id and x_role and x_site_id):
            raise HTTPException(401, {"code": "UNAUTHENTICATED",
                                      "detail": "缺少 X-Staff-Id / X-Role / X-Site-Id"})
        if x_role not in READER_ROLES:
            raise HTTPException(403, {"code": "ROLE_NOT_ALLOWED",
                                      "detail": "角色 %s 无提成记录查看权限" % x_role})
        return {"staff_id": x_staff_id, "role": x_role, "site_id": x_site_id}

    def scope_stmt(stmt, me):
        """数据范围。顾问=本人；主管/财务=本会所。"""
        if me["role"] == "consultant":
            return stmt.where(Record.staff_id == me["staff_id"])
        return stmt.where(Record.site_id == me["site_id"])

    @app.get("/api/admin/commission/records")
    def list_records(
        staff_id: Optional[str] = None, period: Optional[str] = None,
        period_from: Optional[str] = None, period_to: Optional[str] = None,
        contract_id: Optional[str] = None, deal_id: Optional[str] = None,
        kind: Optional[str] = None, status: Optional[str] = None,
        version: Optional[int] = None, page: int = 1, page_size: int = 20,
        x_staff_id: Optional[str] = Header(None), x_role: Optional[str] = Header(None),
        x_site_id: Optional[str] = Header(None),
    ):
        me = who(x_staff_id, x_role, x_site_id)
        if page_size > MAX_PAGE_SIZE:
            raise HTTPException(422, {"code": "PAGE_SIZE_TOO_LARGE",
                                      "detail": "page_size 上限 %d" % MAX_PAGE_SIZE})
        if staff_id and me["role"] == "consultant" and staff_id != me["staff_id"]:
            raise HTTPException(403, {"code": "OUT_OF_SCOPE",
                                      "detail": "招商顾问只能查询本人记录"})
        # ★ 2026-12-08 修（本单实测的真实缺陷）：原写法
        #     cnt = select(func.count()).select_from(stmt.subquery())
        #     sm  = select(func.sum(Record.amount_fen)).select_from(stmt.subquery())
        #   编译出来是 `FROM (SELECT ... WHERE ...) AS anon_1, commission_record`
        #   —— sum 的列来自外层表，SQLAlchemy 把整张表又并进 FROM，成了**笛卡尔积**。
        #   5 万条下 = 25 亿行：pytest 第 3 条用例直接挂住、不报错也不结束。
        #   正确做法：条件只构造一次，三条语句各自 where(*conds)，不套子查询。
        #   配套反证见 tests/test_ac2_sum.py::test_sum_not_inflated_by_cartesian。
        # 软删除过滤放第一位：工单要求 deleted_at 软删除，查询不过滤等于没删。
        conds = [ST.alive()]
        if me["role"] == "consultant":
            conds.append(Record.staff_id == me["staff_id"])
        else:
            conds.append(Record.site_id == me["site_id"])
            if staff_id:
                conds.append(Record.staff_id == staff_id)
        if period:
            conds.append(Record.period == period)
        if period_from:
            conds.append(Record.period >= period_from)
        if period_to:
            conds.append(Record.period <= period_to)
        if contract_id:
            conds.append(Record.contract_id == contract_id)
        if deal_id:
            conds.append(Record.deal_id == deal_id)
        if kind:
            conds.append(Record.kind == kind)
        if status:
            conds.append(Record.status == status)
        if version is not None:
            conds.append(Record.rule_version == version)

        q_rows = (select(Record).where(*conds)
                  .order_by(Record.paid_on.desc(), Record.id)
                  .limit(page_size).offset((page - 1) * page_size))
        q_cnt = select(func.count()).select_from(Record).where(*conds)
        q_sum = (select(func.coalesce(func.sum(Record.amount_fen), 0))
                 .select_from(Record).where(*conds))
        with Session(eng) as s:
            total = s.scalar(q_cnt) or 0
            sum_fen = s.scalar(q_sum) or 0
            rows = s.scalars(q_rows).all()
            items = [{
                "id": r.id, "paid_on": r.paid_on, "contract_no": r.contract_no,
                "company_short": r.company_short, "role": r.role_name,
                "base_fen": r.base_fen, "amount_fen": r.amount_fen,
                "rule_version": r.rule_version, "rule_code": r.rule_code,
                "status": r.status, "period": r.period,
            } for r in rows]
        return {"success": True, "data": {"items": items, "total": total,
                                          "page": page, "page_size": page_size,
                                          "sum_amount_fen": int(sum_fen)}}

    @app.get("/api/admin/commission/records/{rid}")
    def get_record(rid: str, x_staff_id: Optional[str] = Header(None),
                   x_role: Optional[str] = Header(None),
                   x_site_id: Optional[str] = Header(None)):
        me = who(x_staff_id, x_role, x_site_id)
        with Session(eng) as s:
            r = s.get(Record, rid)
            if r is None or r.deleted_at is not None:
                raise HTTPException(404, {"code": "NOT_FOUND", "detail": "记录不存在"})
            if me["role"] == "consultant" and r.staff_id != me["staff_id"]:
                raise HTTPException(403, {"code": "OUT_OF_SCOPE", "detail": "招商顾问只能查看本人记录"})
            if me["role"] != "consultant" and r.site_id != me["site_id"]:
                raise HTTPException(403, {"code": "OUT_OF_SCOPE", "detail": "跨会所不可见"})
            chain, cur, seen = [], r, {r.id}
            while cur.supersedes_id and len(chain) < RP.SUPERSEDE_CHAIN_MAX:
                nxt = s.get(Record, cur.supersedes_id)
                if nxt is None or nxt.id in seen:
                    break
                chain.append({"id": nxt.id, "amount_fen": nxt.amount_fen,
                              "rule_version": nxt.rule_version, "status": nxt.status})
                seen.add(nxt.id)
                cur = nxt
            return {"success": True, "data": {
                "id": r.id, "amount_fen": r.amount_fen, "base_fen": r.base_fen,
                "rule_version": r.rule_version, "rule_code": r.rule_code,
                "status": r.status, "trace": r.trace,
                "explain": RP.explain(r.trace), "superseded_by": r.supersedes_id,
                "supersedes_chain": chain}}

    @app.post("/api/admin/commission/records/{rid}/replay")
    def replay_record(rid: str, x_staff_id: Optional[str] = Header(None),
                      x_role: Optional[str] = Header(None),
                      x_site_id: Optional[str] = Header(None)):
        me = who(x_staff_id, x_role, x_site_id)
        with Session(eng) as s:
            r = s.get(Record, rid)
            if r is None or r.deleted_at is not None:
                raise HTTPException(404, {"code": "NOT_FOUND", "detail": "记录不存在"})
            if me["role"] == "consultant" and r.staff_id != me["staff_id"]:
                raise HTTPException(403, {"code": "OUT_OF_SCOPE", "detail": "招商顾问只能重放本人记录"})
            if me["role"] != "consultant" and r.site_id != me["site_id"]:
                raise HTTPException(403, {"code": "OUT_OF_SCOPE", "detail": "跨会所不可重放"})
            before = (r.amount_fen, r.updated_at)
            res = RP.replay(r.trace, r.inputs)
            if not RP.REPLAY_READ_ONLY:      # 仅供反证用，正常路径永不进
                r.updated_at = r.updated_at + timedelta(seconds=1)
                s.commit()
            after = (r.amount_fen, r.updated_at)
        res["read_only"] = bool(RP.REPLAY_READ_ONLY)
        res["unchanged"] = (before == after)
        return {"success": True, "data": res}

    return app


app = None
try:                                  # 有数据库才暴露 app（导入时不炸）
    app = make_app()
except Exception:
    app = None
