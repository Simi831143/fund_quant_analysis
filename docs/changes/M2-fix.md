# M2 复核补丁交付说明（M2-fix）

> 交付时间：2026-12-04  
> 对应依据：`docs/HANDOFF.md`（已重读更新后的 §0.7 与 §0.2、§0.4）及 M2 复核补丁清单 P0–P6  
> 范围说明：仅记录本次补丁改动、核查结论、命令运行结果及完整验收输出；`fund_nav_adj` 中 `calc_version='v1'`（38,961,390 行）完整保留未删；未启动或续跑 M3 任务。

---

## 1. 改动文件清单

| 文件 | 改动内容 |
|---|---|
| `fund_quant/exceptions.py` | **新增**：定义不可恢复任务异常基类 `FatalTaskError`、`TushareFatalError`、`TushareAuthError`、`TusharePermissionError` |
| `fund_quant/config.py` | 为 `Settings.pg_password` 与 `Settings.tushare_token` 添加 `repr=False`，防止异常回溯打印密钥 |
| `fund_quant/sources/tushare_client.py` | **P1**：基于中转实测报错识别 token 失效与无权限两类错误，零重试直接抛出致命异常、记录“Tushare token 失效，请续期后重跑同一命令续传”，并对回显 token 做脱敏；**P2**：落盘文件名改为 `<hash>_<HHMMSS_ffffff>_<seq:04d>.json.gz` 并以 `"xb"` 独占写入防止同日覆盖 |
| `fund_quant/sources/akshare_client.py` | **P2**：同步将落盘文件名改为 `<hash>_<HHMMSS_ffffff>_<seq:04d>.json.gz` 并以 `"xb"` 独占写入防止同日覆盖 |
| `fund_quant/collect/checkpoint.py` | **P1**：`run_resumable` 支持 `FatalTaskError` 熔断（单线程与线程池滑动窗口模式均立即中止、不再提交后续 key、不把中断 key 记为 `failed`，保留已 `ok` 的 key 与待跑队列，续期后重跑同一命令即可续传） |
| `fund_quant/collect/upsert.py` | 修复 `_bulk_copy_upsert` 在行数 `>= 10000` 走 `COPY` 路径时未填充 SQLAlchemy Python 默认值列（如 `Fund.source='tushare'`）导致的 `NotNullViolation`（P3 重拉 `fund_basic` 时暴露） |
| `fund_quant/calc/nav_adj.py` | **P4**：抽取共用 `resolve_split_events`，将拆分判定容差改为随比例变化 `\|ln(实际) - ln(1/ratio)\| < 0.5 × \|ln ratio\|` 且 `<= base_tol`，并在 `err <= base_tol` 时结合 `accum_nav` 局部斜率佐证小比例/高波动日折算；**P5**：将货币基金（`fund_type='货币型'`）在 v2 中显式标为不适用（保留 1:1 行，`adj_factor`/`adj_nav` 全部置 `NULL`） |
| `fund_quant/calc/validate_m2.py` | **P5**：`nav_jump_without_event` 及 `accum_nav_mismatch_with_split` 改为复用 `resolve_split_events`，按**实际生效日**（含拆分顺延后的日期）匹配事件 |
| `scripts/check_m2.py` | **P5**：新增断言 10（存续基金净值过期却未登记 `live_fund_nav_stale` 为 0）与断言 11（货币基金 v2 全部标为不适用 `NULL` 且与 `fund_nav` 1:1 对齐） |
| `scripts/run_m2_fix_recalc.py` | **新增**：定向重算本次受 P4/P5 影响的 4,721 只基金（全部含拆分、货币、跳变告警基金），输出前后精准 diff 报告（`logs/m2_fix_diff_20261204.json`），不动 `v1` |
| `tests/test_checkpoint.py` | **P1**：新增 token 失效熔断（零重试、脱敏、中文日志、保留 ok、续期续跑）与无权限线程池熔断 2 个用例 |
| `tests/test_raw_archive.py` | **新增（P2）**：测试 `tushare_client` 与 `akshare_client` 同日同参连续调用不覆盖、两份原始文件内容均完整留存 |
| `tests/test_nav_adj.py` | **P4/P5**：新增比例 1.10 净值不变必须拒判、0.5% 小折算 `accum_nav` 佐证 vs 假折算拒判、货币基金 v2 标不适用输出 `NULL` 3 个用例 |
| `tests/test_validate_m2.py` | **P5**：新增拆分顺延至 T+1 时按实际生效日匹配事件（T+1 不误报跳变、T 若有无关跳变仍告警）用例 |

---

## 2. 逐项修复与核查结果（P0–P6）

### P0：暂停后台 M3/M4 原始回补与 `fund_portfolio` 失败归因

- **停止状态**：已于 `2026-12-03 23:14:03` 停止后台进程 `scripts/run_tushare_m3m4_raw.py`（核查无残留 Python 进程，最近 5 分钟内落盘的 214 个 `fund_share` `.json.gz` 文件逐个解压校验损坏数 = **0**）。所有已落盘原始文件及 `collect_task` 记录完整保留未删；未做任何重试。
- **停下时 `collect_task` 各接口统计**：

| 任务（`collect_task.task`） | 总 key 数 | `ok` | `failed` | 待跑（pending） | 已归档总行数 |
|---|---:|---:|---:|---:|---:|
| `raw_m4_shibor` | 1 | 1 | 0 | 0 | 5,012 |
| `raw_m4_index_basic` | 7 | 7 | 0 | 0 | 18,806 |
| `raw_m4_index_daily` | 18 | 18 | 0 | 0 | 100,253 |
| `raw_m4_index_global` | 10 | 10 | 0 | 0 | 81,020 |
| `raw_m4_fund_daily` | 3,050 | 3,050 | 0 | 0 | 3,295,777 |
| `raw_m4_fund_adj` | 3,050 | 3,050 | 0 | 0 | 3,463,526 |
| `raw_m3_fund_portfolio` | 115 | 81 | 34 | 0 | 1,698,254 |
| `raw_m3_fund_share` | 33,594 | 30,322 | 0 | 3,272 | 1,578,257 |

- **`raw_m3_fund_portfolio` 34 个 `failed` 的确切报错原因**：
  - 34 个失败报告期为：`20141231`、`20150630..20211231` 的全部中报/年报（共 14 期）以及 `20220331..20260930` 的全部季报/中报/年报（共 19 期），合计 34 期。
  - **报错文本全部一致**：`Exception: 参数校验失败, offset`。
  - **日志定位**：核查 `logs/tushare_m3m4_raw_20261203.log` 确认，全部 34 期均在 `page=20, offset=100000` 取回满页 5,000 行后，于下一页 **`offset=105000`** 被服务端直接拒绝；而成功的 81 期最大仅翻到 `offset=95000`（`20140630`）。即 Tushare 中转对 `offset` 存在服务端硬上限 **`offset <= 100000`**，单期持仓超过 105,000 行的报告期无法仅靠 `period` 参数翻页拉完。
  - **后续计划**：遵守修订后的 HANDOFF §0.7，待 M2 审核通过、M3 正式启动后再续跑 `raw_m3_fund_share` 剩余 3,272 只基金，并对这 34 个超长报告期改为按 `ts_code`（或 `period + ts_code`）分片采集。

---

### P1：Tushare token 失效 / 无权限熔断

