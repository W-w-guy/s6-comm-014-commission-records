# -*- coding: utf-8 -*-
"""AC2：列表响应的合计金额等于逐条金额之和（测试通过）。

边界与反证（每条都对应一种「错了还能通过」的写法）：
  · 独立路径：接口合计 vs 直接问库的 sum，两条不同代码路径，不是自己比自己；
  · 笛卡尔积反证：合计必须 ≤ 条数 × 单笔上限。子查询套错导致的笛卡尔积会把合计放大
    数万倍，这条能在 1 毫秒内抓到（本单真实缺陷，见 api.py 注释）；
  · 合计是**筛选范围内全体**，不是当前页 —— page_size=1 时合计仍应远大于单条；
  · 空结果必须是 0 而不是 None（否则前端 "0.00" 渲染成空白）；
  · 上限边界 page_size=100 通过 / 101 报 422，两者都要测；
  · 分页完整性：逐页取回的行数之和 == total（防 limit/offset 写错漏行或重行）。
"""
H = {"X-Staff-Id": "sf-004", "X-Role": "finance", "X-Site-Id": "st-a1"}
PERIOD = "2026-03"


def _db_agg(engine, period=PERIOD):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(engine) as s:
        # ★ 口径必须与接口一致：软删除记录不计入。否则这里算的是「含已删」，
        #   接口算的是「不含已删」，两条"独立路径"比的不是同一件事，必然红。
        _c = (ST.Record.site_id == "st-a1", ST.Record.period == period, ST.alive())
        cnt = s.scalar(select(func.count()).select_from(ST.Record).where(*_c))
        tot = s.scalar(select(func.coalesce(func.sum(ST.Record.amount_fen), 0))
                       .select_from(ST.Record).where(*_c))
    return int(cnt), int(tot)


def test_sum_equals_db_sum_independent_path(client, seeded):
    """接口合计 == 库里 sum（两条独立路径）且 == 逐条 Python 累加（第三条）。"""
    cnt, want_sum = _db_agg(seeded)
    d = client.get("/api/admin/commission/records",
                   params={"period": PERIOD, "page_size": 100}, headers=H).json()["data"]
    assert d["total"] == cnt, "接口 total %s != 库内 count %s" % (d["total"], cnt)
    assert d["sum_amount_fen"] == want_sum, "接口合计 %s != 库内 sum %s" % (
        d["sum_amount_fen"], want_sum)
    py = 0
    page = 1
    got = 0
    guard = 0
    while got < cnt:
        items = client.get("/api/admin/commission/records",
                           params={"period": PERIOD, "page_size": 100, "page": page},
                           headers=H).json()["data"]["items"]
        if not items:
            break
        got += len(items)
        py += sum(x["amount_fen"] for x in items)
        page += 1
        # ★ 上界保护：注入改坏分页后 items 可能恒非空而不推进，while 会死循环，
        #   表现为「pytest 卡住」而不是「断言失败」。加硬上界让它变成干净的失败。
        guard += 1
        assert guard <= 1000, "翻页超过 1000 页仍未取完（分页逻辑疑似死循环）"
    assert got == cnt, "逐页取回 %d 行 != total %d" % (got, cnt)
    assert py == want_sum, "逐条累加 %d != 库内 sum %d" % (py, want_sum)


def test_sum_not_inflated_by_cartesian(client, seeded):
    """★ 笛卡尔积反证：合计 > 条数 × 单笔上限即判失败。

    本单真实缺陷：sum 的子查询写法编译成 `FROM (sub) AS a, commission_record`，
    5 万条下合计被放大数万倍，而「合计 == 逐条之和」这类断言在慢到跑不完之前
    都看不出来。用一个**上界**把它 1 毫秒抓住。
    """
    import replay as RP
    d = client.get("/api/admin/commission/records",
                   params={"page_size": 100}, headers=H).json()["data"]
    upper = d["total"] * RP.CAP_FEN
    assert d["total"] > 0
    assert d["sum_amount_fen"] <= upper, (
        "合计 %d 超过上界 %d（条数 %d × 单笔上限 %d）→ 疑似笛卡尔积把金额放大"
        % (d["sum_amount_fen"], upper, d["total"], RP.CAP_FEN))


def test_page_sum_is_scope_wide_not_page_wide(client):
    """合计是筛选范围内全体，不是当前页。"""
    d = client.get("/api/admin/commission/records",
                   params={"page_size": 1}, headers=H).json()["data"]
    assert d["total"] > 1
    assert len(d["items"]) == 1
    assert d["sum_amount_fen"] > d["items"][0]["amount_fen"], (
        "page_size=1 时合计仍应大于单条；相等说明合计被算成了当前页")


def test_empty_filter_gives_zero_not_none(client):
    d = client.get("/api/admin/commission/records",
                   params={"period": "1999-01"}, headers=H).json()["data"]
    assert d["total"] == 0 and d["sum_amount_fen"] == 0 and d["items"] == []
    assert isinstance(d["sum_amount_fen"], int), "必须返回整数 0，不能是 None"


def test_page_size_boundary(client):
    ok = client.get("/api/admin/commission/records", params={"page_size": 100}, headers=H)
    assert ok.status_code == 200
    assert len(ok.json()["data"]["items"]) <= 100
    bad = client.get("/api/admin/commission/records", params={"page_size": 101}, headers=H)
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "PAGE_SIZE_TOO_LARGE"


def test_filters_narrow_the_sum(client, seeded):
    """筛选真的生效：带 contract_id 的合计必须 ≤ 不带时的合计（且 ≥ 1 条）。

    ★ 这里踩过一次：接口返回的是 contract_no（合同编号，工单点名要返回的字段），
      而筛选参数是 contract_id，两者不是一个东西——我第一版把 contract_no 传进
      contract_id，得到 total=0，看起来像「筛选功能坏了」。是断言把测试自己的错
      暴露出来了，产品没错。修法：从库里按 contract_no 反查 contract_id。
    """
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    import store as ST
    all_d = client.get("/api/admin/commission/records",
                       params={"page_size": 1}, headers=H).json()["data"]
    one = all_d["items"][0]
    with Session(seeded) as s:
        cid = s.scalar(select(ST.Record.contract_id)
                       .where(ST.Record.contract_no == one["contract_no"]).limit(1))
    assert cid, "库里找不到 contract_no=%s 的记录" % one["contract_no"]
    d = client.get("/api/admin/commission/records",
                   params={"contract_id": cid, "page_size": 100},
                   headers=H).json()["data"]
    assert d["total"] >= 1, "按 contract_id=%s 筛选应有记录" % cid
    assert 0 <= d["sum_amount_fen"] <= all_d["sum_amount_fen"]
