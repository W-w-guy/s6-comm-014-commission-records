# -*- coding: utf-8 -*-
"""提成记录的 trace 构造与重放校验（本单核心，engine_rel 指向本文件）。

为什么把口径集中成常量：变异测试只能改这一个文件（kitlib/mutate 的 engine_rel），
散落在 api/store 里的判定改不到，会表现为「锚点没命中」而不是「没抓到」。
所以下面的**每个可判缺点都是一行赋值**，且各有一个变异体指向它。

金额一律整数分；比例用 bp（万分之一）避免浮点。
"""
from fractions import Fraction as F

# ---- 可判定的行为开关（变异锚点，一行一个） ----
TRACE_ORDER = ("BASE", "TIER", "KIND", "CAP", "ROUND", "SUM")   # trace 步骤顺序
TIER_EDGES_BP = (8000, 10000, 12000)          # 阶梯上界（左闭右开），单位 bp
TIER_RATES_BP = (200, 300, 400, 500)          # 四档比例，单位 bp
KIND_FACTOR_BP = {"new": 10000, "renew": 5000, "referral": 8000}
CAP_FEN = 300000                              # 单笔上限（¥3,000.00）
HALF_UP_ROUNDING = True                       # 取整方式：True=四舍五入，False=截断
DIFF_STRICT = True                            # 重放比对是否严格相等（False 则允许 1 分误差）
SUPERSEDE_CHAIN_MAX = 20                      # 记录链最多回溯层数
REPLAY_READ_ONLY = True                       # 重放不得修改记录（False 时故意写回，用于反证）

STEP_DESC = {
    "BASE": "提成基数 = 回款实收金额（分）",
    "TIER": "按季度完成率所处档位取比例（左闭右开）",
    "KIND": "乘业务类型系数（新签 100% / 续约 50% / 转介绍 80%）",
    "CAP": "超出单笔上限则截断",
    "ROUND": "取整到分（四舍五入）",
    "SUM": "累加到本期合计",
}


def _half_up(num, den):
    """num/den 四舍五入到整数（全整数运算，不碰 float）。"""
    if not HALF_UP_ROUNDING:
        return num // den                      # 截断（变异 M2 的目标）
    return (2 * num + den) // (2 * den)


def tier_of(rate_bp):
    """完成率(bp) → (档位 1~4, 比例 bp)。左闭右开：恰好 8000 落第 2 档。"""
    for i, ub in enumerate(TIER_EDGES_BP):
        if rate_bp < ub:
            return i + 1, TIER_RATES_BP[i]
    return len(TIER_RATES_BP), TIER_RATES_BP[-1]


def build_trace(inp):
    """由**输入**确定性生成 trace。输入字段全为整数/字符串，可持久化、可重放。

    inp = {base_fen, quarter_paid_fen, quarter_target_fen, kind}
    """
    base = int(inp["base_fen"])
    target = int(inp["quarter_target_fen"]) or 1
    done = int(inp["quarter_paid_fen"])
    rate_bp = done * 10000 // target
    idx, p_bp = tier_of(rate_bp)
    steps = {}
    steps["BASE"] = {"in": {"base_fen": base}, "out": {"base_fen": base}}
    steps["TIER"] = {"in": {"quarter_paid_fen": done, "quarter_target_fen": target},
                     "out": {"rate_bp": rate_bp, "tier": idx, "tier_rate_bp": p_bp}}
    kind_bp = KIND_FACTOR_BP.get(inp.get("kind", "new"), 10000)
    after_kind = _half_up(base * p_bp * kind_bp, 10000 * 10000)
    steps["KIND"] = {"in": {"base_fen": base, "tier_rate_bp": p_bp, "kind_bp": kind_bp},
                     "out": {"amount_fen": after_kind}}
    capped = min(after_kind, CAP_FEN)
    steps["CAP"] = {"in": {"amount_fen": after_kind, "cap_fen": CAP_FEN},
                    "out": {"amount_fen": capped, "capped": after_kind > CAP_FEN}}
    rounding = "half_up" if HALF_UP_ROUNDING else "trunc"
    steps["ROUND"] = {"in": {"amount_fen": capped},
                      "out": {"amount_fen": capped, "rounding": rounding}}
    steps["SUM"] = {"in": {"amount_fen": capped}, "out": {"amount_fen": capped}}
    return [dict(seq=i + 1, code=c, desc=STEP_DESC[c], **steps[c])
            for i, c in enumerate(TRACE_ORDER)]


def replay(stored_trace, inp):
    """用当前口径重算 trace，与存量 trace 逐步比对。

    返回 {"consistent": bool, "steps": n, "first_diff": {...}|None}
    不修改任何东西（REPLAY_READ_ONLY=True 时连写回都不做；False 仅供反证）。
    """
    fresh = build_trace(inp)
    n = min(len(fresh), len(stored_trace))
    for i in range(n):
        a, b = fresh[i], stored_trace[i]
        if a["code"] != b.get("code"):
            return {"consistent": False, "steps": n,
                    "first_diff": {"seq": i + 1, "code": b.get("code"),
                                   "field": "code",
                                   "stored": b.get("code"), "recomputed": a["code"]}}
        for side in ("out",):
            for k, va in a[side].items():
                vb = (b.get(side) or {}).get(k)
                same = (va == vb) if DIFF_STRICT else (
                    isinstance(va, int) and isinstance(vb, int) and abs(va - vb) <= 1)
                if not same:
                    return {"consistent": False, "steps": n,
                            "first_diff": {"seq": i + 1, "code": a["code"],
                                           "field": k, "stored": vb, "recomputed": va}}
    if len(fresh) != len(stored_trace):
        return {"consistent": False, "steps": n,
                "first_diff": {"seq": n + 1, "code": "-", "field": "step_count",
                               "stored": len(stored_trace), "recomputed": len(fresh)}}
    return {"consistent": True, "steps": n, "first_diff": None}


def explain(trace):
    """把 trace 译成可读中文说明（详情接口用）。"""
    out = []
    for s in trace:
        o = s.get("out") or {}
        if s["code"] == "TIER":
            out.append("第 %d 档：完成率 %.2f%% → 比例 %.2f%%"
                       % (o.get("tier", 0), (o.get("rate_bp") or 0) / 100.0,
                          (o.get("tier_rate_bp") or 0) / 100.0))
        elif s["code"] == "KIND":
            # ★ 2026-12-08 修：kind_bp 在 **in** 里，不在 out 里。原来从 out 取，
            #   恒得 None → 打印「业务类型系数 0%」，给买家看的说明直接是错的。
            #   是 test_explain_is_readable 抓出来的（断言里要求出现『系数』的具体数值）。
            out.append("业务类型系数 %.0f%% → 金额 %d 分"
                       % ((s.get("in", {}).get("kind_bp") or 0) / 100.0,
                          o.get("amount_fen") or 0))
        elif s["code"] == "CAP":
            out.append("单笔上限 %d 分%s → %d 分"
                       % (CAP_FEN, "（已截断）" if o.get("capped") else "（未触顶）",
                          o.get("amount_fen") or 0))
        elif s["code"] == "ROUND":
            out.append("取整方式 %s → %d 分" % (o.get("rounding"), o.get("amount_fen") or 0))
        else:
            out.append("%s → %d 分" % (s["desc"], o.get("amount_fen") or o.get("base_fen") or 0))
    return "\n".join(out)