- **中转实际报错文本实测（2026-12-03）**：
  - 使用无效 token 调用 `trade_cal(exchange="SSE", start_date="20261201", end_date="20261201")`：`Exception: token不对，您传过来的是<token>请确认`。
  - 使用当前 token 调用无权限接口 `yc_cb`：`Exception: 请联系管理员添加此权限`。
  - **额外安全加固**：实测发现中转会在 `token不对` 报错中**原样回显传入的 token 字符串**，因此在 `tushare_client.redact_secret()` 中对 `settings.tushare_token` 及正则 `您传过来的是...请确认` 统一替换为 `***`，确保无论日志还是 `fetch_log.error` 均不会泄露真实 token。
- **熔断机制实现**：
  - `tushare_client._call` 通过 `classify_tushare_error` 识别两类报错（覆盖中转实测文本及 Tushare 常见认证/权限文案），将其转换为 `TushareAuthError` / `TusharePermissionError`（继承 `FatalTaskError`），tenacity `retry_if_exception` 判定为不可重试（**0 次重试**）。
  - `tushare_client.query` 与 `checkpoint.run_resumable` 捕获 `TushareAuthError` 时明确记录错误日志：`Tushare token 失效，请续期后重跑同一命令续传`。
  - `run_resumable` 在单线程与线程池模式均使用 `abort_event` + 滑动窗口提交（最多同时在途 `workers` 个 key）：触发 `FatalTaskError` 后立即停止提交新 key、取消未启动任务、**不写入 `status='failed'`**，已完成的 key 保持 `ok`，未跑与中断的 key 保持待跑，续期后重跑同一命令直接续传。
- **pytest 覆盖**：`test_p1_token_expired_circuit_breaker_no_retry_and_resume`、`test_p1_permission_error_aborts_multithread_without_calling_remaining_keys` 均通过。

---

### P2：原始落盘文件不覆盖（HANDOFF §0.2）

- `tushare_client._raw_path` 与 `akshare_client._raw_path` 均改为：
  `<raw_dir>/<source>/<api>/<YYYYMMDD>/<sha1[:12]>_<HHMMSS_ffffff>_<seq:04d>.json.gz`
  其中 `<seq>` 由进程内线程锁单调递增，落盘时结合操作系统独占创建模式 `open(path, "xb")` + `gzip.GzipFile`（发生 `FileExistsError` 自动递增重试），确保同日、同微秒、多线程乃至多进程以相同参数重复调用时绝不覆盖先前文件。
- 历史已落盘文件保持原路径不动。
- **pytest 覆盖**：`tests/test_raw_archive.py` 验证 `tushare_client.query` 与 `akshare_client.call` 同日同参连续调用 2 次均产生 2 个不同文件且内容各自完整保留。

---

### P3：孤儿代码从 20 涨到 61 核查与 `fund_basic` 重拉

1. **重新分页拉取 `fund_basic` 并 upsert**：
   - 执行命令：`.\.venv\Scripts\python.exe -X utf8 -m fund_quant.cli funds`（耗时 `221.1s`，退出码 `0`）。
   - 返回结果：场内 `market='E'` 共 `3,050` 行（L=2,294, D=681, I=0），场外 `market='O'` 共 `30,544` 行（L=25,507, D=4,414, I=0），合计去重 **`33,594` 行**，与 M1 完全一致，**0 新增代码**。
   - 重拉后复查孤儿代码：`61` 个中进入 `fund` 表为 `0`，剩余孤儿代码仍为 **`61` 个**（已全部登记 `nav_code_not_in_fund`）。
   - *附注*：首次运行 `cli funds` 时暴露 `upsert._bulk_copy_upsert` 在 33,594 行走 `COPY` 路径时未填充 `Fund.source='tushare'`（Python 侧默认值而非 PG `server_default`），已修复并重跑通过。

2. **为何重拉 3 个缺口日会多出 41 个不在 `fund` 表里的代码？**
   - 全量回补 `fund_nav_backfill` 是**按 `fund` 表已有 `ts_code` 遍历拉取**的，不可能引入表外代码；而 A1 按 `nav_date`（`2021-09-06`、`2021-12-27`、`2024-09-11`）拉取全市场当日净值时，Tushare 会返回其净值库当日全部代码——包括 `fund_basic` 未收录的**转型前 `!1` 历史后缀代码（23 个）**、**已迁为 `.SZ/.SH` 的历史 `.OF` 代码（12 个）**以及**后端收费/特殊老份额代码（6 个）**，合计正好新增 **41 个**孤儿代码。
   - **3 个缺口日带入的 41 个代码完整清单**：
     - 转型前 `!1` 代码（23 个）：`000104!1.OF`、`001074!1.OF`、`001296!1.OF`、`002504!1.OF`、`002505!1.OF`、`004451!1.OF`、`004452!1.OF`、`004534!1.OF`、`004535!1.OF`、`004881!1.OF`、`005850!1.OF`、`006258!1.OF`、`006531!1.OF`、`010311!1.OF`、`010506!1.OF`、`013277!1.OF`、`013711!1.OF`、`110011!1.OF`、`161022!1.SZ`、`162717!1.SZ`、`501049!1.SH`、`501063!1.SH`、`501201!1.SH`
     - LOF/ETF 历史 `.OF` 代码（12 个）：`160814.OF`、`161730.OF`、`162907.OF`、`164212.OF`、`164811.OF`、`168205.OF`、`501041.OF`、`501042.OF`、`501216.OF`、`501226.OF`、`506008.OF`、`560620.OF`
     - 后端收费/特殊老代码（6 个）：`000353.OF`、`006050.OF`、`051011.OF`、`100036.OF`、`37001B.OF`、`519681.OF`

3. **全部 61 个孤儿代码分类明细**：

| 分类 | 数量 | 来源 | 代码清单 | 原因说明 |
|---|---:|---|---|---|
| **1. LOF/ETF 后缀迁移或跨市场后缀不一致** | **15** | 3 缺口日 12 + `12-01` 3 | `160814.OF`, `161730.OF`, `162907.OF`, `164212.OF`, `164811.OF`, `168205.OF`, `501041.OF`, `501042.OF`, `501216.OF`, `501226.OF`, `506008.OF`, `560620.OF`, `159039.OF`, `501054.SZ`, `501066.SZ` | 前 13 只在 `fund` 表中已存在同 6 位号的 `.SZ/.SH` 记录（其中 `161730/164212/501226` 即 A2 确认的历史 `.OF` LOF）；`501054.SZ`、`501066.SZ` 在 `fund` 表已有 `.OF` 和 `.SH`，系 Tushare `2026-12-01` 误返回 `.SZ` 后缀 |
| **2. 新成立尚未进 `fund_basic`** | **17** | 全部来自 `2026-12-01` `nav_daily` | `020794.OF`, `030119.OF`, `030242.OF`, `030245.OF`, `031222.OF`, `031301.OF`, `031323.OF`, `031681.OF`, `031706.OF`, `031860.OF`, `031888.OF`, `031966.OF`, `032040.OF`, `032103.OF`, `032109.OF`, `032157.OF`, `032160.OF` | 均为近期新成立场外基金份额，Tushare `fund_nav(nav_date=20261201)` 已开始更新净值，但截至 `2026-12-03` 重拉 `fund_basic` 仍未入库 |
| **3. 其他（`!1` 转型前旧代码 + 后端/特殊老代码）** | **29** | 全部来自 3 个缺口日 | **23 个 `!1` 代码**（清单见上，均一一对应 `fund` 表同号主代码，如 `110011!1.OF`→`110011.OF`）；**6 个后端/特殊老代码**：`000353.OF`, `006050.OF`, `051011.OF`, `100036.OF`, `37001B.OF`, `519681.OF` | `!1` 系 Tushare 保留的转型前历史净值代码，`fund_basic` 不返回；`100036.OF`/`519681.OF`/`051011.OF` 分别为 `A/B` 合并列示基金（如富国优化增强、交银增利、博时策略）的后端 B 份额代码，`37001B.OF` 为摩根货币辅助代码，`000353.OF`/`006050.OF` 为 `fund_basic` 未收录的老代码 |

