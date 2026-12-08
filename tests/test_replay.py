# -*- coding: utf-8 -*-
"""重放校验与本单核心口径（工单【本单范围】要求，非 AC 但必测）。

判据都是「改坏它就该变红」的形态：
  · 重放一致时 consistent=True 且 first_diff=None
  · 人为改坏 trace 中**第 3 步的一个字段**，必须报出该步、该字段，且 stored/recomputed 有具体值
  · 重放**不修改记录**：前后 amount_fen 与 updated_at 逐字节不变
  · 详情返回 trace + 可读说明 + supersedes 链
"""
H = {"X-Staff-Id": "sf-003", "X-Role": "supervisor", "X-Site-Id": "st-a1"}


def _one(seeded, site="st-a1"):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        return s.scalars(select(ST.Record.id).where(ST.Record.site_id == site).limit(1)).first()


def test_replay_consistent(client, seeded):
    rid = _one(seeded)
    r = client.post("/api/admin/commission/records/%s/replay" % rid, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["consistent"] is True and d["first_diff"] is None
    assert d["steps"] == 6, "trace 应为 6 步，实得 %s" % d["steps"]


def test_replay_reports_first_diff(client, seeded):
    """把库内 trace 第 3 步改坏一处，重放必须报出那一步与字段。"""
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    rid = _one(seeded)
    # ★ 必须深拷贝再赋回：JSON 列是**就地修改不被追踪**的。
    #   第一版写 trace = rec.trace 然后 trace[2][...] += 7，SQLAlchemy 认为
    #   该属性没变，commit 什么都没写，于是库里的 trace 仍是好的、replay 返回
    #   consistent=True —— 看起来像「重放比对坏了」，实际是测试没把改动落库。
    #   板上『夹具把状态改回去』那类坑的同一族：夹具没生效 ≠ 被测逻辑有问题。
    import copy
    with Session(seeded) as s:
        rec = s.get(ST.Record, rid)
        trace = copy.deepcopy(rec.trace)
        trace[2]["out"]["amount_fen"] = trace[2]["out"]["amount_fen"] + 7
        rec.trace = trace
        s.commit()
        assert s.get(ST.Record, rid).trace[2]["out"]["amount_fen"] == trace[2]["out"]["amount_fen"], \
            "注入没落库：改动后回读必须能看到 +7"
    try:
        d = client.post("/api/admin/commission/records/%s/replay" % rid, headers=H).json()["data"]
        assert d["consistent"] is False
        fd = d["first_diff"]
        assert fd["seq"] == 3 and fd["field"] == "amount_fen", fd
        assert isinstance(fd["stored"], int) and isinstance(fd["recomputed"], int)
        assert fd["stored"] != fd["recomputed"]
    finally:
        import copy
        with Session(seeded) as s:      # 还原，避免污染其它用例
            rec = s.get(ST.Record, rid)
            trace = copy.deepcopy(rec.trace)
            trace[2]["out"]["amount_fen"] -= 7
            rec.trace = trace
            s.commit()


def test_replay_does_not_modify_record(client, seeded):
    import store as ST
    from sqlalchemy.orm import Session
    rid = _one(seeded)
    with Session(seeded) as s:
        rec = s.get(ST.Record, rid)
        before = (rec.amount_fen, rec.updated_at)
    d = client.post("/api/admin/commission/records/%s/replay" % rid, headers=H).json()["data"]
    assert d["read_only"] is True and d["unchanged"] is True
    with Session(seeded) as s:
        rec = s.get(ST.Record, rid)
        assert (rec.amount_fen, rec.updated_at) == before


def test_detail_has_trace_explain_chain(client, seeded):
    rid = _one(seeded)
    d = client.get("/api/admin/commission/records/%s" % rid, headers=H).json()["data"]
    assert isinstance(d["trace"], list) and len(d["trace"]) == 6
    assert "第" in d["explain"] and "分" in d["explain"]
    assert isinstance(d["supersedes_chain"], list)


def json_loads(v):
    import json
    return json.loads(v) if isinstance(v, str) else v


def test_supersede_chain_is_followed(client, seeded):
    """记录链必须真的跟到底（工单点名 supersedes_id）。

    ★ 2026-12-08 加：种子里原本 supersedes_id 全是 None，于是「记录链」这个功能
      没有任何数据、也没有断言 —— 变异 M09（回溯上限 20→0）因此漏抓。
      现在种子里造了真实的链，这里断言：有前驱的记录，链长度至少 1 且金额/版本逐条可读。
    """
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        # 必须按 H 的会所过滤，否则取到别的会所的记录会被数据范围拦成 403
        rid = s.scalars(select(ST.Record.id)
                        .where(ST.Record.supersedes_id.isnot(None),
                               ST.Record.site_id == "st-a1")
                        .limit(1)).first()
        assert rid, "种子数据里必须有带 supersedes_id 的记录（工单点名记录链）"
        rec = s.get(ST.Record, rid)
        pred_id = rec.supersedes_id
    d = client.get("/api/admin/commission/records/%s" % rid, headers=H).json()["data"]
    chain = d["supersedes_chain"]
    assert len(chain) >= 1, "有前驱的记录，链长度必须 >= 1，实得 %d" % len(chain)
    assert chain[0]["id"] == pred_id, "链首必须是被替代的那条记录"
    for item in chain:
        assert isinstance(item["amount_fen"], int) and isinstance(item["rule_version"], int)


def test_supersede_chain_has_no_cycle(client, seeded):
    """链回溯必须防环：任何记录的链里 id 不得重复。"""
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        ids = s.scalars(select(ST.Record.id)
                        .where(ST.Record.supersedes_id.isnot(None),
                               ST.Record.site_id == "st-a1").limit(5)).all()
    for rid in ids:
        chain = client.get("/api/admin/commission/records/%s" % rid, headers=H).json()["data"]["supersedes_chain"]
        got = [c["id"] for c in chain]
        assert len(got) == len(set(got)), "链里出现环：%s" % got
