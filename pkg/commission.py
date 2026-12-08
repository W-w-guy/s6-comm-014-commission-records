# -*- coding: utf-8 -*-
"""提成计算引擎 + 12 个签约场景示例（全部虚构数据，仅用于本单交付）。

口径（均为虚构值，取自工单描述；工单未给的两项已单独标注）：
  季度目标完成率阶梯（左闭右开）：0~80% → 2%；80~100% → 3%；100~120% → 4%；≥120% → 5%
    左闭右开意味着恰好 80% 落第二档（3%）、恰好 100% 落第三档（4%），不是上一档。
  业务类型系数：新签 1.0；续约 0.5（工单：按新签比例的 50%）；转介绍 0.8【工单未给，本包取虚构值】
  多人协作：按分摊比例（各业务员占比之和为 100%）
  回款：按实收比例计提 —— 提成基数取实收金额（分），未回款部分不计
  退租扣回：入驻 ≤ 6 个月扣回 100%；6 < 入驻月数 ≤ 12 扣回 50%；> 12 个月不扣回
  单笔上限：300000 分（¥3,000.00）【工单未给具体数值，本包取虚构值】，超出部分截断
  两种累进方式：
    full   全额累进：整笔按「本笔完成后所处档位」的单一比例
    excess 超额累进：把本笔金额按季度目标的分段边界切开，各段分别按对应比例
  跨季度回款：默认按**回款所在季度**的完成率归档（工单口径）
金额一律以「分」为整数；中间用 Fraction 精确运算，避免浮点误差。
"""
from fractions import Fraction as F

TIERS = [(F(80, 100), F(2, 100)), (F(100, 100), F(3, 100)),
         (F(120, 100), F(4, 100)), (None, F(5, 100))]
BIZ = {"新签": F(1), "续约": F(1, 2), "转介绍": F(8, 10)}
CLAW = [(6, F(1)), (12, F(1, 2))]
CAP_CENTS = 300000


def tier_of(rate):
    """按左闭右开查档：返回 (档位编号 1~4, 该档比例)。"""
    for i, (ub, p) in enumerate(TIERS, 1):
        if ub is None or rate < ub:
            return i, p
    return len(TIERS), TIERS[-1][1]


def tier_bounds():
    """返回四档的区间文字（左闭右开）。"""
    return ["0% ≤ 完成率 < 80%", "80% ≤ 完成率 < 100%",
            "100% ≤ 完成率 < 120%", "完成率 ≥ 120%"]