---

### P4：拆分判定容差改为随比例变化

- **新规则（已写入 `fund_quant/calc/nav_adj.py` `resolve_split_events` 及文档）**：
  1. **主判定（`unit_nav` 比例自适应对数容差）**：
     $$\text{err}_k = \left|\ln\left(\frac{u_k + d_k}{u_{k-1}}\right) - \ln\left(\frac{1}{r}\right)\right| = \left|\ln\left(\frac{(u_k + d_k)\cdot r}{u_{k-1}}\right)\right|$$
     要求同时满足：**$\text{err}_k < 0.5 \times |\ln r|$** 且 **$\text{err}_k \le \text{base\_tol}$**（权益/混合/REITs/其他 `0.15`，债券 `0.05`，货币 `0.02`），即有效容差 $\text{eff\_tol} = \min(\text{base\_tol},\ 0.5\times|\ln r|)$。净值未变动时 $\text{err}_k = |\ln r|$，绝不可能通过检验。
  2. **小比例/高波动日 `accum_nav` 局部斜率佐证**：
     实测发现股票指数基金大量 0.4%–3% 常规定期折算（如基准基金 `161725.SZ` `2017-12-15` `ratio=1.004454`、`2020-12-15` `ratio=1.005444`，或 `2016-01-04` 熔断大跌日）单日市场波动远超 `0.5 × |ln r|`（仅 0.2%–1.5%）。在满足 `err_k <= base_tol` 且存在 `accum_nav` 时，利用前 15 个非分红净值日估算局部斜率 $S = \text{median}(\Delta a / \Delta u)$ 消除市场涨跌噪声，检验残差：
     $$\text{obs} = (a_k - a_{k-1}) - S\cdot(u_k + d_k - u_{k-1}), \quad \text{exp} = S\cdot u_k\cdot(r - 1)$$
     仅当 $|\text{obs} - \text{exp}| < 0.5\times|\text{exp}|$ 且 $|\text{obs} - \text{exp}| \le \max(0.0015,\ 0.25\times|\text{exp}|)$ 时佐证通过。若未发生拆分（$\text{obs}=0$），则 $|\text{obs}-\text{exp}| = |\text{exp}|$，**严格不通过**。
  3. 当 `T` 仅靠巧合通过小比例 `unit_nav` 判定但 `accum_nav` 明确佐证发生在 `T+1` 时，亦顺延至 `T+1`。

- **改动前后数量变化**（来源 `logs/m2_fix_diff_20261204.json`）：

| 规则 | 改动前（条 / 只） | 改动后（条 / 只） | 净变化 | 增减拆分 |
|---|---:|---:|---:|---|
| `split_date_shifted` | 69 / 35 | **151 / 38** | **+82 / +3** | 新增 83 条真实 T+1 顺延，移出 1 条（`000674.OF` 改判不符） |
| `split_unmatched` | 99 / 87 | **154 / 112** | **+55 / +25** | **新增 62 条**（P4 严格容差捕获），移出 7 条（货币 ETF 转归 P5 不适用） |
| `adj_unreliable` | 654 / 654 | **669 / 669** | **+15 / +15** | **新增 22 只**非分级子份额基金，移出 7 只（货币 ETF 转归 P5 不适用） |
| `adj_nav_ret_mismatch` | 6,364 / 2,207 | **6,207 / 2,187** | **-157 / -20** | 新增顺延修正了一批小比例 T+1 折算偏差 |
| `nav_jump_without_event` | 13,401 / 2,729 | **13,340 / 2,658** | **-61 / -71** | P5 改为按实际生效日匹配，消除顺延日误报 |

  - 移出 `split_unmatched` / `adj_unreliable` 的 7 只货币 ETF（P5 改标不适用）：`159001.SZ`、`159002.OF`、`159003.SZ`、`159004.OF`、`511650.SH`、`511680.SH`、`511830.SH`。
  - 新增 `adj_unreliable` 的 22 只基金：`000091.OF`、`000246.OF`、`000674.OF`、`160620.SZ`、`160626.SZ`、`160915.SZ`、`161016.OF`、`161819.OF`、`163209.SZ`、`163909.OF`、`165518.OF`、`165523.OF`、`165524.OF`、`166013.OF`、`166021.OF`、`166106.OF`、`168203.SZ`、`184705.SZ`、`502003.SH`、`502010.SH`、`502048.SH`、`502053.SH`（另 28 条新增 `split_unmatched` 落在原本已标 `adj_unreliable` 的分级子份额或含其他不符拆分的基金中）。

- **全部 62 条新判为不符（`split_unmatched`）的拆分清单**：

