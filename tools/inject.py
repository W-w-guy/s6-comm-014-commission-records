# -*- coding: utf-8 -*-
"""注入测试：改坏**交付物本身**（数据/文档/配置），校验链必须变红。

与 mutate 的分工：mutate 改规则代码，inject 改产物。两者不能互相替代——
「删掉 README 某节」这类缺陷，规则代码全对也照样存在。

规则：
  · 注入前先断言**原件全绿**，否则基线本身是红的、注入没有意义；
  · 每条锚点必须真实存在（第一版 I09 写 `## 维护词表` 而 README 是 `## 怎么维护词表`，
    锚点没命中 → 报 INVALID，而不是「判据没抓到」）；
  · 字节级注入单独一张表：换行符这类改动文本层表达不了（universal newlines 会归一）；
  · 全程临时副本，跑完比对交付树 sha256。
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PY = sys.executable

# (编号, 说明, 相对路径, 原文, 改为)
INJECT = [
    ("I01", "详情接口的可读说明被清空（工单点名要 explain）",
     "pkg/replay.py", '    out = []\n    for s in trace:', '    out = []\n    return ""\n    for s in trace:'),
    ("I02", "把顾问越权判定改成恒放行（AC1 必须红）",
     "pkg/api.py", '        if staff_id and me["role"] == "consultant" and staff_id != me["staff_id"]:',
     '        if False and staff_id and me["role"] == "consultant" and staff_id != me["staff_id"]:'),
    ("I03", "把合计改成只算当前页（AC2 必须红）",
     "pkg/api.py", '            sum_fen = s.scalar(q_sum) or 0',
     '            sum_fen = sum(r.amount_fen for r in s.scalars(q_rows).all())'),
    ("I04", "README 删掉『运行与测试方法』一节（工单点名的交付方式要求）",
     "README.md", "## 运行与测试", "## （本节被删）"),
    # ★ I05 第一版锚点是 "## 验收证据：AC2"（小标题），而 verify 查的是段内四元组标签，
    #   删掉小标题后正文四行仍在，所以校验链照样全绿 —— 锚点选在了「不承载判据的那一行」。
    #   改成直接删掉 AC2 的原文行，这是真删证据。
    ("I05", "ACCEPTANCE 删掉 AC2 的原文行（正文与包内文档必须一致）",
     "ACCEPTANCE.md",
     "AC2 原文：列表响应的合计金额等于逐条金额之和（测试通过）",
     "（AC2 原文行被删）"),
    # ★ I06 第一版注入 docs/perf.json，而 AC3 每跑一次就重写它 —— 注入被被测流程
    #   自己撤销了，校验链永远看到好值（板上「注入不能被生成步骤覆盖」那条的翻版）。
    #   改成注入 docs/perf_http.json：真实 HTTP 压测产物，verify 只读、从不重写。
    ("I06", "真实 HTTP 压测读数的 P95 改成超预算（AC3 判据必须红）",
     "docs/perf_http.json", '"p95_ms": ', '"p95_ms": 9000'),
    ("I07", "数据来源文档删掉虚构声明（【数据与保密】要求）",
     "DATA_PROVENANCE.md", "## 虚构声明", "## （本节被删）"),
    ("I08", "把重放的只读开关关掉（重放会改记录）",
     "pkg/replay.py", "REPLAY_READ_ONLY = True                       # 重放不得修改记录（False 时故意写回，用于反证）",
     "REPLAY_READ_ONLY = False                      # 重放不得修改记录（False 时故意写回，用于反证）"),
    ("I09", "把 page_size 上限从 100 改成 10000（越界校验失效）",
     "pkg/api.py", "MAX_PAGE_SIZE = 100", "MAX_PAGE_SIZE = 10000"),
    ("I10", "把数据范围里的会所过滤去掉（主管能看全会所数据）",
     "pkg/api.py", '            conds.append(Record.site_id == me["site_id"])',
     '            conds.append(Record.site_id.isnot(None))'),

    # ★ 2026-12-09 补（专抓本轮第三处真缺陷）：源码树齐全 ≠ 包内齐全。
    #   I12 删的是**源码树**里的 alembic.ini（DELIV 会红）；本条改的是**打包白名单**，
    #   源码树仍在、DELIV 照样全绿，只有「打包白名单覆盖工单交付物全集」这条能抓。
    #   两种缺陷必须各有各的注入，不能互相替代。
    ("I13", "打包白名单漏掉 alembic.ini（源码树在、买家包内缺）",
     "tools/packlib.py",
     '           "alembic.ini", "verify.py",',
     '           "verify.py",'),
    # ★ 2026-12-08 补：工单【统一技术约定】点名 Alembic。加了迁移目录就必须有
    #   反向测试 —— 否则被人删掉照样全绿，「交付物残缺」没人抓（#2597 的教训）。
    ("I12", "alembic.ini 被删（工单点名 Alembic 迁移，删了就是残交付）",
     "alembic.ini", None, None),
]

# 字节级注入（文本替换表达不了的）
BIN_INJECT = [
    ("I11", "把 data/lexicon.json 的换行改成 CRLF（跨平台校验和必须红）", "data/params.json"),
]


def ensure_shared_db():
    """起（或复用）一个本地 PG，把 DSN 塞进环境变量给各轮 pytest 共用。

    走 tools/pgdev.py：直接 Popen(postgres.exe) 固定端口，绕开 pg_ctl -w。
    不这么做的话：变异 13 轮 + 注入 12 轮，每轮 initdb + 灌 5 万条 ≈ 2 小时；
    而且本机 pg_ctl start -w 永不返回，pgserver 会报 TimeoutExpired。
    """
    url = os.environ.get("COMMISSION_DATABASE_URL")
    if url and "55434" not in url:
        return url, None
    import pgdev
    return pgdev.ensure(), None


def sha_tree(root):
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in ("__pycache__", ".git", "dist", "report",
                                              "_pgdata2354", ".pytest_cache")]
        for f in fns:
            if f.endswith((".pyc", ".zip", ".log")):
                continue
            p = os.path.join(dp, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


class _R(object):
    def __init__(self, rc, out, timed_out=False):
        self.returncode, self.stdout, self.timed_out = rc, out, timed_out


def _run(cwd, env, timeout=300, quick=False):
    """跑一轮校验。quick=True 时用 pytest -x（第一个失败即停）。

    ★ 2026-12-08 两次修正都记在这里：
      1) 原用 subprocess.run(timeout=)，超时抛 TimeoutExpired 后 capture_output 的输出
         **全丢** —— 「卡住」这件事既没被记录也查不出卡在哪条用例。改 Popen + communicate，
         超时 kill 并保留已产生的输出，记 INVALID 且打印尾部。
      2) 900 秒太长（12 条 × 15 分钟 = 3 小时）；注入轮也不必跑完整 verify --fast
         （含 200 次压测 + PII + 交付物检查，约 100 秒/轮）。基线轮跑完整 verify，
         注入轮跑 pytest -x。判定口径不变：必须出现 FAIL/FAILED/ERROR 才算抓到。
    """
    # quick 走 verify --fast --no-perf：仍然覆盖文档/交付物/PII 等全部检查，
    # 只把 AC3 压测降采样到 20 次（单轮 ~100 秒 -> ~20 秒）。
    # 不能用「只跑 pytest」——那样 README/ACCEPTANCE/perf.json 类注入必然 MISSED
    # （实测 I04 就是这样漏的，因为那些断言在 verify.py 里，不在 pytest 里）。
    cmd = [PY, "-u", os.path.join(cwd, "verify.py"), "--fast"]
    if quick:
        cmd.append("--no-perf")
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", creationflags=NO_WINDOW)
    try:
        out, _ = p.communicate(timeout=timeout)
        return _R(p.returncode, out or "")
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            out, _ = p.communicate(timeout=30)
        except Exception:
            out = ""
        return _R(-9, out or "", timed_out=True)


def main():
    before = sha_tree(HERE)
    tmp = os.path.join(tempfile.mkdtemp(prefix="inj2354_"), "c")
    shutil.copytree(HERE, tmp, ignore=shutil.ignore_patterns(
        "__pycache__", ".git", "dist", "report", "_pgdata2354", ".pytest_cache"))
    url, _srv = ensure_shared_db()
    env = dict(os.environ, PYTHONIOENCODING="utf-8",
               COMMISSION_DATABASE_URL=url, COMMISSION_SKIP_DB="1")
    print("[INJECT] 共用库 %s（每轮复用）" % url)
    base = _run(tmp, env)
    if base.returncode != 0:
        print("[FAIL] 原件就不绿，注入无意义：")
        print((base.stdout or "")[-1200:])
        return 2
    m = [l for l in (base.stdout or "").splitlines() if l.startswith("SUMMARY")]
    print("[ OK ] 原件必须全绿 rc=0 %s" % (m[0] if m else ""))

    caught = missed = invalid = 0
    for mid, desc, rel, old, new in INJECT:
        tgt = os.path.join(tmp, rel.replace("/", os.sep))
        if not os.path.isfile(tgt):
            print("[INVALID] %s 目标文件不存在 %s" % (mid, rel))
            invalid += 1
            continue
        src = open(tgt, encoding="utf-8").read()
        # ★ old is None = 删除型注入（整份文件被删）。工单点名的交付物缺失，
        #   与「内容改坏」是两类缺陷，文本替换表达不了。
        if old is None:
            os.remove(tgt)
        elif old not in src:
            print("[INVALID] %s 锚点没命中 %s" % (mid, rel))
            invalid += 1
            continue
        else:
            open(tgt, "w", encoding="utf-8", newline="\n").write(src.replace(old, new, 1))
        r = _run(tmp, env, quick=True)
        out = r.stdout or ""
        open(tgt, "w", encoding="utf-8", newline="\n").write(src)
        if r.timed_out:
            tail = " | ".join([x for x in out.splitlines() if x.strip()][-3:])[:220]
            print("[INVALID] %s %s -> 超时被杀（卡住的用例请看尾部）：%s" % (mid, desc, tail))
            invalid += 1
            continue
        bad = [l for l in out.splitlines()
               if l.startswith("[FAIL]") or l.startswith("FAILED")
               or l.startswith("ERROR")]
        if bad:
            print("[CAUGHT] %s %s -> 测试正确地变红了：%s" % (mid, desc, bad[0][:100]))
            caught += 1
        else:
            print("[MISSED] %s %s -> 校验链仍然全绿" % (mid, desc))
            missed += 1

    for mid, desc, rel in BIN_INJECT:
        tgt = os.path.join(tmp, rel.replace("/", os.sep))
        if not os.path.isfile(tgt):
            print("[INVALID] %s 目标文件不存在 %s" % (mid, rel))
            invalid += 1
            continue
        raw = open(tgt, "rb").read()
        open(tgt, "wb").write(raw.replace(b"\n", b"\r\n"))
        r = _run(tmp, env, quick=True)
        out = r.stdout or ""
        open(tgt, "wb").write(raw)
        bad = [l for l in out.splitlines()
               if l.startswith("[FAIL]") or l.startswith("FAILED")
               or l.startswith("ERROR")]
        if bad:
            print("[CAUGHT] %s %s -> 测试正确地变红了：%s" % (mid, desc, bad[0][:100]))
            caught += 1
        else:
            print("[MISSED] %s %s -> 校验链仍然全绿" % (mid, desc))
            missed += 1

    after = sha_tree(HERE)
    changed = [k for k in set(before) | set(after) if before.get(k) != after.get(k)]
    if changed:
        print("[FAIL] 交付树被改动：%s" % changed[:5])
        return 2
    print("交付树只读校验：OK 未改动")
    ok = (missed == 0 and invalid == 0)
    print("INJECT %s（抓到 %d/%d，未抓 %d，注入失效 %d）"
          % ("PASS" if ok else "FAIL", caught, caught + missed + invalid, missed, invalid))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
