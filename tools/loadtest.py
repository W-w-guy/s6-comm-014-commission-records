# -*- coding: utf-8 -*-
"""压测脚本：真起 uvicorn，用 httpx 打 200 次，出 docs/perf.json 与压测截图。

为什么不用 TestClient 了事：AC3 点名「压测脚本与截图」，买家要看到的是
**真实 HTTP 服务** 的延迟，而不是进程内调用。两者都留：
  · tests/test_ac3_perf.py（TestClient）证明「端到端功能正确 + 在预算内」；
  · 本脚本（真实 HTTP + 5 万条）产出截图，是给验收人看的证据。

用法：
    python tools/loadtest.py --url <COMMISSION_DATABASE_URL> [--port 8099] [--runs 200]
不传 --url 时自动起内嵌 PG（pgserver）并灌 5 万条。
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pkg"), )

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
H = {"X-Staff-Id": "sf-004", "X-Role": "finance", "X-Site-Id": "st-a1"}
PARAMS = {"period_from": "2026-01", "period_to": "2026-12",
          "status": "computed", "page_size": 100}
BUDGET = 500.0


def _wait(url, secs=60):
    import httpx
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            httpx.get(url, timeout=2.0)
            return True
        except Exception:
            try:
                httpx.get(url, timeout=2.0)  # 401/422 也算起来了
            except Exception:
                time.sleep(0.4)
    return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("COMMISSION_DATABASE_URL"))
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--reset", action="store_true", help="清库重灌（默认复用已有 5 万条）")
    a = ap.parse_args(argv)

    import pgserver
    srv = None
    if not a.url:
        pgdir = os.path.join(HERE, "_pgdata2354")
        os.makedirs(pgdir, exist_ok=True)
        pidf = os.path.join(pgdir, "postmaster.pid")
        if os.path.exists(pidf):
            alive = False
            try:
                pid = int(open(pidf).readline().strip())
                os.kill(pid, 0)
                alive = True
            except Exception:
                alive = False
            if not alive:
                os.remove(pidf)
        srv = pgserver.get_server(pgdir)          # 必须留引用，否则 PG 会停服
        a.url = srv.get_uri()
    os.environ["COMMISSION_DATABASE_URL"] = a.url

    import store as ST
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    eng = ST.get_engine(a.url)
    if a.reset:
        ST.reset_schema(eng)
    else:
        ST.ensure_schema(eng)
    with Session(eng) as s:
        n = s.scalar(select(func.count()).select_from(ST.Record)) or 0
    if n == 0:
        from tools.seed import build
        with Session(eng) as s:
            s.bulk_insert_mappings(ST.Record, build(50000))
            s.commit()
    with Session(eng) as s:
        n = s.scalar(select(func.count()).select_from(ST.Record)) or 0
    print("[LOADTEST] seeded rows=%d" % n)

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "pkg.api:app",
                             "--host", "127.0.0.1", "--port", str(a.port), "--log-level", "warning"],
                            cwd=HERE, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        base = "http://127.0.0.1:%d" % a.port
        url = base + "/api/admin/commission/records"
        if not _wait(url):
            print("[FAIL] 服务没起来")
            return 1
        import httpx
        with httpx.Client(timeout=30.0) as c:
            r = c.get(url, params={"page_size": 1}, headers=H)
            if r.status_code != 200:
                print("[FAIL] 首请求 %s %s" % (r.status_code, r.text[:200]))
                return 1
            for _ in range(20):                       # 预热不计入
                c.get(url, params=PARAMS, headers=H)
            samples = []
            for _ in range(a.runs):
                t0 = time.perf_counter()
                rr = c.get(url, params=PARAMS, headers=H)
                samples.append((time.perf_counter() - t0) * 1000.0)
                assert rr.status_code == 200, rr.text[:200]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()

    s = sorted(samples)
    rep = {"rows": int(n), "warmup": 20, "runs": a.runs, "budget_ms": BUDGET,
           "min_ms": round(min(s), 2), "p50_ms": round(s[len(s) // 2], 2),
           "p95_ms": round(s[int(len(s) * 0.95) - 1], 2),
           "mean_ms": round(statistics.fmean(s), 2), "max_ms": round(max(s), 2),
           "params": PARAMS,
           "transport": "real http (uvicorn + httpx)", "port": a.port}
    os.makedirs(os.path.join(HERE, "docs"), exist_ok=True)
    with open(os.path.join(HERE, "docs", "perf_http.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("[LOADTEST] rows=%d runs=%d p50=%.2fms p95=%.2fms mean=%.2fms max=%.2fms budget=%.0fms"
          % (rep["rows"], a.runs, rep["p50_ms"], rep["p95_ms"], rep["mean_ms"],
             rep["max_ms"], BUDGET))
    _shoot(rep, samples)
    if srv is not None:
        pass                                       # pgserver 由进程退出回收
    return 0 if rep["p95_ms"] <= BUDGET else 2


def _cjk_font():
    """挑一个能显示中文的字体；一个都没有就返回 None（改出英文标签，绝不出豆腐块）。"""
    from matplotlib import font_manager as fm
    have = {f.name for f in fm.fontManager.ttflist}
    for name in ("Microsoft YaHei", "SimHei", "Noto Sans SC", "Noto Sans CJK SC",
                 "WenQuanYi Zen Hei", "Source Han Sans SC", "SimSun", "DengXian"):
        if name in have:
            return name
    return None


def _shoot(rep, samples):
    """出压测截图：左侧延迟分布直方图，右侧关键读数条形。

    ★ 中文字形缺失会画成豆腐块，图看着像坏了。所以先探字体：有 CJK 用中文，
      没有就整张图改英文标签 —— 宁可英文可读，不要中文不可读。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    font = _cjk_font()
    if font:
        plt.rcParams["font.sans-serif"] = [font, "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    L = (lambda zh, en: zh) if font else (lambda zh, en: en)

    out = os.path.join(HERE, "docs", "shots")
    os.makedirs(out, exist_ok=True)
    fig, ax = plt.subplots(1, 2, figsize=(10, 4.0), dpi=110)
    ax[0].hist(samples, bins=24, color="#4C78A8", edgecolor="white")
    ax[0].axvline(rep["p95_ms"], color="#E45756", lw=1.6,
                  label="P95 = %.2f ms" % rep["p95_ms"])
    ax[0].axvline(rep["budget_ms"], color="#54A24B", ls="--", lw=1.6,
                  label=L("预算 %.0f ms" % rep["budget_ms"],
                          "budget %.0f ms" % rep["budget_ms"]))
    ax[0].set_title(L("延迟分布  n=%d  rows=%d" % (rep["runs"], rep["rows"]),
                      "Latency distribution  n=%d  rows=%d" % (rep["runs"], rep["rows"])))
    ax[0].set_xlabel(L("每请求耗时 (ms)", "per-request latency (ms)"))
    ax[0].set_ylabel(L("次数", "count"))
    ax[0].legend(fontsize=8)

    names = ["min", "p50", "p95", "mean", "max"]
    vals = [rep["min_ms"], rep["p50_ms"], rep["p95_ms"], rep["mean_ms"], rep["max_ms"]]
    cols = ["#B0B0B0", "#4C78A8", "#E45756", "#F58518", "#9D755D"]
    bars = ax[1].bar(names, vals, color=cols)
    ax[1].axhline(rep["budget_ms"], color="#54A24B", ls="--", lw=1.4,
                  label=L("预算 %.0f ms" % rep["budget_ms"],
                          "budget %.0f ms" % rep["budget_ms"]))
    for b, v in zip(bars, vals):
        ax[1].text(b.get_x() + b.get_width() / 2, v, "%.1f" % v,
                   ha="center", va="bottom", fontsize=8)
    ax[1].set_title(L("关键读数（协议：真实 HTTP / uvicorn）",
                      "Key readings (transport: real HTTP / uvicorn)"))
    ax[1].set_ylabel("ms")
    ax[1].legend(fontsize=8)
    fig.suptitle(L("S6-COMM-014 提成记录查询压测 · 5 万条虚构记录 · AC3 判据 P95 <= %.0f ms"
                   % rep["budget_ms"],
                   "S6-COMM-014 commission-query load test | 50k synthetic rows | "
                   "AC3 budget P95 <= %.0f ms" % rep["budget_ms"]), fontsize=9)
    fig.tight_layout()
    p = os.path.join(out, "loadtest.png")
    fig.savefig(p)
    plt.close(fig)
    print("[LOADTEST] shot -> %s (%d B)  font=%s"
          % (p, os.path.getsize(p), font or "NONE(english labels)"))


if __name__ == "__main__":
    sys.exit(main())
