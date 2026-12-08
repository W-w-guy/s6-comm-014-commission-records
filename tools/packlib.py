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
SUMS_SKIP_NAME_SUFFIX = (".log",)
SUMS_SKIP_EXT = {".xlsx", ".png"}
SUMS_SELF = "SHA256SUMS"

INCLUDE = ["pkg", "tests", "tools", "data", "docs",
           "ACCEPTANCE.md", "DATA_PROVENANCE.md", "README.md", "CROSS_PLATFORM.md",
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


def in_sums(rel):
    """该相对路径是否进 SHA256SUMS。"""
    if os.path.basename(rel) == SUMS_SELF:
        return False
    if any(rel.startswith(p) for p in SUMS_SKIP_PREFIX):
        return False
    if any(rel.endswith(s) for s in SUMS_SKIP_NAME_SUFFIX):
        return False
    if os.path.splitext(rel)[1].lower() in SUMS_SKIP_EXT:
        return False
    return True
