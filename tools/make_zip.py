# -*- coding: utf-8 -*-
"""打包：生成 SHA256SUMS -> 打 zip。自洽判据写在最后，不过就 rc=2。

三条硬要求（都来自实错）：
1) 幂等：同平台连打两次 zip 的 sha256 必须相同（固定 date_time 与 external_attr）；
2) 自洽：zip 条目数 == SUMS 条数 + 1（差的是 SUMS 自身）+ 明确排除项，逐个列出；
3) 清单必须在包内（#2186 曾把 SHA256SUMS 也排除出去，买家解压后无法自校验）。
"""
from __future__ import annotations

import hashlib
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import packlib as P

DIST = os.path.join(HERE, "dist")
NAME = "s6_comm_014_commission_records.zip"
FIXED_DT = (2026, 12, 8, 0, 0, 0)


def collect():
    # ★ 2026-12-09：实现搬到 packlib.collect(root)，与 verify.py 共用一份。
    #   各写一份必然漂移——本轮就是「打包白名单漏了 alembic.ini/migrations/verify.py，
    #   而 verify 只查源码树」导致买家解压后没有 verify.py。
    return P.collect(HERE)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def write_sums(files):
    rows = [(sha(os.path.join(HERE, r.replace("/", os.sep))), r)
            for r in files if P.in_sums(r)]
    with open(os.path.join(HERE, P.SUMS_SELF), "w", encoding="utf-8", newline="\n") as f:
        for h, r in rows:
            f.write("%s  %s\n" % (h, r))
    return rows


def main(argv=None):
    files = collect()
    rows = write_sums(files)
    os.makedirs(DIST, exist_ok=True)
    zp = os.path.join(DIST, NAME)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files + [P.SUMS_SELF]:
            data = open(os.path.join(HERE, rel.replace("/", os.sep)), "rb").read()
            zi = zipfile.ZipInfo(rel, date_time=FIXED_DT)
            zi.external_attr = (0o644 & 0xFFFF) << 16
            zi.create_system = 3
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    names = set(zipfile.ZipFile(zp).namelist())
    sums = {r for _h, r in rows}
    extra = sorted(names - sums - {P.SUMS_SELF})
    miss = sorted(sums - names)
    print("[INFO] 收集 %d 个文件，其中 %d 个进校验和" % (len(files), len(rows)))
    print("[INFO] __init__.py 计数 = %d %s"
          % (sum(1 for n in names if n.endswith("__init__.py")),
             [n for n in names if n.endswith("__init__.py")]))
    if P.SUMS_SELF not in names:
        print("[FAIL] zip 里没有 %s，买家解压后无法自校验" % P.SUMS_SELF)
        return 2
    # ★ 用 packlib.sums_skips 单一来源判断「明确排除」，不要在这里再写一份规则
    unexpected = [e for e in extra if not P.sums_skips(e)]
    if miss or unexpected:
        print("[FAIL] 自洽失败：SUMS 有但 zip 缺 %s / zip 有但未声明 %s" % (miss, unexpected))
        return 2
    print("[PASS] 自洽：zip %d 条，SUMS %d 条，明确排除 %s"
          % (len(names), len(rows), extra))
    print("[INFO] %s  %d B  sha256=%s" % (zp, os.path.getsize(zp), sha(zp)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
