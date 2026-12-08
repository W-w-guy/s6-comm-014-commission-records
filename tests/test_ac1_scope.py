# -*- coding: utf-8 -*-
"""AC1：招商顾问以他人 staff_id 查询时返回 403（测试通过）。

边界与反证：
  · 同角色正向对照——顾问查**本人** staff_id 必须 200 且有数据，否则「一律 403」也能通过；
  · 主管查同一 staff_id 必须 200（403 只因越权，不因参数）；
  · 他人**记录详情**与**重放**同样 403（三个入口都守，不是只守列表）；
  · 角色不在白名单（other）必须 403 且 code=ROLE_NOT_ALLOWED，与越权 403 code=OUT_OF_SCOPE 可区分。
"""
H_ME = {"X-Staff-Id": "sf-001", "X-Role": "consultant", "X-Site-Id": "st-a1"}
H_OTHER_STAFF = "sf-002"          # 同一会所的另一位顾问
H_SUP = {"X-Staff-Id": "sf-003", "X-Role": "supervisor", "X-Site-Id": "st-a1"}
H_NONE = {"X-Staff-Id": "sf-007", "X-Role": "other", "X-Site-Id": "st-a1"}


def test_consultant_other_staff_id_forbidden(client):
    r = client.get("/api/admin/commission/records", params={"staff_id": H_OTHER_STAFF}, headers=H_ME)
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "OUT_OF_SCOPE"


def test_consultant_own_staff_id_allowed(client):
    r = client.get("/api/admin/commission/records", params={"staff_id": "sf-001",
                                                            "page_size": 5}, headers=H_ME)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["total"] > 0, "正向对照：顾问查本人必须有数据，否则『一律 403』也能通过"
    assert all(x["id"] for x in d["items"])


def test_supervisor_same_staff_id_allowed(client):
    r = client.get("/api/admin/commission/records", params={"staff_id": H_OTHER_STAFF,
                                                            "page_size": 3}, headers=H_SUP)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["total"] > 0


def test_consultant_cannot_read_others_detail(client, seeded):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        rid = s.scalars(select(ST.Record.id).where(ST.Record.staff_id == H_OTHER_STAFF).limit(1)).first()
    r = client.get("/api/admin/commission/records/%s" % rid, headers=H_ME)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "OUT_OF_SCOPE"


def test_consultant_cannot_replay_others(client, seeded):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        rid = s.scalars(select(ST.Record.id).where(ST.Record.staff_id == H_OTHER_STAFF).limit(1)).first()
    r = client.post("/api/admin/commission/records/%s/replay" % rid, headers=H_ME)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "OUT_OF_SCOPE"


def test_unknown_role_forbidden_with_distinct_code(client):
    r = client.get("/api/admin/commission/records", headers=H_NONE)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "ROLE_NOT_ALLOWED"
