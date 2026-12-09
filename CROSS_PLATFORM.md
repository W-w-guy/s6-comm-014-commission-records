# 跨平台验证记录（CROSS PLATFORM）

两平台都是**从 GitHub 全新 clone** 后跑的，不是拷目录；都先 `sha256sum -c SHA256SUMS`
再跑 `verify.py` 全量。

| 项 | Windows 11 | Ubuntu 24.04 |
|---|---|---|
| Python | 3.11.7 | 3.12.3 |
| PostgreSQL | 16.2（pgserver 内嵌，随机端口，见 `tools/.pgdsn`） | 16.15（系统服务，端口 5432） |
| SQLAlchemy | 2.1.9 | 2.1.9 |
| 驱动 | psycopg2 2.9.13 | psycopg2 |
| `sha256sum -c SHA256SUMS` | 35 条 0 失败 | 35 条 0 失败 |
| `verify.py` 全量 SUMMARY | **25/25 PASS / SKIP 0** | **25/25 PASS / SKIP 0** |
| 单元测试 | 35 passed | 35 passed |
| 变异测试 | CAUGHT 16 / MISSED 0 / INVALID 0 | CAUGHT 16 / MISSED 0 / INVALID 0 |
| 注入测试 | 13/13，未抓 0，失效 0 | 13/13，未抓 0，失效 0 |
| P95（进程内 TestClient） | 64.4ms / 预算 500ms | 见该机 `docs/perf.json`（由本机重跑生成） |
| 纯 LF 断言 | 含 CR 的文件：无 | 含 CR 的文件：无 |
| PII 全树扫描 | hits=0 | hits=0 |

## zip 字节差异（预期内，不是缺陷）

同一份源码在两平台打出的 zip **字节不同**：

```
Windows  dist/s6_comm_014_commission_records.zip  109672 B  3ae7719b…f34af
Ubuntu   dist/s6_comm_014_commission_records.zip  109675 B  9d7b977e…b9f7d
```

原因是 zlib 的 deflate 实现不同（Python 3.11 vs 3.12、不同 zlib 版本），压缩后的字节
必然不同。可核对的判据不是 zip 的哈希，而是 **包内 34 个条目逐字节相同**——
两平台 `verify.py` 都执行了这条断言并 PASS（`zip 内 34 个文件与磁盘逐字节相同`），
`sha256sum -c SHA256SUMS` 也都是 30 条 0 失败。

所以本包的自洽声明是「**包内文件内容一致**」，不声称「两平台 zip 字节一致」。
同一平台连打两次 zip 是字节相同的（固定 `date_time` 与 `external_attr`，幂等）。

## 本轮由跨平台实跑抓出来的缺陷

1. **迁移测试硬编码了本机端口**
   Windows 上 PG 恰好在那个端口，`pytest` 全绿；Ubuntu 的 PG 在 5432，该条直接
   `connection to server at "127.0.0.1", port <本机端口> failed: Connection refused`。
   改为从 `COMMISSION_DATABASE_URL` 解析 host/port/user/password（`make_url`），
   两平台都通过。判据：交付件里凡是「本机才有」的常量都不能进断言。

2. **运行产物被纳进了 SHA256SUMS**
   `docs/perf.json` / `docs/perf_http.json` 每跑一次测试就被重写，却在校验和清单里。
   买家按 README 跑完测试再 `sha256sum -c` 必然 mismatch，看起来像文件被篡改。
   改为「进 zip 供人读、不进校验和」，并把排除规则收敛到 `packlib.sums_skips()`
   单一来源（`make_zip` 的自洽检查也调它，避免我另写一份规则再次漂移）。

3. **`tools/.pgdsn` 混进交付包**
   那是本机开发库的连接串（`tools/pgdev.py` 写出来的），与买家毫无关系。
   已在 `packlib.SKIP_NAMES` 显式点名排除——隐藏文件不能靠「点开头一律排除」来挡，
   那会把 `.gitignore` / `.gitattributes` 一起排掉。

4. **打包白名单漏了 `alembic.ini` / `migrations/` / `verify.py`（买家侧必崩）**
   源码树里这几样都在，`verify.py` 的「工单交付物逐项存在」也全绿——因为那条检查
   `os.path.isfile()` 查的是**源码树**，而买家拿的是 **zip**。实际打出来的包里
   既没有 `verify.py`（README 与 ACCEPTANCE 明写的复核命令），也没有 `alembic.ini`
   与 `migrations/`（`pytest tests/test_schema_contract.py` 会直接崩）。
   修法：把白名单逻辑抽成 `packlib.collect(root)` 一处实现，`make_zip` 与 `verify`
   共用；并新增断言「打包白名单覆盖工单交付物全集（含 verify.py）」，以及注入
   **I13（从白名单里删掉 alembic.ini）**——它专抓这一类：源码树在、包内缺。
   判据：凡是「某文件必须存在」的断言，都要问一句「查的是源码树还是买家会拿到的那份」。

## 复跑命令

```bash
git clone <repo> && cd <repo>
sha256sum -c SHA256SUMS            # 35 条应全 OK

export COMMISSION_DATABASE_URL=postgresql://user:pass@host:5432/db
python -m pip install -r requirements.txt
python tools/seed.py --reset --rows 50000
python -m pytest -v tests          # 35 passed
python verify.py                   # 全量：25/25 PASS / SKIP 0
```
