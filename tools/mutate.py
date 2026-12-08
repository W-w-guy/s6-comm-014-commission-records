# -*- coding: utf-8 -*-
"""变异测试：改坏 engine_rel(pkg/replay.py) 的每一处口径，测试必须变红。

规则（都是踩过的）：
  · 只在临时副本里改，交付树全程只读，跑完比对 sha256；
  · 每条锚点抄**整行**，且必须真实存在于目标文件（审核器 C02 会查）；
  · 编译不过记 INVALID，不算抓到；只有真出现 FAILED 行才算 CAUGHT；
  · 汇总行：MUTATION PASS / FAIL，CAUGHT n / MISSED n / INVALID n。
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

# (编号, 相对路径, 原文整行, 改为)
MUTATIONS = [
    ("M01", "pkg/replay.py", 'TRACE_ORDER = ("BASE", "TIER", "KIND", "CAP", "ROUND", "SUM")   # trace 步骤顺序',
     'TRACE_ORDER = ("BASE", "TIER", "KIND", "CAP", "SUM")   # trace 步骤顺序'),
    ("M02", "pkg/replay.py", "HALF_UP_ROUNDING = True                       # 取整方式：True=四舍五入，False=截断",
     "HALF_UP_ROUNDING = False                      # 取整方式：True=四舍五入，False=截断"),
    ("M03", "pkg/replay.py", "TIER_EDGES_BP = (8000, 10000, 12000)          # 阶梯上界（左闭右开），单位 bp",
     "TIER_EDGES_BP = (10000, 12000, 8000)          # 阶梯上界（左闭右开），单位 bp"),
    ("M04", "pkg/replay.py", "TIER_RATES_BP = (200, 300, 400, 500)          # 四档比例，单位 bp",
     "TIER_RATES_BP = (500, 400, 300, 200)          # 四档比例，单位 bp"),
    ("M05", "pkg/replay.py", 'KIND_FACTOR_BP = {"new": 10000, "renew": 5000, "referral": 8000}',
     'KIND_FACTOR_BP = {"new": 10000, "renew": 10000, "referral": 8000}'),
    ("M06", "pkg/replay.py", "CAP_FEN = 300000                              # 单笔上限（¥3,000.00）",
     "CAP_FEN = 30000000                            # 单笔上限（¥3,000.00）"),
    ("M07", "pkg/replay.py", "DIFF_STRICT = True                            # 重放比对是否严格相等（False 则允许 1 分误差）",
     "DIFF_STRICT = False                           # 重放比对是否严格相等（False 则允许 1 分误差）"),
    ("M08", "pkg/replay.py", "REPLAY_READ_ONLY = True                       # 重放不得修改记录（False 时故意写回，用于反证）",
     "REPLAY_READ_ONLY = False                      # 重放不得修改记录（False 时故意写回，用于反证）"),
    ("M09", "pkg/replay.py", "SUPERSEDE_CHAIN_MAX = 20                      # 记录链最多回溯层数",
     "SUPERSEDE_CHAIN_MAX = 0                       # 记录链最多回溯层数"),
    # ★ M10 第一版写成 `if not HALF_UP_ROUNDING:` → `if False:`，而该常量是 True，
    #   改完行为完全不变 —— 这是「无效变异」，报 MISSED 会让人以为断言弱。
    #   改成直接动公式，才是真的改行为。
    ("M10", "pkg/replay.py", "    return (2 * num + den) // (2 * den)",
     "    return num // den"),
    # ★ M11 原来改的是「步骤 code 不一致」那条分支，而 code 顺序由 TRACE_ORDER 决定，
    #   同一份代码生成的 trace 永远不会 code 不一致 —— 死分支，改了等于没改。
    #   改成「根本不做 out 字段比对」，这条一定能被测到。
    ("M11", "pkg/replay.py", '        for side in ("out",):',
     '        for side in ():'),
    ("M12", "pkg/replay.py", '    rate_bp = done * 10000 // target',
     '    rate_bp = done * 10000 // (target + 1)'),
    ("M13", "pkg/replay.py", '    capped = min(after_kind, CAP_FEN)',
     '    capped = after_kind'),
    # ★ 以下三条是 2026-12-08 补的：工单【统一技术约定】点名的软删除与列类型，
    #   加进来时没有任何变异覆盖 —— 「加了功能但没有反向测试」等于没被验证。
    # M14：软删除过滤失效（已删记录会出现在列表/详情里）
    ("M14", "pkg/store.py", '    return Record.deleted_at.is_(None)',
     '    return Record.deleted_at.is_(None) | True'),
    # M15：软删除过滤从列表条件里被摘掉（只改 api.py 的 conds 首项）
    ("M15", "pkg/api.py", '        conds = [ST.alive()]',
     '        conds = []'),
    # M16：详情不再挡住已软删除的记录
    ("M16", "pkg/api.py", '            if r is None or r.deleted_at is not None:',
     '            if r is None:'),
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


def _run(cwd, args, env, timeout=300):
    """超时必须能拿回**已产生的输出**，否则「卡住」既查不出卡在哪条，也没法归因。"""
    p = subprocess.Popen([PY, "-u"] + args, cwd=cwd, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace",
                         creationflags=NO_WINDOW)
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
    tmp = os.path.join(tempfile.mkdtemp(prefix="mut2354_"), "c")
    shutil.copytree(HERE, tmp, ignore=shutil.ignore_patterns(
        "__pycache__", ".git", "dist", "report", "_pgdata2354", ".pytest_cache"))
    url, _srv = ensure_shared_db()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", COMMISSION_DATABASE_URL=url)
    print("[MUTATE] 共用库 %s（每轮复用，不再每轮 initdb）" % url)
    caught = missed = invalid = 0
    detail = []
    for mid, rel, old, new in MUTATIONS:
        tgt = os.path.join(tmp, rel.replace("/", os.sep))
        src = open(tgt, encoding="utf-8").read()
        if old not in src:
            print("[INVALID] %s 锚点没命中（清单与源文件漂移）" % mid)
            invalid += 1
            continue
        open(tgt, "w", encoding="utf-8", newline="\n").write(src.replace(old, new, 1))
        chk = _run(tmp, ["-c", "import py_compile,sys;py_compile.compile(r'%s',doraise=True)" % tgt], env)
        if chk.returncode != 0:
            print("[INVALID] %s 改完编译不过，不算抓到" % mid)
            open(tgt, "w", encoding="utf-8", newline="\n").write(src)
            invalid += 1
            continue
        r = _run(tmp, ["-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider",
                       "-o", "addopts=", "tests"], env)
        out = r.stdout or ""
        fails = [l for l in out.splitlines() if l.startswith("FAILED")]
        open(tgt, "w", encoding="utf-8", newline="\n").write(src)
        if r.timed_out:
            tail = " | ".join([x for x in out.splitlines() if x.strip()][-3:])[:200]
            print("[INVALID] %s 超时被杀（卡住的用例：%s）" % (mid, tail))
            invalid += 1
            continue
        if fails:
            print("[CAUGHT] %s -> 测试正确地变红了，%d 条用例失败：%s"
                  % (mid, len(fails), fails[0][:90]))
            caught += 1
            detail.append((mid, fails[0][:120]))
        elif r.returncode != 0:
            print("[INVALID] %s rc=%d 但没有用例级 FAILED（收集/导入阶段挂了）" % (mid, r.returncode))
            invalid += 1
        else:
            print("[MISSED] %s -> 校验链仍然全绿（数据里没有能区分该口径的分支，或断言太弱）" % mid)
            missed += 1
    after = sha_tree(HERE)
    changed = [k for k in set(before) | set(after) if before.get(k) != after.get(k)]
    if changed:
        print("[FAIL] 交付树被改动：%s" % changed[:5])
        return 2
    print("[PASS] 交付树全程只读（%d 个文件 sha256 未变）" % len(before))
    ok = (missed == 0 and invalid == 0)
    print("MUTATION %s  CAUGHT %d / MISSED %d / INVALID %d / WEAK 0"
          % ("PASS" if ok else "FAIL", caught, missed, invalid))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