| # | `ts_code` | 基金简称 | 类型 | `split_date` | `ratio` | `eff_tol` | `T` 误差(`err`/`raw`) | `T+1` 误差(`err`/`raw`) |
|---:|---|---|---|---|---:|---:|---|---|
| 1 | `000091.OF` | 信诚新双盈分级债券 | 债券型 | 2018-05-07 | 0.995000 | 0.0025 | 0.0070 / 0.0120 | 0.0040 / 0.0010 |
| 2 | `000092.OF` | 信诚新双盈分级债券-A | 债券型 | 2014-09-09 | 1.016849 | 0.0084 | 0.0167 / 0.0000 | 0.0167 / 0.0000 |
| 3 | `000246.OF` | 博时月月薪定期支付债券 | 债券型 | 2019-05-06 | 1.002507 | 0.0013 | 0.0015 / 0.0010 | 0.0067 / 0.0042 |
| 4 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2014-03-07 | 1.012192 | 0.0061 | 0.0121 / 0.0000 | 0.0121 / 0.0000 |
| 5 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2014-06-09 | 1.012877 | 0.0064 | 0.0128 / 0.0000 | 0.0128 / 0.0000 |
| 6 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2014-09-09 | 1.012603 | 0.0063 | 0.0125 / 0.0000 | 0.0125 / 0.0000 |
| 7 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2014-12-09 | 1.012466 | 0.0062 | 0.0124 / 0.0000 | 0.0124 / 0.0000 |
| 8 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2015-03-09 | 1.011342 | 0.0056 | 0.0113 / 0.0000 | 0.0113 / 0.0000 |
| 9 | `000383.OF` | 富国恒利分级债券-A | 债券型 | 2015-12-09 | 1.008975 | 0.0045 | 0.0089 / 0.0000 | 0.0089 / 0.0000 |
| 10 | `000428.OF` | 易方达聚盈分级债券 | 债券型 | 2018-08-13 | 1.001580 | 0.0008 | 0.0013 / 0.0029 | 0.0017 / 0.0001 |
| 11 | `000428.OF` | 易方达聚盈分级债券 | 债券型 | 2019-02-11 | 1.001082 | 0.0005 | 0.0015 / 0.0026 | 0.0014 / 0.0003 |
| 12 | `000674.OF` | 中海中短债债券-A | 债券型 | 2017-03-06 | 1.001131 | 0.0006 | 0.0989 / 0.1000 | 0.0011 / 0.0000 |
| 13 | `150092.SZ` | 诺德深证300指数分级-A | 股票型 | 2014-01-02 | 1.030000 | 0.0148 | 0.0287 / 0.0583 | 0.0296 / 0.0000 |
| 14 | `150164.SZ` | 东吴中证可转债指数分级-优先 | 债券型 | 2017-12-05 | 1.000616 | 0.0003 | 0.0006 / 0.0000 | 0.0006 / 0.0000 |
| 15 | `150241.SZ` | 富国中证银行指数分级-A | 股票型 | 2019-05-09 | 1.004765 | 0.0024 | 0.0048 / 0.0000 | inf / 0.0000 |
| 16 | `150242.SZ` | 富国中证银行指数分级-B | 股票型 | 2019-05-09 | 0.995235 | 0.0024 | 0.0437 / 0.0389 | inf / 0.0000 |
| 17 | `160620.SZ` | 鹏华中证A股资源产业指数(LOF)-A | 股票型 | 2014-01-02 | 1.000422 | 0.0002 | 0.0299 / 0.0303 | 0.0099 / 0.0103 |
| 18 | `160626.SZ` | 鹏华中证信息技术指数(LOF)-A | 股票型 | 2016-01-04 | 1.007968 | 0.0040 | 0.0885 / 0.0964 | 0.0154 / 0.0234 |
| 19 | `160915.SZ` | 大成景丰债券(LOF) | 债券型 | 2013-11-19 | 0.999348 | 0.0003 | 0.0007 / 0.0000 | 0.0007 / 0.0000 |
| 20 | `161016.OF` | 富国天盈债券(LOF)-A | 债券型 | 2011-11-22 | 1.022937 | 0.0113 | 0.0227 / 0.0000 | 0.0227 / 0.0000 |
| 21 | `161016.OF` | 富国天盈债券(LOF)-A | 债券型 | 2012-11-22 | 1.024634 | 0.0122 | 0.0243 / 0.0000 | 0.0243 / 0.0000 |
| 22 | `161819.OF` | 银华中证内地资源主题指数分级 | 股票型 | 2014-01-02 | 1.000561 | 0.0003 | 0.0075 / 0.0081 | 0.0035 / 0.0041 |
| 23 | `163209.SZ` | 诺安创业板指数增强(LOF)-A | 股票型 | 2016-01-04 | 1.005553 | 0.0028 | 0.0826 / 0.0881 | 0.0101 / 0.0156 |
| 24 | `163909.OF` | 中海惠丰纯债分级债券 | 债券型 | 2014-09-12 | 1.022685 | 0.0112 | 0.0253 / 0.0029 | 0.0234 / 0.0010 |
| 25 | `165518.OF` | 信诚双盈债券(LOF)-A | 债券型 | 2015-04-10 | 1.022438 | 0.0111 | 0.0222 / 0.0000 | 0.0222 / 0.0000 |
| 26 | `165523.OF` | 中信保诚中证信息安全A | 股票型 | 2017-12-05 | 1.027964 | 0.0138 | 0.0315 / 0.0591 | 0.0473 / 0.0197 |
| 27 | `165523.OF` | 中信保诚中证信息安全A | 股票型 | 2019-12-05 | 1.018249 | 0.0090 | 0.0157 / 0.0024 | 0.0237 / 0.0057 |
| 28 | `165524.OF` | 中信保诚中证智能家居A | 股票型 | 2019-12-05 | 1.018414 | 0.0091 | 0.0199 / 0.0016 | 0.0304 / 0.0122 |
| 29 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2012-10-15 | 1.023750 | 0.0117 | 0.0235 / 0.0000 | 0.0235 / 0.0000 |
| 30 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2013-04-15 | 1.021192 | 0.0105 | 0.0210 / 0.0000 | 0.0210 / 0.0000 |
| 31 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2013-10-15 | 1.021308 | 0.0105 | 0.0211 / 0.0000 | 0.0211 / 0.0000 |
| 32 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2014-04-15 | 1.021192 | 0.0105 | 0.0210 / 0.0000 | 0.0210 / 0.0000 |
| 33 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2014-10-15 | 1.021308 | 0.0105 | 0.0211 / 0.0000 | 0.0211 / 0.0000 |
| 34 | `166013.OF` | 中欧信用增利债券(LOF)-A | 债券型 | 2015-04-15 | 1.021192 | 0.0105 | 0.0210 / 0.0000 | 0.0210 / 0.0000 |
| 35 | `166017.OF` | 中欧纯债分级债券-A | 债券型 | 2013-07-30 | 1.021075 | 0.0104 | 0.0209 / 0.0000 | 0.0209 / 0.0000 |
| 36 | `166017.OF` | 中欧纯债分级债券-A | 债券型 | 2014-07-30 | 1.021075 | 0.0104 | 0.0209 / 0.0000 | 0.0209 / 0.0000 |
| 37 | `166017.OF` | 中欧纯债分级债券-A | 债券型 | 2015-01-30 | 1.021425 | 0.0106 | 0.0212 / 0.0000 | 0.0212 / 0.0000 |
| 38 | `166017.OF` | 中欧纯债分级债券-A | 债券型 | 2015-07-30 | 1.019836 | 0.0098 | 0.0196 / 0.0000 | 0.0196 / 0.0000 |
| 39 | `166021.OF` | 中欧纯债添利分级债券 | 债券型 | 2015-11-27 | 1.000831 | 0.0004 | 0.0025 / 0.0033 | 0.0141 / 0.0133 |
| 40 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2014-05-27 | 1.024299 | 0.0120 | 0.0240 / 0.0000 | 0.0240 / 0.0000 |
| 41 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2014-11-27 | 1.024701 | 0.0122 | 0.0244 / 0.0000 | 0.0244 / 0.0000 |
| 42 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2015-05-27 | 1.023059 | 0.0114 | 0.0228 / 0.0000 | 0.0228 / 0.0000 |
| 43 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2015-11-27 | 1.020921 | 0.0104 | 0.0207 / 0.0000 | 0.0207 / 0.0000 |
| 44 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2016-05-27 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0168 / 0.0000 |
| 45 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2016-11-25 | 1.016907 | 0.0084 | 0.0168 / 0.0000 | 0.0168 / 0.0000 |
| 46 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2016-12-01 | 1.000058 | 0.0000 | 0.0001 / 0.0000 | 0.0001 / 0.0000 |
| 47 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2017-06-01 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0168 / 0.0000 |
| 48 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2017-12-01 | 1.017047 | 0.0085 | 0.0169 / 0.0000 | 0.0179 / 0.0010 |
| 49 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2018-06-01 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0178 / 0.0010 |
| 50 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2018-11-30 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0178 / 0.0010 |
| 51 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2019-05-31 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0178 / 0.0010 |
| 52 | `166022.OF` | 中欧纯债添利分级债券-A | 债券型 | 2019-11-29 | 1.016953 | 0.0084 | 0.0168 / 0.0000 | 0.0168 / 0.0000 |
| 53 | `166106.OF` | 信达澳银鑫安债券(LOF)-A | 债券型 | 2013-11-06 | 1.019660 | 0.0097 | 0.0195 / 0.0000 | 0.0195 / 0.0000 |
| 54 | `168203.SZ` | 国联国证钢铁行业指数-A | 股票型 | 2018-12-14 | 1.001973 | 0.0010 | 0.0239 / 0.0258 | 0.0074 / 0.0054 |
| 55 | `184705.SZ` | 博时裕泽封闭 | 股票型 | 2009-11-23 | 1.193840 | 0.0886 | 0.1412 / 0.0360 | 0.2143 / 0.0371 |
| 56 | `502003.SH` | 易方达中证军工指数(LOF)-A | 股票型 | 2016-07-07 | 1.009275 | 0.0046 | 0.0137 / 0.0229 | 0.0187 / 0.0094 |
| 57 | `502003.SH` | 易方达中证军工指数(LOF)-A | 股票型 | 2019-07-05 | 1.013014 | 0.0065 | 0.0073 / 0.0203 | 0.0181 / 0.0310 |
| 58 | `502010.SH` | 易方达中证全指证券公司指数(LOF)-A | 股票型 | 2017-07-07 | 1.020145 | 0.0100 | 0.0128 / 0.0071 | 0.0276 / 0.0077 |
| 59 | `502010.SH` | 易方达中证全指证券公司指数(LOF)-A | 股票型 | 2020-07-07 | 1.016683 | 0.0083 | 0.0230 / 0.0395 | 0.0777 / 0.0612 |
| 60 | `502040.SH` | 长盛上证50指数(LOF) | 股票型 | 2019-11-29 | 1.019864 | 0.0098 | 0.0108 / 0.0305 | 0.0205 / 0.0008 |
| 61 | `502048.SH` | 易方达上证50指数(LOF)-A | 股票型 | 2020-04-14 | 1.024604 | 0.0122 | 0.0159 / 0.0084 | 0.0172 / 0.0071 |
| 62 | `502053.SH` | 长盛中证全指证券公司指数(LOF)-A | 股票型 | 2018-11-30 | 1.005003 | 0.0025 | 0.0132 / 0.0083 | 0.0320 / 0.0270 |

