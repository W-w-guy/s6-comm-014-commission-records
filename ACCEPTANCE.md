# 验收说明（ACCEPTANCE）— S6-COMM-014 提成记录查询与重放校验

三条验收标准逐条对应。每条的「实际输出原文」都是从真实运行里逐字抄回来的，不是概述。
复核命令都在包内、都能直接跑通。一键全量：`python verify.py`。

## 验收证据：AC1

AC1 原文：招商顾问以他人 staff_id 查询时返回 403（测试通过）
判定方式：招商顾问以他人 staff_id 查询时返回 403 —— 同一会所另一位顾问（sf-002）的 staff_id 传给顾问（sf-001）查询，必须 403 且 `detail.code` 为 `OUT_OF_SCOPE`。四条边界与反证：①顾问查**本人** staff_id 必须 200 且有数据（否则「一律 403」也能通过）；②主管查同一 staff_id 必须 200，证明 403 只因越权不因参数；③他人**详情**与**重放**两个入口同样 403（三个入口都守，不是只守列表）；④非白名单角色（other）必须 403 且 code 为 `ROLE_NOT_ALLOWED`，与越权 403 可区分。
复核命令：python -m pytest -v -s tests/test_ac1_scope.py
实际输出原文：[PASS] AC1 单元测试  6 passed (tests/test_ac1_scope.py)
6 条用例：test_consultant_other_staff_id_forbidden / test_consultant_own_staff_id_allowed / test_supervisor_same_staff_id_allowed / test_consultant_cannot_read_others_detail / test_consultant_cannot_replay_others / test_unknown_role_forbidden_with_distinct_code

## 验收证据：AC2

AC2 原文：列表响应的合计金额等于逐条金额之和（测试通过）
判定方式：列表响应的合计金额等于逐条金额之和 —— 三条**互相独立**的路径对齐：接口返回的 `sum_amount_fen`、直接问数据库的 `sum(amount_fen)`、把分页逐条取回后在 Python 侧累加。三者必须相等，且等于 `total` 条记录的金额和。边界与反证：①合计是**筛选范围内全体**而非当前页——`page_size=1` 时合计仍须大于单条；②空结果必须是整数 `0` 而不是 `None`；③`page_size` 上限 `100` 通过、`101` 报 422；④**笛卡尔积上界反证**：合计必须 ≤ 条数 × 单笔上限，本单真实缺陷正是 sum 子查询写成 `FROM (sub) AS a, commission_record` 把合计放大数万倍，这条断言 1 毫秒就能抓到。
复核命令：python -m pytest -v tests/test_ac2_sum.py
实际输出原文：[PASS] AC2 单元测试  6 passed (tests/test_ac2_sum.py)
6 条用例：test_sum_equals_db_sum_independent_path / test_sum_not_inflated_by_cartesian / test_page_sum_is_scope_wide_not_page_wide / test_empty_filter_gives_zero_not_none / test_page_size_boundary / test_filters_narrow_the_sum

## 验收证据：AC3

AC3 原文：5 万条虚构记录下 P95 ≤500ms（压测截图）
判定方式：5 万条虚构记录下 P95 ≤500ms —— 口径写死：预热 20 次不计入、正式 200 次、P95 取升序第 `int(200*0.95)-1=189` 个（0 起），不是平均值。两个协议各跑一遍：①进程内 `TestClient`（功能端到端 + 预算）；②**真实 HTTP**（uvicorn + httpx，`tools/loadtest.py`，产出截图）。边界与反证：①断言比 P95 不比平均值，平均值会被快样本拉低、掩盖长尾；②同时断言 `min ≤ p50 ≤ p95 ≤ max`，防把分位数冒充平均值；③先断言库内记录数恰为 50000（全库）且接口可见数等于本会所份额，防在空库或数据范围失效时「跑得很快」。
复核命令：python -m pytest -v -s tests/test_ac3_perf.py；python tools/loadtest.py
实际输出原文：[PASS] AC3 单元测试  2 passed (tests/test_ac3_perf.py)
进程内 TestClient（预热 20 次不计、正式 20 次降采样）：rows=50000 p50=58.47ms p95=60.64ms mean=58.25ms min=55.55ms max=61.87ms budget=500.0ms
真实 HTTP（uvicorn + httpx，200 次）：rows=50000 p50=56.71ms p95=60.03ms mean=57.16ms min=51.13ms max=97.29ms budget=500.0ms transport=real http (uvicorn + httpx)
两组读数分别落在 docs/perf.json 与 docs/perf_http.json（随包，可逐字段核对）
压测截图：docs/shots/loadtest.png（左=延迟分布直方图与 P95/预算线，右=min/p50/p95/mean/max 条形）

## 全量与自检

python verify.py 的 SUMMARY 覆盖：分项测试、分项之和 == 全量、工单交付物逐项存在、README「运行与测试」节有内容、两套性能读数与预算、被校验和文件的纯 LF、PII 检测器自测与全树扫描、变异测试、注入测试、打包自洽、zip 内文件与磁盘逐字节相同。

