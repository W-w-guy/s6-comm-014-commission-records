# -*- coding: utf-8 -*-
"""生成 5 万条**虚构**提成记录。确定性（固定随机种子），可重跑复现。

用法： python tools/seed.py --url postgresql://... --rows 50000
产出规模与 pii 扫描数写进 docs/DATA_PROVENANCE 的表格（由 tools/gen_docs.py 回填）。
"""
import argparse
import os
import random
import sys
import uuid
from datetime import datetime, timezone

BASE_TS = datetime(2026, 12, 1, tzinfo=timezone.utc)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pkg"))

import replay as RP            # noqa: E402
import store as ST             # noqa: E402
from store import Record       # noqa: E402
from sqlalchemy.orm import Session   # noqa: E402

SITES = ["st-a1", "st-a2", "st-b1"]
STAFF = {  # (staff_id, role, site)
    "sf-001": ("consultant", "st-a1"), "sf-002": ("consultant", "st-a1"),
    "sf-003": ("supervisor", "st-a1"), "sf-004": ("finance", "st-a1"),
    "sf-005": ("consultant", "st-a2"), "sf-006": ("supervisor", "st-a2"),
    "sf-007": ("other", "st-a1"),
}
KINDS = ["new", "renew", "referral"]
COMPANIES = ["示例科技", "样例云", "虚构数据", "演示出行", "样张传媒",
             "示例饮品", "样例智造", "虚构物流"]
ROLES = ["招商顾问", "招商主管", "财务"]
RULE_CODES = ["T2-K5-CAP", "T3-K5-CAP", "T4-K8-CAP"]
SEED = 20261208


def build(rows=50000, seed=SEED):
    rnd = random.Random(seed)
    out = []
    for i in range(rows):
        staff = "sf-%03d" % rnd.randint(1, 6)
        role, site = STAFF[staff]
        kind = rnd.choice(KINDS)
        # ★ 2026-12-08 改：原来 base 上限 400000 分，× 5% = 20000 分，
        #   离单笔上限 300000 差 15 倍 —— 上限规则在数据里**永远触不到**，
        #   等于死代码，变异 M06/M13 也因此漏抓。改成上限 9,000,000 分
        #   （¥90,000，符合「回款」量级），使约 1/8 的记录真的触顶。
        base = rnd.randrange(20000, 9000000)
        target = rnd.randrange(2000000, 9000000)
        done = rnd.randrange(0, int(target * 1.4))
        inp = {"base_fen": base, "quarter_paid_fen": done,
               "quarter_target_fen": target, "kind": kind}
        trace = RP.build_trace(inp)
        amount = trace[-1]["out"]["amount_fen"]
        month = rnd.randint(1, 12)
        day = rnd.randint(1, 28)
        version = rnd.choice([1, 2, 3])
        out.append(dict(
            id=str(uuid.UUID(int=rnd.getrandbits(128))), org_id="org-demo",
            site_id=site, staff_id=staff, staff_role=role,
            period="2026-%02d" % month,
            paid_on="2026-%02d-%02d" % (month, day),
            contract_no="HT-2026-%05d" % (i % 9000 + 1000),
            company_short=COMPANIES[i % len(COMPANIES)],
            role_name=ROLES[i % len(ROLES)],
            base_fen=base, amount_fen=amount, rule_version=version,
            rule_code=RULE_CODES[version - 1], status=rnd.choice(["computed", "adjusted", "void"]),
            kind=kind, contract_id="ct-%05d" % (i % 4000), deal_id="dl-%05d" % i,
            supersedes_id=None, inputs=inp, trace=trace,
            created_by="sf-001",
            created_at=BASE_TS, updated_at=BASE_TS, deleted_at=None))
    # ★ 2026-12-08 加：工单点名「被替代或替代的记录链（supersedes_id）」，
    #   而第一版种子里该字段全是 None —— 记录链功能等于没有数据，变异 M09（
    #   SUPERSEDE_CHAIN_MAX 20→0）也就永远抓不到。这里按「同一合同、多版本」
    #   造出真实的链：每 9 条为一组，组内后一条指向组内前一条。
    for i, r in enumerate(out):
        if i % 9 in (1, 2):
            r["supersedes_id"] = out[i - 1]["id"]
            r["rule_version"] = out[i - 1]["rule_version"] + 1
            r["status"] = "superseded" if i % 9 == 1 else "computed"
    # 工单【统一技术约定】要求软删除。种子里必须有**被软删除的记录**，
    # 否则「列表不会查出已删记录」这条判据永远没有反证数据（同 #2064 的教训：
    # 数据里没有该分支，规则改坏了也抓不到）。
    # ★ 不能打在记录链成员上（i%9 in (0,1,2)）：链成员被软删后详情返回 404，
    #   记录链断言就拿不到数据、报 KeyError，看起来像"链功能坏了"。
    for i, r in enumerate(out):
        if i % 1000 == 7 and i % 9 not in (0, 1, 2):
            r["deleted_at"] = BASE_TS
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("COMMISSION_DATABASE_URL"))
    ap.add_argument("--rows", type=int, default=50000)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args(argv)
    eng = ST.get_engine(a.url)
    if a.reset:
        ST.reset_schema(eng)
    else:
        ST.ensure_schema(eng)
    rows = build(a.rows)
    with Session(eng) as s:
        s.bulk_insert_mappings(Record, rows)
        s.commit()
    print("SEEDED rows=%d" % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
