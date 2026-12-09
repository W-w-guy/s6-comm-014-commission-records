# 提成计算记录查询与重放校验接口（S6-COMM-014）

三个接口：列表（含筛选与合计）、详情（含 trace、可读说明、记录链）、重放校验（不改记录）。
数据范围由角色决定；金额一律「分」的整数；口径全部集中在 `pkg/replay.py` 的一行常量里。

## 交付物对照

| 工单点名 | 位置 |
|---|---|
| 接口代码 | `pkg/api.py`（3 个端点 + IAM 桩）、`pkg/store.py`（SQLAlchemy 2 表与索引）、`pkg/replay.py`（trace 构造与重放） |
| 接口测试 | `tests/`：AC1 数据范围 6 项、AC2 合计 6 项、AC3 性能 2 项、重放 6 项、口径自证 8 项、结构契约 7 项 |
| 压测脚本与截图 | `tools/loadtest.py`、`docs/shots/loadtest.png`、`docs/perf_http.json` |
| README | 本文件 |

## 运行与测试

```bash
python -m pip install -r requirements.txt

# 1) 起库：两种方式任选
#    a) 内嵌 PostgreSQL 16（pgserver 自带二进制，无需装 docker/PG）
#       设好环境变量后跑一次种子脚本即可，测试夹具也会自动起
python tools/seed.py --rows 50000            # 不传 --url 时自动起内嵌 PG
#    b) 用你自己的 PG 16
#       export COMMISSION_DATABASE_URL=postgresql://user:pass@host:5432/db
python tools/seed.py --url "$COMMISSION_DATABASE_URL" --rows 50000

# 2) 一键复跑（三条 AC + 全量 + 交付物 + 换行 + PII + 变异 + 注入 + 打包）
python verify.py

# 3) 只跑测试
python -m pytest -v tests

# 4) 真起服务压测（出 docs/perf_http.json 与 docs/shots/loadtest.png）
python tools/loadtest.py
uvicorn pkg.api:app --port 8099              # 手工起服务时用这个
```

`verify.py --fast` 跳过变异/注入/打包，约 40 秒；全量约 6 分钟（变异 13 轮 × 全量测试）。

## 接口

身份从请求头取（S2-IAM 未就绪，用桩；对接点见下）：
`X-Staff-Id` / `X-Role` / `X-Site-Id`。角色码为 ASCII：`consultant` 招商顾问、`supervisor` 招商主管、`finance` 财务。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/commission/records` | 列表。筛选 `staff_id / period / period_from / period_to / contract_id / deal_id / kind / status / version`；分页 `page / page_size(≤100)`；响应含 `sum_amount_fen`（筛选范围内全体合计，不是当前页） |
| GET | `/api/admin/commission/records/<built-in function id>` | 详情。返回 `trace`（6 步）、`explain`（可读说明）、`supersedes_chain` |
| POST | `/api/admin/commission/records/<built-in function id>/replay` | 重放校验。返回 `consistent` 与 `first_diff`（第一处差异的步骤号/字段/两侧取值）；**不修改记录** |

数据范围：`consultant` 只能看本人（他人 `staff_id` → 403 `OUT_OF_SCOPE`）；`supervisor` / `finance` 看本会所；其他角色 → 403 `ROLE_NOT_ALLOWED`。

### 与 S2-IAM 的对接点

`pkg/api.py` 的 `who()` 是唯一取身份的地方，现在读请求头。接入真实 IAM 时只改这一个函数：把三行 Header 取值换成 `request.state.user`（或你们的鉴权依赖），返回同样三个键 `staff_id / role / site_id` 即可，其余逻辑不用动。

## 口径（全部为虚构值，`pkg/replay.py` 顶部一行一个常量）

| 项 | 取值 |
|---|---|
| 阶梯（左闭右开） | 完成率 <80% → 2%；<100% → 3%；<120% → 4%；≥120% → 5%。恰好 80% 落第 2 档 |
| 业务类型系数 | 新签 100%、续约 50%、转介绍 80%（转介绍为虚构值，工单未给） |
| 单笔上限 | 300000 分（¥3,000.00），超出截断（虚构值，工单未给） |
| 取整 | 四舍五入到分，全整数运算（`(2n+d)//(2d)`），全程不碰 float |
| trace 步序 | BASE → TIER → KIND → CAP → ROUND → SUM，共 6 步 |
| 记录链 | `supersedes_id` 向上回溯，最多 20 层，遇到环即停 |

改口径只需改常量并重跑 `verify.py`；`data/params.json` 是同一份口径的数据副本，买家可用来核对。

## 已知边界

- Excel/CSV 直接输入不在范围：接口只接受已算好的 `inputs`（可持久化、可重放）。
- 阶段列（`period`）为 `YYYY-MM` 字符串比较，跨年排序靠字符串序，故格式必须严格 7 位。
- 人名与编号全部虚构：`示例科技 / 样例云 / 虚构数据` 等，`HT-2026-xxxx` 为合同编号形态。