最近一次全量运行读数（Windows 11 / Python 3.11.7 / PostgreSQL 16）：

| 项 | 读数 |
|---|---|
| 单元测试 | 35 passed（AC1 6 / AC2 6 / AC3 2 / 重放 6 / 口径自证 8 / 结构契约 7） |
| 变异测试 | CAUGHT 16 / MISSED 0 / INVALID 0 / WEAK 0，交付树 42 文件 sha256 全程未变 |
| 注入测试 | 抓到 13/13，未抓 0，注入失效 0，交付树只读校验 OK |
| 打包 | zip 39 条 = SUMS 35 条 + 清单自身 + 明确排除（2 份 perf 读数、1 张截图） |
| PII | 检测器自测 4/4 命中、误报 0；全树扫描 hits=0 |
| 跨平台 | 被校验和覆盖的文本文件全部纯 LF（含 CR 的文件：无） |

## 工单【统一技术约定】的落实与核对方式

| 约定原文 | 落实 | 可核对的断言 |
|---|---|---|
| id 用 UUID | `store.py` 用 `Uuid(as_uuid=False)`，PG 侧是真正的 `uuid` 类型 | `test_id_is_real_uuid_in_database` 查 `information_schema` 得 `uuid` |
| org_id / site_id / created_at / created_by / updated_at / deleted_at（软删除） | 六列齐备，`deleted_at` 带索引，查询统一经 `ST.alive()` 过滤 | `test_unified_columns_all_present` + `test_soft_delete_hidden_from_list_and_detail` |
| 金额一律以「分」存整数 | `base_fen` / `amount_fen` 均为 `integer`，全程无浮点 | `test_money_columns_are_integer_fen` |
| Alembic | `alembic.ini` + `migrations/`，autogenerate 生成，升级/回滚双向可用 | `test_migrations_upgrade_downgrade_upgrade` 真跑 upgrade→downgrade→upgrade，并用 `compare_metadata` 断言迁移建出的表与 ORM **零差异** |
| 配置与密钥只从环境变量读取 | `COMMISSION_DATABASE_URL`；`alembic.ini` 里 `sqlalchemy.url =` 留空（且该文件刻意写成纯 ASCII——Alembic 用系统 locale 读它，中文注释会在 zh-CN 上 `UnicodeDecodeError`） | `migrations/env.py` 内 `_url()` 只读环境变量，缺了直接 raise |
| 依赖其他工单的接口时用桩并写明对接点 | S2-IAM 用请求头桩（`X-Staff-Id` / `X-Role` / `X-Site-Id`），README 有「对接点」一节 | 角色码一律 ASCII（中文进 HTTP header 会在 httpx 层 `UnicodeEncodeError`） |

## 重放校验（工单【本单范围】要求）

6 条用例：一致时 `consistent=True` 且 `first_diff=None`；把库内 trace 第 3 步改坏 +7 分后必须报出 `seq=3 / field=amount_fen` 且两侧取值具体；重放前后 `amount_fen` 与 `updated_at` 逐字节不变（重放不改记录）；详情返回 6 步 trace + 可读说明 + 记录链。

## 自查发现并修掉的缺陷

1. **合计金额被笛卡尔积放大**（最严重）：`select(func.sum(Record.amount_fen)).select_from(stmt.subquery())` 编译成 `FROM (SELECT ...) AS anon_1, commission_record` —— sum 的列来自外层表，SQLAlchemy 又把整张表并进 FROM，5 万条下是 25 亿行。表现为 pytest 第 3 条用例**挂住不结束**（不是报错），而 2 万行以下只会「慢」。改为条件构造一次、三条语句各自 `where(*conds)`，并加了 `test_sum_not_inflated_by_cartesian` 上界反证。
2. **SQLAlchemy 默认挑 psycopg3 而环境只有 psycopg2**：`ModuleNotFoundError: No module named 'psycopg'`。改为按可用性显式指定驱动，两种环境都能跑。
3. **pgserver 的 postmaster.pid 残留会永久等不到 ready**：文件在、进程已死的状态下 `get_server()` 挂住。夹具里先判 pid 是否存活再决定是否删（Windows 上 `os.kill` 抛的是 `SystemError` 不是 `OSError`，必须 catch Exception）。
4. **压测截图中文全是豆腐块**：matplotlib 默认 DejaVu Sans 无 CJK 字形，图看着像坏了。改为先探测 CJK 字体（YaHei/SimHei/Noto Sans SC…），有就用中文，一个都没有就整张图改英文标签——宁可英文可读，不要中文不可读。
5. **JSON 列就地修改不被 SQLAlchemy 追踪**：测试里 `trace[2][...] += 7` 后 commit 什么都没写，导致「重放比对」看起来永远一致。改为深拷贝后赋值，并加一条「改动后回读必须看到 +7」的断言锁住注入生效。
