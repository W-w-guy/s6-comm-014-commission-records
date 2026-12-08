# -*- coding: utf-8 -*-
"""AC3：5 万条虚构记录下 P95 ≤ 500ms（压测截图）。

口径（写死，压测脚本 tools/loadtest.py 与本测试一致）：
  · 预热 20 次不计入；正式 200 次；每次都发同一条筛选（period 区间 + 分页）
  · P95 取升序第 int(200*0.95)-1 = 189 个（0 起），不是平均值
  · 预算 500ms；分数报告写 docs/perf.json（运行产物，不进 SHA256SUMS）
边界与反证：
  · 断言必须比 P95，不能比平均值——平均值会被少量快样本拉低、掩盖长尾（板上 #2109 教训）
  · 同时断言 min ≤ p50 ≤ p95 ≤ max，防把分位数冒充平均值
  · 记录数断言 == 50000，防在空库上「很快」
"""
import json
import os
import statistics
import time

H = {"X-Staff-Id": "sf-004", "X-Role": "finance", "X-Site-Id": "st-a1"}
BUDGET_MS = 500.0
# ★ 2026-12-08：正式读数是 200 次（工单口径，写死）。但注入/变异轮次只需判断
#   「校验链会不会变红」，跑 200 次纯属浪费（单轮 100 秒）。用环境变量降采样，
#   默认仍是 200 —— 交付读数永远走默认值，降采样只在自检工具的快速模式里出现。
WARMUP = 20
RUNS = int(os.environ.get("COMMISSION_PERF_RUNS", "200"))
PARAMS = {"period_from": "2026-01", "period_to": "2026-12",
          "status": "computed", "page_size": 100}


def test_fifty_thousand_rows_seeded(client, seeded):
    """★ 断言必须分开两件事：全库规模 == 50000，与接口可见规模 == 本会所份额。

    第一版直接断言接口 total == 50000，实得 33261 就红了 —— 那不是缺陷，
    而是 finance 角色只应看到本会所（st-a1）的记录。把「数据范围」和
    「数据规模」混在一个断言里，会把正确实现判成错误。
    """
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    import store as ST
    with Session(seeded) as s:
        allrows = s.scalar(select(func.count()).select_from(ST.Record))
        # 与接口同口径：软删除记录不参与可见规模（否则本会所份额会被高估 50 条）
        mine = s.scalar(select(func.count()).select_from(ST.Record)
                        .where(ST.Record.site_id == "st-a1", ST.alive()))
    assert allrows == 50000, "全库记录数应为 50000，实得 %s" % allrows
    d = client.get("/api/admin/commission/records", params={"page_size": 1}, headers=H).json()["data"]
    assert d["total"] == mine, "接口可见 %s != 本会所 %s（数据范围应生效）" % (d["total"], mine)
    assert 0 < mine < allrows, "本会所份额应小于全库，否则数据范围没生效"


def test_p95_under_budget(client):
    for _ in range(WARMUP):
        assert client.get("/api/admin/commission/records", params=PARAMS, headers=H).status_code == 200
    samples = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        r = client.get("/api/admin/commission/records", params=PARAMS, headers=H)
        samples.append((time.perf_counter() - t0) * 1000.0)
        assert r.status_code == 200, r.text
    s = sorted(samples)
    p50 = s[len(s) // 2]
    p95 = s[int(len(s) * 0.95) - 1]
    mean = statistics.fmean(samples)
    assert min(s) <= p50 <= p95 <= max(s), "分位数关系不成立，说明统计口径错"
    assert mean >= 0
    rep = {"rows": 50000, "warmup": WARMUP, "runs": RUNS, "budget_ms": BUDGET_MS,
           "runs_default": 200, "downsampled": RUNS != 200,
           "min_ms": round(min(s), 2), "p50_ms": round(p50, 2), "p95_ms": round(p95, 2),
           "mean_ms": round(mean, 2), "max_ms": round(max(s), 2),
           "params": PARAMS}
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "docs", "perf.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("[AC3] rows=%d runs=%d p50=%.2fms p95=%.2fms budget=%.0fms"
          % (rep["rows"], RUNS, p50, p95, BUDGET_MS))
    assert p95 <= BUDGET_MS, "P95 %.2fms 超预算 %.0fms" % (p95, BUDGET_MS)