*(注：#55 `184705.SZ 2009-11-23 ratio=1.193840` 即典型被旧 `0.15` 绝对容差放过而净值实际未折算的假阳性；#2/#4–9/#14–15/#20–21/#25/#29–38/#40–53 均为净值不变 `raw=0.0000` 的分级债 A/LOF-A 折算；#56–62 等沪市 502xxx/165xxx 股票 LOF 因当日 `accum_nav` 为空无法佐证，按保守原则记为不符并标为 `adj_unreliable`。)*

---

### P5：补齐验收项与说明

1. **`check_m2.py` 新增断言 10**：独立重算全部存续基金（`status='L'`）最新净值日相对市场参考日 `2026-12-02` 的上交所交易日滞后天数，并按披露频率阈值（日频 10d、周频/定开 15d、货币 10d、场内定期披露 C-REITs 150d）判定过期状态，断言“净值过期但未登记 `live_fund_nav_stale` 的数量 == 0”，结果：**PASS（registered=1,097，unregistered=0，exempt_periodic_reits=23）**。

2. **`live_fund_nav_stale` 1,097 只 vs 复核统计 1,118 只（差 21 只）的原因**：
   - 在 `fund_nav` 中，全部存续且有净值的基金共 `27,783` 只。
   - 若按单一截止日 `max(nav_date) < 2026-11-15`（或相对 `2026-12-01` 落后 > 11 交易日 / > 15 自然日）统计，正好为 **`1,118` 只**；若按 `max(nav_date) <= 2026-11-16`（相对 `2026-12-02` 落后 > 10 交易日）统计，共 **`1,120` 只**。
   - 其中 **23 只**为场内定期披露型 C-REITs（`fund_type='REITs', market='E'`），最新净值日在 `2026-05-07` 至 `2026-11-16` 之间（滞后 11–141 个交易日，均 `<= 150` 个交易日正常半年/定期披露阈值，不判过期）；在这 23 只中，**22 只**的 `max(nav_date) <= 2026-11-03`（落在 `< 2026-11-15` 内），另外 1 只为 `508606.SH`（`2026-11-16`）。
   - 同时 `validate_m2` 的市场参考日 `_get_market_ref_date` 取到的是 `2026-12-02`（当日有 11,483 只基金净值 >= 10,000 阈值），因此额外多标出了 **1 只**日频债券基金 `012169.OF`（工银瑞信中债3-5年国开行债券指数-E，`last_nav=2026-11-16`，相对 `12-02` 滞后 `12 > 10` 交易日）。
   - 算术核对严格闭环：**`1,118 - 22（正常披露窗口内的场内 C-REITs）+ 1（012169.OF）= 1,097`**（且 `1,120 - 23 = 1,097`，0 遗漏）。

3. **`nav_jump_without_event` 按“实际生效日”匹配事件**：
   - **之前未改，本次已改**：此前 `validate_m2.py` 仅将原始 `fund_split.split_date` 加入 `event_dates`；本次已改为调用与 `nav_adj.py` 共用的 `resolve_split_events`，将**顺延后的实际生效日**写入 `event_dates`（同时 `accum_nav_mismatch_with_split` 也按实际生效日累乘拆分因子）。全市场重跑后 `nav_jump_without_event` 由 `13,401` 条（2,729 只）降至 `13,340` 条（2,658 只），净消除 61 条顺延日误报。
   - **已补 pytest**：`tests/test_validate_m2.py::test_p5_nav_jump_matches_shifted_split_effective_date` 验证顺延至 T+1 的大额折算不再在 T+1 误报，且若 T 日存在无关跳变仍能正确报警。

4. **货币基金在 v2 中的处理方式与断言**：
   - **处理方式（标为不适用 / N/A）**：遵守 HANDOFF §7 M5（“货币基金不算净值类指标，改为统计 7 日年化收益的均值和最近值”）及 B4（“不要输出看起来正常、实际错误的序列”）。此前 v2 对 1,038 只货币基金输出了恒等于 `1.000000` 的伪复权序列（隐含收益 0%）。本次修改 `compute_fund_nav_adj_v2`：对所有 `fund_type == '货币型'` 的基金，**不参与复权净值计算，显式标为不适用**——保留与 `fund_nav` 严格 1:1 对应的 `(ts_code, nav_date, calc_version='v2')` 行，但 **`adj_factor` 与 `adj_nav` 全部置为 `NULL`**，且不再产生 `split_unmatched` / `adj_unreliable` 噪音记录。
   - **`check_m2.py` 新增断言 11**：全量校验 1,062 只货币基金（2,548,874 行净值），断言 `adj_nav IS NOT NULL OR adj_factor IS NOT NULL` 的行数为 `0` 且行数与 `fund_nav` 1:1 相等，结果：**PASS**。

---

### P6：`dividend_conflict`（421 条 / 162 只基金）分类核查

- **确认 `000655.OF 2018-12-11` 在其中**：已确认（`id=163577`，`div_cash=0.042000`，`delta(accum-unit)=0.021000`，`tol=0.002100`）。
- **判定容差**：定义在 `fund_quant/calc/nav_adj.py` 中：
  $$\text{tol} = \max\big(0.002,\ 5\% \times \text{div\_cash}\big) \quad (\text{DIV\_ACCUM\_ABS\_TOL}=0.002,\ \text{DIV\_ACCUM\_REL\_TOL}=0.05)$$
  当 $|\Delta(\text{accum\_nav} - \text{unit\_nav}) - \text{div\_cash}| > \text{tol}$（且历史有记录拆分时对 `accum_nav / cum_split - unit_nav` 同样超差），或同公告日存在不同金额平局（`tie`）时，写入 `dividend_conflict`。

- **全部 421 条互斥分类统计**（总计 421 条 / 162 只基金；其中 **231 条为真实数据源分红/净值冲突**，**190 条为 `accum_nav` 非 1:1 缩放导致的校验公式干扰**）：

| 类别 | 条数 | 涉及基金 | 性质 |
|---|---:|---:|---|
| 1. 除息生效日与 `accum_nav` 变动差 1 个净值日 | 137 | 66 | 真实源日期错位 |
| 2. 历史拆分/折算导致 `accum_nav` 斜率非 1 干扰 | 96 | 30 | `accum_nav` 缩放口径干扰 |
| 3. 黄金基金 `accum_nav` 基数归一化（斜率 ≈ 0.415） | 94 | 2 | `accum_nav` 缩放口径干扰 |
| 4. `accum_nav` 当日未反映分红（`Δ ≈ 0`：accum 有误或当日未除息） | 72 | 47 | 真实源数据缺陷 |
| 5. 其他金额不一致（节假日延期重复锚定 / 倍差 / 尾差） | 15 | 12 | 真实源数据缺陷 / 尾差 |
| 6. 一笔分红在净值中被拆成相邻两天入账或翻倍冲回 | 4 | 4 | 真实源数据冲突（含 `000655.OF`） |
| 7. 外币份额（USD）净值与人民币分红币种不一致 | 2 | 2 | 真实源币种错配 |
| 8. 同公告日同登记日金额冲突（`tie`） | 1 | 1 | 真实源重复冲突 |
| **合计** | **421** | **162（去重）** | — |

- **每类抽样 3 条（不足 3 条全列）原始记录与 `accum_nav - unit_nav` 变动对照**：

1. **除息生效日与 `accum_nav` 变动差 1 个净值日（137 条）**
   - `004024.OF`（华泰保兴尊诚一年定开债券）`2021-12-10`：原始 `ann=12-07, rec=12-09, ex=12-09, net_ex=12-10, div_cash=0.0421`；`accum-unit`：`12-08→12-09` **+0.0421**（`1.3315-1.0734=0.2581`），`12-09→12-10` **0.0000**（`net_ex_date` 晚 1 天）。
   - `008049.OF`（国联睿享86个月定开债券-C）`2025-03-28`：原始 `ann=03-24, rec=03-24, ex=03-24, net_ex=03-28, div_cash=0.0040`；`accum-unit`：前一净值日 **+0.0040**，`03-26→03-28` **0.0000**。
   - `010485.OF`（中航瑞晨87个月定开债券-A）`2025-03-24`：原始 `ann=03-22, rec=03-24, ex=03-24, net_ex=None, div_cash=0.0100`；`accum-unit`：`03-21→03-24` **0.0000**（`0.1550→0.1550`），`03-24→03-28` **+0.0100**（`0.1550→0.1650`）。

2. **历史拆分/折算导致 `accum_nav` 斜率非 1 干扰（96 条）**
   - `000166.OF`（中海信息产业精选混合-A）`2020-06-23`：原始 `ex=net_ex=06-23, div_cash=0.0580`；`accum-unit`：`06-22` `0.6799`→`06-23` `0.7491`（**+0.0692**），邻日局部斜率 `da/du = 1.3883`（存在未记录/早于净值首日的拆分缩放）。
   - `050008.OF`（博时第三产业成长混合）`2010-01-20`：原始 `ex=net_ex=01-20, div_cash=0.1900`；`accum-unit`：`01-19` `1.561`→`01-20` `1.718`（**+0.1570**），邻日局部斜率 `2.2083`。
   - `159816.SZ`（鹏华中证0-4年期地方政府债ETF）`2020-12-21`：原始 `ex=net_ex=12-21, div_cash=0.0435`；`unit=100.2381→100.2916`, `accum=1.0024→1.0034`（100:1 缩股后 `accum_nav` 按 0.01 倍率计价，当日 `Δ(a-u)=-0.0525`）。

3. **黄金基金 `accum_nav` 基数归一化（94 条）**
   - `000930.OF`（博时黄金-I）`2015-03-30`：原始 `ex=net_ex=03-30, div_cash=0.0002`；`unit=2.4113→2.3933`, `accum=1.0017→0.9943`（`accum/unit≈0.4151`），`Δ(a-u)=+0.0106`（全由金价涨跌 × (0.415-1) 导致）。
   - `000930.OF`（博时黄金-I）`2015-04-01`：原始 `ex=net_ex=04-01, div_cash=0.0002`；`unit=2.3613→2.3726`, `accum=0.9810→0.9858`，`Δ(a-u)=-0.0065`。
   - `000929.OF`（博时黄金-D）`2016-03-01`：原始 `ex=net_ex=03-01, div_cash=0.2000`；`unit=2.7987→2.6234`, `accum=1.1626→1.1728`（`slope=0.4162`），`Δ(a-u)=+0.1855`。

4. **`accum_nav` 当日未反映分红（72 条）**
   - `000765.OF`（上投摩根岁岁盈定开债券-B）`2015-09-11`：原始 `ex=net_ex=09-11, div_cash=0.0680`；`09-10` `unit=1.088, accum=1.088` → `09-11` `unit=1.020, accum=1.020`（`unit` 真实除息 -0.068，但 `accum_nav` 同步跌至 `1.020`，`Δ(a-u)=0.0000`，证明 `accum_nav` 源值本身有误）。
   - `000221.OF`（汇添富年年利定开债券-A）`2025-12-08`：原始 `rec=ex=12-08, net_ex=None, div_cash=0.0180`；`12-05` `unit=1.3396, accum=1.5376` → `12-08` `unit=1.3400, accum=1.5380`（`Δ(a-u)=0.0000`，当日净值未见除息）。
   - `000222.OF`（汇添富年年利定开债券-C）`2025-12-08`：原始 `rec=ex=net_ex=12-08, div_cash=0.0180`；`12-05` `unit=1.2763, accum=1.4663` → `12-08` `unit=1.2766, accum=1.4666`（`Δ(a-u)=0.0000`）。

5. **其他金额不一致（15 条）**
   - `005485.OF`（海富通恒丰定开债券）`2020-02-03`：原始两条：`ann=01-22, rec=ex=01-31, cash=0.0333` 与 `ann=01-31, rec=ex=net_ex=02-03, cash=0.0333`（2020 春节疫情延长休市延期公告，两条不同 `record_date` 均锚定至 `02-03` 叠加为 `0.0666`）；`accum-unit`：`01-23` `0.0508`→`02-03` `0.0841`（**+0.0333**）。
   - `006515.OF`（浙商汇金短债债券-E）`2023-12-15`：原始 `rec=ex=12-15, cash=0.0300`；`accum-unit`：`12-14` `0.1270`→`12-15` `0.1370`（**+0.0100**，源分红金额为实际 3 倍）。
   - `022407.OF`（苏新鑫盛利率债债券）`2025-03-19`：原始 `rec=ex=03-19, cash=0.0300`；`accum-unit` 实际变动 **+0.0030**（源分红金额差 10 倍小数位）。

6. **一笔分红在净值中被拆成相邻两天入账或翻倍冲回（4 条，含 `000655.OF`）**
   - **`000655.OF`（鑫元稳利债券）`2018-12-11`**：原始两条同 `record_date=2018-12-11`（`ann=12-08` `0.021` 与 `ann=12-13` `0.042`），B1 保留更新公告 `0.042`；净值窗口 `12-10` `1.1072 / 1.2572 (a-u=0.1500)` → `12-11` `1.0867 / 1.2577 (a-u=0.1710, Δ=+0.0210)` → `12-12` `1.0658 / 1.2578 (a-u=0.1920, Δ=+0.0210)`，确证净值分两天各扣 `0.021`（合计 `0.042`）。
   - `399011.OF`（中海医疗保健主题股票-A）`2021-12-30`：原始 `ex=net_ex=12-30, cash=0.0900`；`accum-unit`：`12-29` `1.490` → `12-30` `1.670`（**+0.180**）→ `12-31` `1.580`（**-0.090**，次日冲回）。
   - `519321.OF`（浦银安盛幸福聚利定开债券-C）`2019-05-10`：原始 `ex=net_ex=05-10, cash=0.0017`；`accum-unit` `05-10` **+0.0040**、次日 **-0.0020**（合计 `+0.0020`）。

7. **外币份额（USD）净值与人民币分红币种不一致（全列 2 条）**
   - `000180.OF`（广发美国房地产指数(QDII)-A-USD-现汇）`2025-01-13`：原始 `ex=01-13, cash=0.0270`（人民币）；美元净值 `01-10` `0.1664 / 0.2535 (a-u=0.0871)` → `01-13` `0.1643 / 0.2552 (a-u=0.0909)`，**Δ=+0.0038 USD**（`0.027 / 0.0038 ≈ 7.11`）。
   - `016279.OF`（广发美国房地产指数(QDII)-C-USD-现汇）`2025-01-13`：原始 `ex=01-13, cash=0.0240`（人民币）；美元净值 `01-10` `0.1658 / 0.1766 (a-u=0.0108)` → `01-13` `0.1642 / 0.1783 (a-u=0.0141)`，**Δ=+0.0033 USD**（`0.024 / 0.0033 ≈ 7.27`）。

8. **同公告日同登记日金额冲突 `tie`（全列 1 条）**
   - `960011.OF`（中银持续增长混合-H）`2020-04-09`：原始两条同 `ann=2020-04-07, rec=2020-04-09, net_ex=2020-04-09`（`ex=04-09, cash=0.0173` 与 `ex=04-10, cash=0.0154`）；净值 `04-08` `0.4113 / 0.4733 (a-u=0.0620)` → `04-09` `0.3990 / 0.4783 (a-u=0.0793)`，**Δ=+0.0173**。

---

## 3. 本次运行的命令与结果

| 命令 | 结果摘要 |
|---|---|
| 停止后台 `scripts/run_tushare_m3m4_raw.py` | 优雅中止，0 损坏原始文件，各接口 ok/failed 见 P0 表 |
| 无效 token 调 `trade_cal` + 有效 token 调 `yc_cb` 探测 | 获取中转实测报错文本：`token不对，您传过来的是<token>请确认` / `请联系管理员添加此权限` |
| `.\.venv\Scripts\python.exe -X utf8 -m fund_quant.cli funds` | 耗时 `221.1s`，退出码 `0`，场外 `30,544` + 场内 `3,050` = `33,594` 行 upsert 成功 |
| `.\.venv\Scripts\python.exe -X utf8 scripts\run_m2_fix_recalc.py` | 耗时 `3485.3s`（日志 `logs/m2_fix_recalc_20261204.log`），退出码 `0`：定向重算 `fund_nav_adj(v2)` 4,694 只 / 8,340,312 行、重验 4,720 只、刷新全局孤儿/空比例并完成 `VACUUM ANALYZE` |
| 全仓库及日志密钥扫描 | 扫描 `fund_quant/`、`scripts/`、`tests/`、`docs/`、`migrations/`、`logs/`，**0 泄露** |
| `.\.venv\Scripts\pytest.exe -v` | **32 passed in 6.66s**，退出码 `0` |
| `.\.venv\Scripts\python.exe -X utf8 scripts\check_m2.py --calc-version v2 --check-eastmoney` | **11/11 断言全部 PASS**，退出码 `0` |

---

## 4. `pytest` 完整输出

```text
============================= test session starts =============================
platform win32 -- Python 3.11.9, pytest-9.2.0, pluggy-1.7.0 -- E:\Project\fund_quant_analysis\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: E:\Project\fund_quant_analysis
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0
collecting ... collected 32 items

tests/test_checkpoint.py::test_resume_skips_ok_and_retries_failed PASSED [  3%]
tests/test_checkpoint.py::test_retry_failed_only_and_force PASSED        [  6%]
tests/test_checkpoint.py::test_p1_token_expired_circuit_breaker_no_retry_and_resume PASSED [  9%]
tests/test_checkpoint.py::test_p1_permission_error_aborts_multithread_without_calling_remaining_keys PASSED [ 12%]
tests/test_nav_adj.py::test_no_events_identity PASSED                    [ 15%]
tests/test_nav_adj.py::test_dividends_and_splits_hand_calculated PASSED  [ 18%]
tests/test_nav_adj.py::test_event_on_weekend_anchors_to_next_nav_date PASSED [ 21%]
tests/test_nav_adj.py::test_events_before_or_on_first_nav_date_ignored PASSED [ 25%]
tests/test_nav_adj.py::test_net_ex_date_preferred_over_ex_date PASSED    [ 28%]
tests/test_nav_adj.py::test_c3_correction_dividend_same_ex_date_different_amount PASSED [ 31%]
tests/test_nav_adj.py::test_c3_null_net_ex_date_duplicate_different_ex_date PASSED [ 34%]
tests/test_nav_adj.py::test_c3_dividend_conflict_logged_when_accum_diff_mismatch PASSED [ 37%]
tests/test_nav_adj.py::test_c3_split_nav_changes_next_day_shifted PASSED [ 40%]
tests/test_nav_adj.py::test_c3_split_on_first_nav_date_shifted_to_day2 PASSED [ 43%]
tests/test_nav_adj.py::test_c3_split_unmatched_marks_unreliable_and_nulls_adj PASSED [ 46%]
tests/test_nav_adj.py::test_c3_blank_ratio_split_preserved_and_flagged PASSED [ 50%]
tests/test_nav_adj.py::test_structured_subshare_classification PASSED    [ 53%]
tests/test_nav_adj.py::test_p4_small_split_flat_nav_rejected_by_proportional_tolerance PASSED [ 56%]
tests/test_nav_adj.py::test_p4_small_split_corroborated_by_accum_nav_on_volatile_day PASSED [ 59%]
tests/test_nav_adj.py::test_p5_money_fund_marked_na_null_adj PASSED      [ 62%]
tests/test_pagination.py::test_per_api_page_limits_configured PASSED     [ 65%]
tests/test_pagination.py::test_paged_query_fetches_all_pages_for_3000_cap_api PASSED [ 68%]
tests/test_pagination.py::test_non_paged_warns_when_hitting_page_limit PASSED [ 71%]
tests/test_pagination.py::test_paged_warns_when_unconfigured_api_hits_suspicious_round_cap PASSED [ 75%]
tests/test_pagination.py::test_paged_caps_requested_limit_above_server_cap PASSED [ 78%]
tests/test_raw_archive.py::test_p2_tushare_same_day_same_params_does_not_overwrite PASSED [ 81%]
tests/test_raw_archive.py::test_p2_akshare_same_day_same_params_does_not_overwrite PASSED [ 84%]
tests/test_validate_m2.py::test_adj_ret_mismatch_and_jump_and_accum_rules PASSED [ 87%]
tests/test_validate_m2.py::test_jump_suppressed_on_split_date PASSED     [ 90%]
tests/test_validate_m2.py::test_missing_nav_distinguishes_daily_vs_qdii PASSED [ 93%]
tests/test_validate_m2.py::test_c1_live_fund_nav_stale_by_frequency_and_adj_self_jump PASSED [ 96%]
tests/test_validate_m2.py::test_p5_nav_jump_matches_shifted_split_effective_date PASSED [100%]

============================= 32 passed in 6.66s ==============================
```

---

## 5. `check_m2.py` 完整输出

命令：`.\.venv\Scripts\python.exe -X utf8 scripts\check_m2.py --calc-version v2 --check-eastmoney`（退出码 `0`）

```text
=== 1. Table row counts (target calc_version=v2) ===
               tbl     rows
              fund    33594
          fund_nav 38961474
     fund_dividend    71179
        fund_split     4437
data_quality_issue   191285
      collect_task    82449
         fetch_log   116145
  fund_nav_adj(v2) 38961474
 fund_nav_adj(all) 77922864

=== 2. collect_task summary ===
                  task status  key_cnt  total_rows
      fund_div_by_date     ok    10479     71179.0
fund_div_missing_sweep     ok     1469         0.0
      fund_div_pilot50     ok       50       125.0
     fund_nav_backfill     ok    33594  38960918.0
        fund_nav_daily     ok        4     68133.0
  fund_split_em_detail     ok      279       211.0
     fund_split_market     ok        1      4413.0
 raw_m3_fund_portfolio failed       34         NaN
 raw_m3_fund_portfolio     ok       81   1698254.0
     raw_m3_fund_share     ok    30322   1578257.0
       raw_m4_fund_adj     ok     3050   3463526.0
     raw_m4_fund_daily     ok     3050   3295777.0
    raw_m4_index_basic     ok        7     18806.0
    raw_m4_index_daily     ok       18    100253.0
   raw_m4_index_global     ok       10     81020.0
         raw_m4_shibor     ok        1      5012.0

=== 3. NAV coverage by fund status ===
status  total_funds  with_nav  without_nav
     D         5095      5052           43
     L        27801     27783           18
  NULL          698        54          644

=== 4. data_quality_issue summary by rule ===
                         rule  issues  funds  resolved_n
            missing_nav_daily   78718   4588           0
           accum_nav_mismatch   50260    762           0
accum_nav_mismatch_with_split   37858    391           0
       nav_jump_without_event   13340   2658           0
         adj_nav_ret_mismatch    6207   2187           0
          live_fund_nav_stale    1097   1097           0
             missing_nav_qdii     933     30           0
               adj_unreliable     669    669           0
           null_status_no_nav     644    644           0
            dividend_conflict     421    162           0
           nav_jump_after_gap     301    274           0
                adj_self_jump     239    218           0
              split_unmatched     154    112           0
         missing_nav_periodic     151     55           0
           split_date_shifted     151     38           0
         nav_code_not_in_fund      61     61           0
            missing_nav_reits      39     29           0
          split_ratio_missing      24     13           0
             live_fund_no_nav      18     18           0

=== 5. Sample old funds (dividends + splits): self adj_nav vs Tushare vs Eastmoney ===
  ts_code  rows                   span  divs  splits self_cum ts_src_cum pre_260602_self pre_260602_src  days>0.1%                           tiantian_em
110011.OF  4504 2008-06-19..2026-12-01     4       0  460.91%    302.76%         521.58%        519.32%          3 454.67% vs self 454.67% (@2026-11-25)
000001.OF  6064 2001-12-18..2026-12-01    25       0  580.28%    580.28%         716.86%        720.38%          5 514.67% vs self 538.01% (@2026-10-27)
161725.SZ  2809 2015-05-27..2026-12-01     3       9  133.05%    -38.66%         135.80%        135.79%          1 130.83% vs self 130.83% (@2026-11-27)
510300.SH  3548 2012-05-04..2026-12-01    14       1   95.26%     95.26%         128.50%        128.71%          0   88.02% vs self 89.33% (@2026-11-23)
510050.SH  5334 2004-12-30..2026-12-01    19       1  406.04%    406.04%         406.93%        408.57%          2 400.28% vs self 400.28% (@2026-11-04)
040001.OF  6141 2001-09-21..2026-12-01    12       1  607.47%    607.47%         894.82%        893.02%          1 691.51% vs self 690.80% (@2026-10-26)

=== 6. Strict M2 acceptance assertions (C2) ===
  [PASS] 1. fund_nav <-> fund_nav_adj 1:1 match: fund_nav=38961474, fund_nav_adj(v2)=38961474, mismatched_funds=0
  [PASS] 2. All orphan NAV codes registered: registered=61, unregistered=0
  [PASS] 3. Unexplained live_fund_no_nav == 0: unexplained=0
  [PASS] 4. adj_self_jump outside adj_unreliable == 0 & unreliable emits NULL: unmarked_adj_self_jump=0, unreliable_funds=669, unreliable_with_nonnull_adj=0
  [PASS] 5. Duplicate dividend double-counting == 0: multi_row_record_date_groups=80, double_counted=0
  [PASS] 6. collect_task failed count == 0 (M2): m2_failed=0, all_tasks_failed=34
  [PASS] 7. Unique key duplicates == 0: {'div_dups': 0, 'split_dups': 0, 'mgr_dups': 0, 'dq_dups': 0}
  [PASS] 8. Blank-ratio splits preserved & flagged: null_ratio_rows=24, unregistered=0
  [PASS] 9. Sample 6 benchmark funds valid: all 6 sample funds non-null and within tolerance
  [PASS] 10. Unregistered live_fund_nav_stale == 0: ref_date=2026-12-02, registered=1097, unregistered=0, exempt_periodic_reits(<=150td)=23
  [PASS] 11. Money funds marked N/A (NULL adj_nav & adj_factor, 1:1 rows): money_funds=1062, nav_rows=2548874, adj_rows(v2)=2548874, nonnull_adj=0

=== 7. Raw archive verification ===
  raw archive tushare/fund_nav              : 33603 .json.gz file(s)
  raw archive tushare/fund_div              : 11998 .json.gz file(s)
  raw archive akshare/fund_cf_em            : 1 .json.gz file(s)
  raw archive akshare/fund_open_fund_info_em: 263 .json.gz file(s)

M2 CHECK PASSED: ALL ASSERTIONS SUCCEEDED.
```
