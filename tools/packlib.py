# -*- coding: utf-8 -*-
"""交付包的排除清单：**唯一来源**。

make_zip / make_sums / verify 的 LF 断言 / pii_scan 全部 import 这里。
各写一份必然漂移——#2055（zip 34 vs SUMS 30）、#2335（我补换行断言时又写了一份，
漏了 _recv 前缀，本地临时件把判据判红）都是这么来的。审核器 C01 现在会拦。
"""
from __future__ import annotations

import os

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".hypothesis", ".git",
             "dist", ".mypy_cache", ".ruff_cache", "report",
             "_pgdata2354", "node_modules", ".venv"}

# 显式前缀表：不能用 startswith("_")，那会连 __init__.py / __main__.py 一起排掉
SKIP_PREFIX = ("_mut", "_probe", "_tmp", "_verify", "_pull", "_fresh",
               "_bak", "_verified", "_recv", "_srv", "_prop", "_msg",
               "_sol", "_vwin", "_gh", "_patch", "_wl", "_pg")

SKIP_EXT = {".pyc", ".pyo", ".db", ".sqlite", ".zip"}
KEEP_NAMES = {"__init__.py", "__main__.py"}
# ★ 2026-12-08 补（本单实测的真缺陷）：tools/.pgdsn 是本机开发库的连接串
#   （tools/pgdev.py 写出来的），与买家毫无关系，却被一起打进交付 zip。
#   隐藏文件不能靠"点开头一律排除"来挡——那会把 .gitignore/.gitattributes
#   也排掉；只能显式点名。
SKIP_NAMES = {".pgdsn"}

# 运行日志与渲染产物：进 zip 供买家看，但不进 SHA256SUMS
# （每跑一次就重写，纳进校验和会让买家跑一遍测试就 mismatch）
SUMS_SKIP_PREFIX = ("docs/shots/", "docs/_frames/")
# ★ 2026-12-08 补（本轮第二个「跑过才知道」的缺陷）：性能读数是**运行产物**，
#   每跑一次 pytest 就被重写。它们原先在 SHA256SUMS 里 → 买家按 README 跑完测试
#   再 `sha256sum -c` 立刻 mismatch，看起来像文件被篡改。
#   判据固定为：这个文件在「跑一遍测试」之后字节会不会变？会变就不进校验和。
#   仍然完整进 zip，供人读。
SUMS_SKIP_NAMES = {"perf.json", "perf_http.json"}
SUMS_SKIP_NAME_SUFFIX = (".log",)
SUMS_SKIP_EXT = {".xlsx", ".png"}
SUMS_SELF = "SHA256SUMS"

# ★ 2026-12-09 补（本轮第三处真缺陷，买家侧必崩）：INCLUDE 漏了 alembic.ini /
#   migrations/ / verify.py —— 源码树全在、DELIV 检查全绿，但买家解压后
#   `python verify.py`（README 与 ACCEPTANCE 明写的复核命令）文件不存在，
#   `pytest tests/test_schema_contract.py` 因找不到 alembic.ini 必崩。
INCLUDE = ["pkg", "tests", "tools", "data", "docs", "migrations",
           "ACCEPTANCE.md", "DATA_PROVENANCE.md", "README.md", "CROSS_PLATFORM.md",
           "alembic.ini", "verify.py",
           "pytest.ini", "requirements.txt"]


def is_skipped_dir(name):
    return name in SKIP_DIRS or (name.startswith(SKIP_PREFIX) and name not in KEEP_NAMES)


def is_skipped_file(name):
    if name in KEEP_NAMES:
        return False
    if name in SKIP_NAMES:
        return True
    if name.startswith(SKIP_PREFIX):
        return True
    return os.path.splitext(name)[1].lower() in SKIP_EXT


def collect(root):
    """按 INCLUDE 白名单算出「买家会拿到的文件」清单——**唯一实现**。

    ★ 2026-12-09 补：原先这段逻辑只写在 tools/make_zip.py 里，于是 verify.py 只能
      查源码树有没有文件（`os.path.isfile`），查不到「包里有没有」。买家拿的是 zip，
      源码树齐全完全不代表包齐全。抽到这里后 make_zip 与 verify 共用一份。
    """
    out = []
    for top in INCLUDE:
        p = os.path.join(root, top)
        if os.path.isfile(p):
            if not is_skipped_file(os.path.basename(top)):
                out.append(top)
            continue
        if not os.path.isdir(p):
            continue
        for dp, dns, fns in os.walk(p):
            dns[:] = [d for d in dns if not is_skipped_dir(d)]
            for f in fns:
                if is_skipped_file(f):
                    continue
                out.append(os.path.relpath(os.path.join(dp, f), root).replace(os.sep, "/"))
    return sorted(set(out))


def sums_skips(rel):
    """该相对路径是否**不进** SHA256SUMS（但仍在 zip 里）。

    ★ 单一来源：in_sums() 与 make_zip 的自洽检查都调它。
      各写一份必然漂移——本轮就出现过「SUMS 跳过 perf.json 而自洽检查不跳」
      导致打包判 FAIL 的情况。
    """
    if os.path.basename(rel) == SUMS_SELF:
        return True
    if any(rel.startswith(p) for p in SUMS_SKIP_PREFIX):
        return True
    if os.path.basename(rel) in SUMS_SKIP_NAMES:
        return True
    if any(rel.endswith(s) for s in SUMS_SKIP_NAME_SUFFIX):
        return True
    if os.path.splitext(rel)[1].lower() in SUMS_SKIP_EXT:
        return True
    return False


def in_sums(rel):
    """该相对路径是否进 SHA256SUMS。"""
    return not sums_skips(rel)
