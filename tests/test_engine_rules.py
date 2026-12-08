# -*- coding: utf-8 -*-
"""口径自证：用**硬编码期望**验证 pkg/replay.py 的每条规则（不碰数据库）。

为什么需要这一组：靠「重放一致」去抓口径改动是有漏洞的——它只取**一行**记录，
那一行的完成率/业务类型恰好落在两种口径下结果相同的区间，改坏了也照样一致。
2026-12-08 实测：13 条变异里 8 条漏抓，其中 3 条就是这个原因。
这里把每处口径都用**字面量**钉住，改任何一个数都必须红。

边界值都是刻意选的：
  · 阶梯用四种边界各两侧（7999/8000、9999/10000、11999/12000），验证左闭右开；
  · 取整用 x.5 与 x.4 两类，四舍五入与截断结果不同；
  · 上限用一个**真的会触顶**的输入（本包种子里也有此类记录）；
  · 业务类型三种各算一遍，断言两两不相等。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pkg"))

import replay as RP        # noqa: E402


def test_trace_shape_and_order():
    """6 步、顺序固定、每步都有 desc。"""
    tr = RP.build_trace({"base_fen": 100000, "quarter_paid_fen": 500000,
                         "quarter_target_fen": 1000000, "kind": "new"})
    assert len(tr) == 6, "trace 应为 6 步，实得 %d" % len(tr)
    assert [s["code"] for s in tr] == ["BASE", "TIER", "KIND", "CAP", "ROUND", "SUM"]
    assert [s["seq"] for s in tr] == [1, 2, 3, 4, 5, 6]
    assert all(s.get("desc") for s in tr)


def test_tier_left_closed_right_open():
    """阶梯左闭右开，四种边界各两侧，全部硬编码。"""
    cases = [(0, 1, 200), (7999, 1, 200), (8000, 2, 300),
             (9999, 2, 300), (10000, 3, 400),
             (11999, 3, 400), (12000, 4, 500), (999999, 4, 500)]
    got = [RP.tier_of(r) for r, _i, _p in cases]
    want = [(i, p) for _r, i, p in cases]
    assert got == want, "阶梯查档不符：%s != %s" % (got, want)


def test_half_up_rounding_on_ties():
    """四舍五入：x.5 必须进位（截断会少 1）。输入都带小数，否则两种取整分不出来。"""
    cases = [(1, 2, 1), (3, 2, 2), (5, 2, 3), (7, 2, 4), (1, 4, 0), (3, 4, 1)]
    got = [RP._half_up(n, d) for n, d, _e in cases]
    want = [e for _n, _d, e in cases]
    assert got == want, "取整不符（截断会得到 0/1/2/3/0/0）：%s != %s" % (got, want)


def test_cap_actually_binds():
    """上限必须真的能触顶：base=9,000,000 分、完成率 ≥120% 时 5% = 450,000 > 300,000。"""
    inp = {"base_fen": 9000000, "quarter_paid_fen": 2000000,
           "quarter_target_fen": 1000000, "kind": "new"}
    tr = RP.build_trace(inp)
    kind_amt = [s for s in tr if s["code"] == "KIND"][0]["out"]["amount_fen"]
    cap_step = [s for s in tr if s["code"] == "CAP"][0]["out"]
    assert kind_amt == 450000, "KIND 步应为 9,000,000 × 5% = 450,000，实得 %s" % kind_amt
    assert cap_step["capped"] is True, "该输入必须触顶"
    assert cap_step["amount_fen"] == 300000, "触顶后应为 300000，实得 %s" % cap_step["amount_fen"]
    # 反向对照：不触顶时 capped 必须为 False（防「一律截断」也能通过）
    small = RP.build_trace({"base_fen": 100000, "quarter_paid_fen": 2000000,
                            "quarter_target_fen": 1000000, "kind": "new"})
    sc = [s for s in small if s["code"] == "CAP"][0]["out"]
    assert sc["capped"] is False and sc["amount_fen"] == 5000


def test_kind_factors_are_distinct():
    """三种业务类型系数两两不同，且比例精确（新签 100% / 续约 50% / 转介绍 80%）。"""
    def amt(kind):
        tr = RP.build_trace({"base_fen": 1000000, "quarter_paid_fen": 2000000,
                             "quarter_target_fen": 1000000, "kind": kind})
        return [s for s in tr if s["code"] == "KIND"][0]["out"]["amount_fen"]
    a, b, c = amt("new"), amt("renew"), amt("referral")
    assert (a, b, c) == (50000, 25000, 40000), "系数不符：new=%s renew=%s referral=%s" % (a, b, c)
    assert len({a, b, c}) == 3, "三种类型必须有区分度"


def test_rate_bp_is_exact_integer_division():
    """完成率按整数除法取 bp：done=333, target=1000 → 3330bp（不是 3333，也不加 1）。"""
    tr = RP.build_trace({"base_fen": 100000, "quarter_paid_fen": 333,
                         "quarter_target_fen": 1000, "kind": "new"})
    tier = [s for s in tr if s["code"] == "TIER"][0]["out"]
    assert tier["rate_bp"] == 3330, "rate_bp 应为 3330，实得 %s" % tier["rate_bp"]
    tr2 = RP.build_trace({"base_fen": 100000, "quarter_paid_fen": 800,
                          "quarter_target_fen": 1000, "kind": "new"})
    assert [s for s in tr2 if s["code"] == "TIER"][0]["out"]["rate_bp"] == 8000
    assert [s for s in tr2 if s["code"] == "TIER"][0]["out"]["tier"] == 2


def test_explain_is_readable():
    """可读说明必须逐步骤出人话，且含具体数值（工单点名要「可读说明文本」）。"""
    # 用 new：9,000,000 × 5% = 450,000 > 上限 300,000 才触顶。
    # （renew 会再乘 50% 变成 225,000，反而触不到顶 —— 这个错我第一版就犯了。）
    tr = RP.build_trace({"base_fen": 9000000, "quarter_paid_fen": 2000000,
                         "quarter_target_fen": 1000000, "kind": "new"})
    txt = RP.explain(tr)
    assert txt and len(txt.splitlines()) == 6, "说明应为 6 行，实得 %s" % len(txt.splitlines())
    for kw in ("档", "%", "系数", "上限", "取整", "分"):
        assert kw in txt, "说明里缺少『%s』：\n%s" % (kw, txt)
    assert "已截断" in txt, "触顶时必须写出「已截断」"


def test_params_json_matches_engine():
    """data/params.json 是给买家核对的口径副本，必须与代码里的常量逐项一致。"""
    import json
    p = os.path.join(HERE, "data", "params.json")
    d = json.load(open(p, encoding="utf-8"))
    assert tuple(d["tier_edges_bp"]) == RP.TIER_EDGES_BP
    assert tuple(d["tier_rates_bp"]) == RP.TIER_RATES_BP
    assert d["kind_factor_bp"] == RP.KIND_FACTOR_BP
    assert d["cap_fen"] == RP.CAP_FEN
    assert d["half_up_rounding"] == RP.HALF_UP_ROUNDING
    assert d["trace_steps"] == len(RP.TRACE_ORDER)