def half_up(x):
    return int((x + F(1, 2)) // 1)


def claw_ratio(months_after_sign):
    """入驻月数 → 扣回比例。None 表示未退租。"""
    if months_after_sign is None:
        return F(0)
    for ub, r in CLAW:
        if months_after_sign <= ub:
            return r
    return F(0)


def excess_parts(done_before, amount, target):
    """超额累进：把 amount 按 target 的分段边界切开，返回 [(起, 止, 比例)]。"""
    bounds = [F(0), F(80, 100) * target, F(100, 100) * target, F(120, 100) * target]
    segs = []
    lo, hi = done_before, done_before + amount
    edges = bounds + [None]
    for i in range(len(bounds)):
        a = edges[i]
        b = edges[i + 1]
        s = max(lo, a)
        e = hi if b is None else min(hi, b)
        if e > s:
            segs.append((s, e, TIERS[i][1]))
    return segs


def evaluate(c):
    """返回本示例的完整期望值（金额单位：分）。"""
    recv = c["rent"] * c["months"]                    # 应收
    paid = c["paid"]                                  # 实收
    rate = F(paid, recv) if recv else F(0)            # 回款比例
    target = c["target"]
    done = c["done_before"]
    finished = done + paid
    fin_rate = F(finished, target) if target else F(0)

    if c["mode"] == "full":
        idx, p = tier_of(fin_rate)
        base = F(paid) * p
        detail = [("整笔", 0, paid, str(p))]
    else:
        segs = excess_parts(done, paid, target)
        idx, _ = tier_of(fin_rate)
        base = sum((F(e - s) * p for s, e, p in segs), F(0))
        detail = [(str(i + 1), int(s), int(e), str(p)) for i, (s, e, p) in enumerate(segs)]
        base = base

    biz = BIZ[c["biz"]]
    share = F(c.get("share_pct", 100), 100)
    gross = base * biz * share
    gross_i = half_up(gross)
    capped = min(gross_i, CAP_CENTS)
    claw = claw_ratio(c.get("left_after_months"))
    claw_amt = half_up(capped * claw)
    net = capped - claw_amt
    return dict(
        receivable=recv, paid=paid, collect_ratio=str(rate),
        finished_amount=finished, finish_ratio="%.4f" % float(fin_rate),
        tier=idx, tier_band=tier_bounds()[idx - 1],
        base_raw=str(base), base_cents=half_up(base),
        detail=detail, biz_factor=str(biz), share_factor=str(share),
        gross_cents=gross_i, capped_cents=capped, capped=(gross_i > CAP_CENTS),
        claw_ratio=str(claw), claw_cents=claw_amt, commission=net,
        status="正常" if net >= 0 else "异常",
    )


CATS = [
    ("C01", "新签全额累进"),
    ("C02", "新签超额累进"),
    ("C03", "完成率恰好 80% 与恰好 100% 的临界（左闭右开落档）"),
    ("C04", "续约按新签比例的 50% 折算"),
    ("C05", "两人 60% / 40% 分摊"),
    ("C06", "转介绍业务类型"),
    ("C07", "部分回款按实收比例计提"),
    ("C08", "入驻 4 个月退租全额扣回"),
    ("C09", "入驻 9 个月退租扣回 50%"),
    ("C10", "单笔触达上限被截断"),
    ("C11", "跨季度回款（默认按回款所在季度完成率）"),
]


CASES = [
    dict(id="P01", cats=["C01"], agent="业务员 A", biz="新签", mode="full",
         rent=200000, months=3, paid=600000, target=5000000, done_before=2000000,
         share_pct=100, signed_quarter="2026Q1", paid_quarter="2026Q1",
         scene="业务员 A 新签 3 个月合同（月租 ¥2,000），全额回款；季度目标 ¥50,000，本笔前已完成 ¥20,000"),
    dict(id="P02", cats=["C02"], agent="业务员 B", biz="新签", mode="excess",
         rent=250000, months=4, paid=1000000, target=5000000, done_before=3800000,
         share_pct=100, signed_quarter="2026Q1", paid_quarter="2026Q1",
         scene="业务员 B 新签 4 个月合同（月租 ¥2,500），全额回款；本笔前已完成 ¥38,000，本笔跨 80% 边界"),
    dict(id="P03", cats=["C03"], agent="业务员 C", biz="新签", mode="full",
         rent=250000, months=2, paid=500000, target=5000000, done_before=3500000,
         share_pct=100, signed_quarter="2026Q2", paid_quarter="2026Q2",
         scene="业务员 C 新签 2 个月合同；本笔后完成率**恰好 80%**，验证左闭右开落第二档"),
    dict(id="P04", cats=["C03"], agent="业务员 D", biz="新签", mode="excess",
         rent=250000, months=2, paid=500000, target=5000000, done_before=4500000,
         share_pct=100, signed_quarter="2026Q2", paid_quarter="2026Q2",
         scene="业务员 D 新签 2 个月合同；本笔后完成率**恰好 100%**，验证分段边界不越档"),
    dict(id="P05", cats=["C04"], agent="业务员 E", biz="续约", mode="full",
         rent=300000, months=12, paid=3600000, target=5000000, done_before=3000000,
         share_pct=100, signed_quarter="2026Q3", paid_quarter="2026Q3",
         scene="业务员 E 续约 12 个月（月租 ¥3,000），全额回款；本笔后完成率 132%，落第四档"),
    dict(id="P06", cats=["C05"], agent="业务员 A（主）+ 业务员 F", biz="新签", mode="full",
         rent=400000, months=6, paid=2400000, target=5000000, done_before=1000000,
         share_pct=60, signed_quarter="2026Q1", paid_quarter="2026Q1",
         scene="业务员 A 与 F 协作新签，分摊 60% / 40%；本示例计算 A 的 60% 部分"),
    dict(id="P07", cats=["C06"], agent="业务员 G", biz="转介绍", mode="full",
         rent=260000, months=8, paid=2080000, target=5000000, done_before=2400000,
         share_pct=100, signed_quarter="2026Q2", paid_quarter="2026Q2",
         scene="业务员 G 的转介绍业务（系数 0.8，工单未给、本包虚构）"),
    dict(id="P08", cats=["C07"], agent="业务员 H", biz="新签", mode="full",
         rent=350000, months=12, paid=2100000, target=5000000, done_before=1000000,
         share_pct=100, signed_quarter="2026Q3", paid_quarter="2026Q3",
         scene="业务员 H 新签 12 个月合同（应收 ¥42,000），只回款 ¥21,000（50%），按实收计提"),
    dict(id="P09", cats=["C08"], agent="业务员 I", biz="新签", mode="full",
         rent=200000, months=12, paid=2400000, target=5000000, done_before=2000000,
         share_pct=100, signed_quarter="2026Q1", paid_quarter="2026Q1",
         left_after_months=4,
         scene="业务员 I 新签 12 个月合同，入驻 **4 个月**后退租 → 扣回 100%，实发 0"),
    dict(id="P10", cats=["C09"], agent="业务员 J", biz="新签", mode="full",
         rent=220000, months=24, paid=5280000, target=5000000, done_before=3000000,
         share_pct=100, signed_quarter="2026Q2", paid_quarter="2026Q2",
         left_after_months=9,
         scene="业务员 J 新签 24 个月合同，入驻 **9 个月**后退租 → 扣回 50%"),
    dict(id="P11", cats=["C10"], agent="业务员 K", biz="新签", mode="full",
         rent=500000, months=24, paid=12000000, target=5000000, done_before=6000000,
         share_pct=100, signed_quarter="2026Q3", paid_quarter="2026Q3",
         scene="业务员 K 大单 24 个月（月租 ¥5,000），毛提成超过单笔上限 ¥3,000 被截断"),
    dict(id="P12", cats=["C11"], agent="业务员 L", biz="新签", mode="full",
         rent=180000, months=6, paid=1080000, target=5000000, done_before=3750000,
         share_pct=100, signed_quarter="2026Q1", paid_quarter="2026Q2",
         scene="业务员 L 的合同在 2026Q1 签、2026Q2 回款；默认按**回款所在季度**完成率归档"),
]

COLS = [
    "example_id", "scene", "agent", "biz", "mode", "rent", "months", "receivable", "paid",
    "target", "done_before", "share_pct", "signed_quarter", "paid_quarter", "left_after_months",
    "expected_finish_ratio", "expected_tier", "expected_tier_band", "expected_biz_factor",
    "expected_share_factor", "expected_base_cents", "expected_gross_cents",
    "expected_capped_cents", "expected_capped", "expected_claw_ratio", "expected_claw_cents",
    "expected_commission", "expected_status", "expected_note",
]


def case_id(c):
    return c["id"]


def cats_of(c):
    return c["cats"]


def _note(c, e):
    if c.get("left_after_months") is not None:
        m = c["left_after_months"]
        rule = "≤6 个月扣回 100%" if m <= 6 else ("6~12 个月扣回 50%" if m <= 12 else "不扣回")
        return ("入驻 %d 个月退租，按「%s」扣回 %d 分，实发 %d 分"
                % (m, rule, e["claw_cents"], e["commission"]))
    if e["capped"]:
        return "毛提成 %d 分超过单笔上限 %d 分，截断到 %d 分（少发 %d 分）" % (
            e["gross_cents"], CAP_CENTS, e["capped_cents"], e["gross_cents"] - e["capped_cents"])
    if c["signed_quarter"] != c["paid_quarter"]:
        return "签约 %s、回款 %s，按回款季度 %s 的完成率归档" % (
            c["signed_quarter"], c["paid_quarter"], c["paid_quarter"])
    if c["mode"] == "excess":
        return "超额累进：本笔按分段边界切开，共 %d 段" % len(e["detail"])
    return "全额累进：整笔按第 %d 档 %s 计" % (e["tier"], _pct(e))


def _pct(e):
    for i, (ub, p) in enumerate(TIERS, 1):
        if i == e["tier"]:
            return "%.0f%%" % (float(p) * 100)
    return "?"


def row_of(c):
    e = evaluate(c)
    r = dict(example_id=c["id"], scene=c["scene"], agent=c["agent"], biz=c["biz"],
             mode=c["mode"], rent=c["rent"], months=c["months"], receivable=e["receivable"],
             paid=c["paid"], target=c["target"], done_before=c["done_before"],
             share_pct=c.get("share_pct", 100), signed_quarter=c["signed_quarter"],
             paid_quarter=c["paid_quarter"],
             left_after_months=("" if c.get("left_after_months") is None
                                else c["left_after_months"]))
    for k in ("finish_ratio", "tier", "tier_band", "biz_factor", "share_factor",
              "base_cents", "gross_cents", "capped_cents", "capped", "claw_ratio",
              "claw_cents", "commission", "status"):
        r["expected_" + k] = e[k]
    r["expected_note"] = _note(c, e)
    return {k: r[k] for k in COLS}
