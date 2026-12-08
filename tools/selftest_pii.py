# -*- coding: utf-8 -*-
"""PII 检测器自测：证明每条正则真的能命中（不是恒不命中）。

样例用字符串拼接写，避免自己被扫描器当成真数据。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pii_scan as S

CASES = [
    ("mobile", "138" + "12345678"),          # 11 位真实号段形态
    ("mobile", "159" + "00001111"),
    ("idcard", "110105" + "19491231" + "0022"),
    ("email", "zhang" + "san@real-company.example.com"),
]


def main():
    ok = 0
    for name, sample in CASES:
        hits = S.scan_text("synthetic", sample)
        got = [h for h in hits if h[1] == name]
        if got:
            ok += 1
        else:
            print("[FAIL] %s 样例未被命中：%s" % (name, sample[:6] + "…"))
    # 反向：正常业务文本必须 0 命中
    clean = "合同 HT-2026-1234 由示例科技签订，金额 123456 分，回款日 2026-03-05"
    fp = S.scan_text("synthetic", clean)
    print("SELFTEST %d/%d 命中 | 误报 %d" % (ok, len(CASES), len(fp)))
    if fp:
        print("[FAIL] 正常业务文本被误报：%s" % (fp,))
    return 0 if ok == len(CASES) and not fp else 1


if __name__ == "__main__":
    sys.exit(main())
