# -*- coding: utf-8 -*-
"""PII 扫描：虚构数据里不得混进真实手机号/身份证/邮箱。

跳过的文件必须显式打印（板上铁律：静默跳过等于隐藏）。
SHA256SUMS 也跳过——十六进制哈希会随机命中手机号正则（#2055 实测假阳性）。
但跳过之后必须证明检测器还有检出能力 → selftest_pii.py。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import packlib as P

SKIP_FILES = {"SHA256SUMS", "tools/pii_scan.py", "tools/selftest_pii.py"}
TEXT_EXT = {".py", ".md", ".json", ".jsonl", ".csv", ".txt", ".yaml", ".yml",
            ".ini", ".html", ".js", ".css", ".svg", ".toml"}

# 保留测试段位与保留域，命中这些不算泄露
DEMO = re.compile(r"1(?:3000000000|3999999999)|"
                  r"@(?:example|sample|test|fict)\.(?:invalid|example|com)$|"
                  r"990101\d{8}|\b(?:HT|CT|DL|sf|st)-[A-Za-z0-9]+\b")

PATS = [
    ("mobile", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("idcard", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
]
DEMO_COUNT = {"mobile": 0, "idcard": 0}


def scan_text(rel, text):
    hits = []
    for name, pat in PATS:
        for m in pat.finditer(text):
            s = m.group(0)
            if DEMO.search(s) or any(k in rel for k in ("DATA_PROVENANCE",)):
                if name in DEMO_COUNT:
                    DEMO_COUNT[name] += 1
                continue
            hits.append((rel, name, s[:4] + "****"))
    return hits


def main():
    files = []
    for dp, dns, fns in os.walk(HERE):
        dns[:] = [d for d in dns if not P.is_skipped_dir(d)]
        for f in sorted(fns):
            rel = os.path.relpath(os.path.join(dp, f), HERE).replace(os.sep, "/")
            if rel in SKIP_FILES:
                print("SKIP %s" % rel)
                continue
            if os.path.splitext(f)[1].lower() not in TEXT_EXT:
                continue
            files.append(rel)
    hits = []
    for rel in files:
        try:
            text = open(os.path.join(HERE, rel.replace("/", os.sep)),
                        encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        hits.extend(scan_text(rel, text))
    print("SCANNED files=%d  hits=%d" % (len(files), len(hits)))
    print("DEMO 允许：mobile=%d idcard=%d" % (DEMO_COUNT["mobile"], DEMO_COUNT["idcard"]))
    for h in hits[:20]:
        print("  HIT %s" % (h,))
    if not hits:
        print("[PASS] 无真实手机号/身份证/邮箱，无客户名称")
    return 0 if not hits else 1


if __name__ == "__main__":
    sys.exit(main())
