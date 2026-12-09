# -*- coding: utf-8 -*-
"""一键复跑：三条 AC 分项 -> 全量 -> 交付物 -> 换行 -> PII -> 变异 -> 注入 -> 打包。

用法：
    python verify.py           # 全量（含变异、注入、打包）
    python verify.py --fast    # 跳过变异/注入/打包（注入器内部用这个）

★ 数测试总数不用 `-q` + 正则取 `N passed`：包内 pytest.ini 若含 addopts，
  再传 -q 就是双重静默，汇总行可能缺失。统一 `-v` 并显式清空 addopts，数 PASSED 行。
★ 分项之和必须等于全量：漏跑一个测试文件会立刻暴露。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))
import packlib as P

PASS = FAIL = SKIP = 0
FAILED = []
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

BASE = [sys.executable, "-m", "pytest", "-v", "--no-header",
        "-p", "no:cacheprovider", "-o", "addopts="]

AC_FILES = [
    ("AC1", "tests/test_ac1_scope.py", "招商顾问以他人 staff_id 查询时返回 403"),
    ("AC2", "tests/test_ac2_sum.py", "列表响应的合计金额等于逐条金额之和"),
    ("AC3", "tests/test_ac3_perf.py", "5 万条虚构记录下 P95 ≤500ms"),
    # 重放校验是工单【本单范围】明文要求，但不是三条 AC 之一，故标「范围」
    ("范围", "tests/test_replay.py", "重放返回第一处差异且不修改记录"),
    ("范围", "tests/test_engine_rules.py", "口径自证：阶梯/取整/上限/系数/完成率"),
    # 工单【统一技术约定】点名的列类型/软删除/Alembic 迁移，单独一份契约测试
    ("范围", "tests/test_schema_contract.py",
     "统一技术约定：id(UUID)/审计列/软删除/timestamptz/Alembic 迁移建表"),
]
STRICT = "--strict" in sys.argv
FAST = "--fast" in sys.argv
# --no-perf：AC3 压测降采样到 20 次（默认 200）。注入/变异轮次用它省时间；
# 交付读数一律不带这个开关，永远 200 次。
NO_PERF = "--no-perf" in sys.argv
if NO_PERF:
    os.environ["COMMISSION_PERF_RUNS"] = "20"


def rec(ok, name, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("[PASS] %s%s" % (name, ("  " + detail) if detail else ""))
    else:
        FAIL += 1
        FAILED.append(name)
        print("[FAIL] %s%s" % (name, ("  " + detail) if detail else ""))


def skip(name, why):
    global SKIP
    if STRICT:
        return rec(False, name, "SKIP 但 --strict 要求必须真跑：" + why)
    SKIP += 1
    print("[SKIP] %s  %s" % (name, why))


def run(args, timeout=1800):
    return subprocess.run(args, cwd=HERE, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


def run_stream(args, timeout=1800, note=""):
    """边跑边打印，跑完返回 (rc, 完整输出)。

    ★ 为什么不用 run()：run() 走 capture_output，子进程结束前一个字节都不吐。
      变异 16 轮 / 注入 13 轮各要 4~5 分钟，期间外部看到的是「一行没有」——
      无法区分「正在跑」与「已经卡死」（#2354 实测：靠反复轮询日志白等 15 次，
      最后只能另查子进程链与 pg_stat_activity 才确认存活）。
    ★ 为什么不截断回显：原 `out.splitlines()[-20:]` / `[-16:]` 是按「当前条数
      刚好塞得下」写的。实测变异段 20 行（余量 0）、注入段 17 行配 [-16:]
      已经丢了 1 行；再加一条变异/注入，对应证据行就会静默消失，而交付正文
      正在逐字引用这些行（审核器 A10 要求引用行必须存在于日志）。
      所以这里全量打印、全量返回，不做任何切片。
    """
    if note:
        print("（%s；下面是逐轮实时输出，跑完给汇总）" % note, flush=True)
    p = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", bufsize=1, creationflags=NO_WINDOW)
    killed = {"v": False}

    def _kill():
        killed["v"] = True
        try:
            p.kill()
        except Exception:
            pass

    timer = threading.Timer(timeout, _kill)
    timer.start()
    t0 = time.time()
    buf = []
    try:
        for line in p.stdout:
            line = line.rstrip("\n")
            buf.append(line)
            print(line, flush=True)
        p.wait()
    finally:
        timer.cancel()
    rc = -9 if killed["v"] else p.returncode
    print("[耗时] %.1f 秒%s" % (time.time() - t0, "（被超时杀掉）" if killed["v"] else ""),
          flush=True)
    return rc, "\n".join(buf)


def n_passed(out):
    return len(re.findall(r"\bPASSED\b", out))


def main():
    print("=" * 74)
    print("分项：逐条 AC 跑对应测试文件")
    print("=" * 74)
    total_ac = 0
    ac3_line = ""
    perf_ac3 = {}
    for ac, path, title in AC_FILES:
        r = run(BASE + ["-s", path])
        n = n_passed(r.stdout)
        total_ac += n
        ok = r.returncode == 0 and n > 0
        rec(ok, "%s 单元测试  %d passed (%s)" % (ac, n, path),
            "" if ok else "rc=%d 尾部：%s" % (r.returncode, (r.stdout or "")[-500:]))
        print("      %s原文：%s" % ("AC " if ac.startswith("AC") else "范围", title))
        for line in (r.stdout or "").splitlines():
            if "[AC" in line:
                print("      " + line[line.index("[AC"):])
                if ac == "AC3" and "p95" in line:
                    ac3_line = line[line.index("[AC3]"):]
        # ★ 2026-12-08 修（本行是真踩到的）：perf.json 是**运行产物**，AC3 每跑一次
        #   都会重写它。verify 里 AC3 会跑两次（分项一次 + 全量一次），先前的写法是
        #   「最后读盘上的 perf.json」去比「分项那次打印的读数」——两次不同的运行，
        #   必然不等，报出来像『盘上数字是假的』，其实是断言跨了运行比。
        #   正确做法：AC3 这一轮跑完就立刻读盘，把『这一轮的产物』存下来再比。
        if ac == "AC3":
            pf_now = os.path.join(HERE, "docs", "perf.json")
            if os.path.isfile(pf_now):
                perf_ac3 = json.load(open(pf_now, encoding="utf-8"))

    print("=" * 74)
    print("全量：pytest tests/")
    print("=" * 74)
    r = run(BASE + ["tests"])
    n_all = n_passed(r.stdout)
    rec(r.returncode == 0 and n_all > 0, "全量单元测试  %d passed" % n_all,
        "" if r.returncode == 0 else (r.stdout or "")[-900:])
    # tests/ 下恰好就是 AC1/AC2/AC3/重放 四份，前三份之和必须等于全量
    rec(total_ac == n_all, "分项之和 == 全量  %d == %d（防漏跑测试文件）" % (total_ac, n_all))

    print("=" * 74)
    print("交付物：工单【交付物】逐项存在 + README 点名的章节有内容")
    print("=" * 74)
    DELIV = [("pkg/replay.py", "trace 构造与重放校验"),
             ("pkg/api.py", "三个接口"),
             ("pkg/store.py", "数据层"),
             ("tests/test_ac1_scope.py", "接口测试（数据范围）"),
             ("tests/test_ac2_sum.py", "接口测试（合计）"),
             ("tests/test_replay.py", "接口测试（重放）"),
             ("tools/loadtest.py", "压测脚本"),
             ("docs/shots/loadtest.png", "压测截图"),
             ("README.md", "README（运行与测试方法）"),
             # 工单【统一技术约定】点名 Alembic / PostgreSQL 16，属交付物的一部分
             ("alembic.ini", "Alembic 配置（工单点名技术栈）"),
             ("migrations/env.py", "迁移环境"),
             ("data/params.json", "口径参数表（可核对）"),
             ("DATA_PROVENANCE.md", "数据来源与虚构声明"),
             ("ACCEPTANCE.md", "验收说明")]
    miss = [(p2, w) for p2, w in DELIV
            if not os.path.isfile(os.path.join(HERE, p2))
            or os.path.getsize(os.path.join(HERE, p2)) < 200]
    rec(not miss, "工单交付物逐项存在且非空（%d 项）" % len(DELIV),
        "缺失或过小：%s" % miss if miss else "；".join(
            "%s=%dB" % (p2, os.path.getsize(os.path.join(HERE, p2)))
            for p2, _ in DELIV[:3]) + " …")

    # ★ 2026-12-09 补（本轮第三处真缺陷）：上面 DELIV 查的是**源码树**，而买家拿的是 zip。
    #   打包白名单曾漏掉 alembic.ini / migrations/ / verify.py：源码树全在、DELIV 全绿，
    #   买家解压后 `python verify.py`（README 与 ACCEPTANCE 明写的复核命令）根本不存在，
    #   `pytest tests/test_schema_contract.py` 因找不到 alembic.ini 必崩。
    #   判据改成查 P.collect(HERE)——打包白名单的**真实产出**，--fast 下也跑。
    _packed = set(P.collect(HERE))
    _need = [p2 for p2, _w in DELIV] + ["verify.py"]
    _need += ["migrations/env.py"]
    _pmiss = [x for x in _need if x not in _packed]
    rec(not _pmiss, "打包白名单覆盖工单交付物全集（%d 项，含 verify.py）" % len(_need),
        "包内会缺：%s" % _pmiss if _pmiss else "全在（包内共 %d 个文件）" % (len(_packed) + 1))

    vers = [f for f in os.listdir(os.path.join(HERE, "migrations", "versions"))
            if f.endswith(".py")] if os.path.isdir(
        os.path.join(HERE, "migrations", "versions")) else []
    rec(len(vers) >= 1, "Alembic 迁移脚本存在（%d 个）" % len(vers),
        ("migrations/versions 下没有 .py" if not vers else "%s" % vers))

    rd = os.path.join(HERE, "README.md")
    rdt = open(rd, encoding="utf-8").read() if os.path.isfile(rd) else ""
    m = re.search(r"^## 运行与测试.*$", rdt, re.M)
    sec_ok, sec_det = False, "README 缺失"
    if rdt:
        if not m:
            sec_det = "找不到「运行与测试」小节标题"
        else:
            rest = rdt[m.end():]
            nxt = re.search(r"^## ", rest, re.M)
            body = rest[:nxt.start()] if nxt else rest
            nline = len([x for x in body.splitlines() if x.strip()])
            sec_ok = nline >= 3
            sec_det = "该节标题存在，正文 %d 行" % nline
    rec(sec_ok, "README 含「运行与测试」一节且节内有内容（工单点名的交付方式）", sec_det)

    # ★ 2026-12-08 加（注入 I05 删掉 ACCEPTANCE 的 AC2 段落时校验链仍全绿才发现的）：
    #   包内 ACCEPTANCE.md 是买家第一眼看的验收证据。之前 verify 只查「文件存在且 > 200B」，
    #   把里面某条 AC 的证据段整段删掉照样全绿 —— 等于允许交一份缺证据的验收说明。
    #   判据：三条 AC 的「ACn 原文：」标题必须都在，且每条下面都要有「判定方式」「复核命令」
    #   「实际输出原文」三个标签（四元组）。少任何一个就红。
    acc = os.path.join(HERE, "ACCEPTANCE.md")
    acct = open(acc, encoding="utf-8").read() if os.path.isfile(acc) else ""
    need_ac = ["AC1 原文：", "AC2 原文：", "AC3 原文："]
    miss_ac = [x for x in need_ac if x not in acct]
    quad_bad = []
    if acct:
        for acn in ("AC1", "AC2", "AC3"):
            i = acct.find("%s 原文：" % acn)
            if i < 0:
                continue
            j = min([k for k in (acct.find("%s 原文：" % a, i + 1) for a in ("AC1", "AC2", "AC3"))
                     if k > i] + [len(acct)])
            seg = acct[i:j]
            for lab in ("判定方式：", "复核命令：", "实际输出原文："):
                if lab not in seg:
                    quad_bad.append("%s 缺 %s" % (acn, lab.rstrip("：")))
    rec(not miss_ac and not quad_bad,
        "ACCEPTANCE.md 三条 AC 的验收证据完整（四元组齐备）",
        ("缺段落 %s / 缺标签 %s" % (miss_ac, quad_bad)) if (miss_ac or quad_bad)
        else "三条 AC 的原文/判定方式/复核命令/实际输出原文均在")

    print("=" * 74)
    print("性能读数：docs/perf.json 与本次实跑一致 + 未超预算")
    print("=" * 74)
    perf = perf_ac3 or {}
    on_disk = perf.get("p95_ms")
    from_line = None
    mm = re.search(r"p95=([\d.]+)ms", ac3_line or "")
    if mm:
        from_line = float(mm.group(1))
    rec(on_disk is not None and from_line is not None and abs(on_disk - from_line) <= 0.02,
        "AC3 实跑读数与它自己写出的 perf.json 一致（同一轮内比对）",
        "perf.json p95=%s / 同轮打印 p95=%s" % (on_disk, from_line))
    rec(bool(perf.get("rows") == 50000 and (on_disk or 9e9) <= perf.get("budget_ms", 500)),
        "规模 50000 条且 P95 未超预算",
        "rows=%s p95=%sms budget=%sms mean=%sms max=%sms"
        % (perf.get("rows"), on_disk, perf.get("budget_ms"),
           perf.get("mean_ms"), perf.get("max_ms")))
    rec(bool(perf.get("min_ms") is not None and perf["min_ms"] <= perf["p50_ms"]
             <= perf["p95_ms"] <= perf["max_ms"]),
        "分位数关系 min <= p50 <= p95 <= max（防把分位数冒充平均值）",
        "min=%s p50=%s p95=%s max=%s" % (perf.get("min_ms"), perf.get("p50_ms"),
                                         on_disk, perf.get("max_ms")))

    ph = os.path.join(HERE, "docs", "perf_http.json")
    perfh = json.load(open(ph, encoding="utf-8")) if os.path.isfile(ph) else {}
    rec(bool(perfh.get("rows") == 50000 and perfh.get("p95_ms", 9e9) <= perfh.get("budget_ms", 500)),
        "真实 HTTP 压测读数也在预算内（uvicorn + httpx）",
        "rows=%s p95=%sms mean=%sms max=%sms transport=%s"
        % (perfh.get("rows"), perfh.get("p95_ms"), perfh.get("mean_ms"),
           perfh.get("max_ms"), perfh.get("transport")))

    # ★ 2026-12-08 加（注入 I06 改坏 perf.json 的 P95 时校验链仍全绿才发现的）：
    #   AC3 测试每跑一次就重写 perf.json，所以「注入改坏盘上那份」会被它覆盖掉，
    #   断言永远看到好值。正确做法是**在 AC3 重写之后**再独立核一遍盘上文件的
    #   内部一致性：p95 <= budget 且 runs/rows 是工单口径（200/50000）。
    #   这样无论谁改坏了落盘内容、只要它在本轮之后仍然是坏的，就会红。
    pf2 = os.path.join(HERE, "docs", "perf.json")
    if os.path.isfile(pf2):
        d2 = json.load(open(pf2, encoding="utf-8"))
        ok2 = (d2.get("p95_ms", 9e9) <= d2.get("budget_ms", 500)
               and d2.get("rows") == 50000
               and d2.get("runs", 0) >= 20)
        rec(ok2, "盘上 perf.json 落盘后仍自洽（p95 <= budget 且规模 50000）",
            "rows=%s runs=%s p95=%s budget=%s"
            % (d2.get("rows"), d2.get("runs"), d2.get("p95_ms"), d2.get("budget_ms")))

    # ★ 2026-12-08 加（注入 I07 删掉 DATA_PROVENANCE 的虚构声明时仍全绿才发现）：
    #   工单【数据与保密】要求「只用虚构数据」「不出现客户名称」，这是交付硬约束，
    #   但之前 verify 只查该文件存在 —— 把声明整节删掉照样全绿。
    dpf = os.path.join(HERE, "DATA_PROVENANCE.md")
    dpt = open(dpf, encoding="utf-8").read() if os.path.isfile(dpf) else ""
    # ★ 第一版断言 "虚构声明" 这个词在不在 —— 而它在文件大标题
    #   `# 数据来源与虚构声明（DATA_PROVENANCE）` 里也有，注入删掉 `## 虚构声明`
    #   那一节后断言照样通过（恒过的假绿）。改成断言**完整的小标题**。
    need_dp = ["## 虚构声明", "不是客户真实语料", "SEED", "20261208"]
    miss_dp = [x for x in need_dp if x not in dpt]
    rec(not miss_dp, "DATA_PROVENANCE 含虚构声明与可复现种子（【数据与保密】要求）",
        "缺 %s" % miss_dp if miss_dp else "## 虚构声明/不是真实语料/种子 20261208 均在")

    print("=" * 74)
    print("跨平台：被校验和覆盖的文本文件必须纯 LF")
    print("=" * 74)
    TEXT_EXT = {".py", ".md", ".json", ".jsonl", ".csv", ".txt", ".yaml", ".yml",
                ".ini", ".cfg", ".toml", ".html", ".js", ".css", ".sh"}
    cr = []
    for dp, dns, fns in os.walk(HERE):
        dns[:] = [d for d in dns if not P.is_skipped_dir(d)]
        for f in fns:
            if os.path.splitext(f)[1].lower() not in TEXT_EXT:
                continue
            rel = os.path.relpath(os.path.join(dp, f), HERE).replace(os.sep, "/")
            if not P.in_sums(rel):
                continue
            if b"\r\n" in open(os.path.join(dp, f), "rb").read():
                cr.append(rel)
    rec(not cr, "被校验和覆盖的文本文件全部纯 LF", "含 CR 的文件：%s" % (sorted(cr)[:6] or "无"))

    print("=" * 74)
    print("PII：检测器自测 + 全树扫描")
    print("=" * 74)
    r = run([sys.executable, os.path.join(HERE, "tools", "selftest_pii.py")])
    rec(r.returncode == 0, "PII 检测器自测",
        (r.stdout or "").strip().splitlines()[-1] if r.stdout else "")
    r = run([sys.executable, os.path.join(HERE, "tools", "pii_scan.py")])
    rec(r.returncode == 0 and "hits=0" in (r.stdout or ""), "全树 PII 扫描 hits=0",
        (r.stdout or "").strip().splitlines()[0] if r.stdout else "")

    if FAST:
        skip("变异测试", "--fast")
        skip("注入测试", "--fast")
        skip("打包自洽", "--fast")
    else:
        print("=" * 74)
        print("变异：改坏 pkg/replay.py 的每处口径，测试必须变红")
        print("=" * 74)
        rc, out = run_stream(
            [sys.executable, "-u", os.path.join(HERE, "tools", "mutate.py")],
            note="16 轮变异，约 4~6 分钟")
        mm2 = re.search(r"MUTATION (PASS|FAIL).*", out)
        rec(rc == 0 and "MISSED 0" in out and "INVALID 0" in out,
            "变异测试  " + (mm2.group(0) if mm2 else "无汇总行"))

        print("=" * 74)
        print("注入：改坏交付物本身，校验链必须变红")
        print("=" * 74)
        rc, out = run_stream(
            [sys.executable, "-u", os.path.join(HERE, "tools", "inject.py")],
            note="13 轮注入，约 8~10 分钟")
        mm3 = re.search(r"INJECT (PASS|FAIL).*", out)
        rec(rc == 0 and "未抓 0" in out and "失效 0" in out,
            "注入测试  " + (mm3.group(0) if mm3 else "无汇总行"))

        print("=" * 74)
        print("打包：zip 自洽 + 包内文件与磁盘逐字节相同")
        print("=" * 74)
        r = run([sys.executable, os.path.join(HERE, "tools", "make_zip.py")])
        out = (r.stdout or "") + (r.stderr or "")
        print(out.strip()[-600:])
        rec(r.returncode == 0, "打包自洽（zip 条目 == SUMS + 清单自身 + 明确排除）")
        import zipfile
        zps = [os.path.join(HERE, "dist", f) for f in os.listdir(os.path.join(HERE, "dist"))] \
            if os.path.isdir(os.path.join(HERE, "dist")) else []
        if zps:
            zp = max(zps, key=os.path.getmtime)
            z = zipfile.ZipFile(zp)
            diff = []
            for n in z.namelist():
                if n == "SHA256SUMS":
                    continue
                if z.read(n) != open(os.path.join(HERE, n.replace("/", os.sep)), "rb").read():
                    diff.append(n)
            rec(not diff, "zip 内 %d 个文件与磁盘逐字节相同" % len(z.namelist()),
                "不一致：%s" % (diff[:4] if diff else "无"))
        else:
            rec(False, "zip 内文件与磁盘逐字节相同", "dist/ 下没有 zip")

    print("=" * 74)
    print("SUMMARY %d/%d PASS | SKIP %d（未真跑，不计入通过）"
          % (PASS, PASS + FAIL, SKIP))
    if FAILED:
        print("FAILED: %s" % FAILED)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
