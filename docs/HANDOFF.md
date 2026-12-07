# 交接文档：基金数据底座（第一阶段）

> 写于 2026-12-02 18:15（里程碑 1 已完成）。读者：接手开发的 AI。
> 每完成一个里程碑就停下，按第 9 节交付，由原开发者审核通过后再做下一个。

---

## 0. 硬性约束（先读）

1. **第一阶段的范围**：只做采集、入库、确定性计算和可视化。不做预测、打分、选基算法，也不涉及交易。
2. **字段宁多勿少，原始数据必须留存**：每次接口调用的原始响应都要压缩落盘（`tushare_client.query` 已实现）。以后发现缺字段时重新解析原始文件即可，不再重采。
3. **Tushare 并发上限**：中转服务所有任务合计最多 8 个线程，同一时间只跑一个 Tushare 采集任务。线程数超过 10 时接口会报"请不要超过10个线程"。
4. **长任务的要求**：
   - 后台运行，日志写到 `logs/`。
   - 必须能断点续跑，重跑时跳过已完成的部分。
   - 必须幂等，重跑不产生重复行。
   - 用户要求不要反复轮询进度（成本原因），等任务结束再看结果。
5. **改表结构**：每次都新增 Alembic 迁移。已应用的迁移文件不改，也不手工改库。
6. **密钥**：只放在 `.env`，不能出现在代码、日志、文档或提交记录里。不要使用 `postgres` 超级用户，项目只用 `fund_quant` 用户。
7. **Tushare 的有效期**：当前 token 是 7 天试用，约从 2026-12-02 开始。到期后用户会续期或换新 token，换时只改 `.env`。
   - **不要为了赶在到期前完成而打乱里程碑顺序或跳过审核**（2026-12-03 用户确认）。
   - 任何 Tushare 任务遇到 token 失效，都要立即停下，不要对剩下的 key 逐个重试。日志里写明“Tushare token 失效”，并告知用户续期。续期后断点续跑。
   - 同一个里程碑内，先做 Tushare 部分，再做 AkShare 部分。
8. **数据要能支持回测**：
   - 定期报告类数据必须同时存报告期 `end_date` 和公告日 `ann_date`，回测只能用公告日之后的数据。
   - 已清盘基金必须保留，否则回测有幸存者偏差。
   - 名称、费率、经理等会变化的信息要保留历史版本，不能直接覆盖。
9. **原始值和计算值分开存**：来源表只存来源返回的原值。复权净值、指标等计算结果放进单独的表，并带上 `calc_version`。

## 1. 目标与已定决策

- **目标**：建立中国境内公募基金的全量、高质量、可回测的数据底座，并提供可视化展示。
- **数据库**：PostgreSQL。
- **数据源**：Tushare Pro（第三方中转 `https://t.xiaodefa.top/`）为主，AkShare 补充并做交叉校验。中转不是官方服务，可能停用，返回的数据也要校验。
- **范围**：全部纳入，包括场外基金、场内 ETF/LOF/REITs/封闭式基金、货币基金、已清盘和已转型基金。私募没有公开数据源，不做。
- **部署**：最终跑在 Linux 服务器上，用 Docker Compose 部署。代码不能依赖 Windows 特性，路径用 `pathlib`，配置走环境变量。

## 2. 环境与运行

| 项 | 值 |
|---|---|
| 开发机 | Windows 10，Python 3.11.9，虚拟环境 `.venv` |
| 依赖 | `requirements.txt`。**pandas 是 3.1.2**：默认字符串类型和 copy-on-write 的行为与 2.x 不同 |
| 数据库 | 本机 PostgreSQL 15.14，库和用户都是 `fund_quant`，连接信息在 `.env` |
| 配置模板 | `.env.example` |
| 运行采集 | `.\.venv\Scripts\python.exe -X utf8 -m fund_quant.cli <step>`。Windows 控制台输出中文必须加 `-X utf8` |
| 迁移 | `.\.venv\Scripts\alembic.exe upgrade head` |
| scripts/ 下的脚本 | 需要把 `PYTHONPATH` 设为项目根目录，见 6.3 |

## 3. 代码结构（现状）

| 文件 | 作用 |
|---|---|
| `fund_quant/config.py` | 从 `.env` 读配置（数据库、Tushare token/URL、并发数、原始文件目录） |
| `fund_quant/db.py` | SQLAlchemy engine（psycopg3） |
| `fund_quant/models.py` | ORM 模型：`trade_calendar`、`fund_company`、`fund`、`fund_manager`、`fetch_log` |
| `fund_quant/sources/tushare_client.py` | `query(api, paged=, **params)`：分页、重试（tenacity，5 次指数退避）、原始响应写入 `data/raw/tushare/<api>/<日期>/<参数哈希>.json.gz`、每次调用写一条 `fetch_log` |
| `fund_quant/collect/upsert.py` | DataFrame 批量 upsert（`ON CONFLICT`）；`parse_dates` 把 `YYYYMMDD` 转成 date |
| `fund_quant/collect/master.py` | 里程碑 1 的采集：交易日历、基金公司、基金列表、基金经理 |
| `fund_quant/cli.py` | 命令入口，步骤有 `calendar`、`company`、`funds`、`managers`，`m1` 表示全部 |
| `migrations/` | 已应用 2 个迁移：`fea425c2b511`（初始建表）、`9707c84dcb39`（经理唯一索引改成 NULLS NOT DISTINCT） |
| `scripts/probe_*.py` | 一次性的接口探测脚本，可以移到 `scripts/probes/` |
| `scripts/check_m1.py` | 里程碑 1 的数据核对 |
| `scripts/bootstrap_db.py` | 建库建用户，已执行过，不要再跑 |

## 4. 当前数据状态

| 表 | 行数 | 说明 |
|---|---|---|
| `trade_calendar` | 26858 | 上交所和深交所，1990 年至 2027 年底 |
| `fund_company` | 214 | |
| `fund` | 33594 | 场外 30544、场内 3050；存续 27801、已清盘 5095、状态为空 698 |
| `fund_manager` | 87684 | 2026-12-02 18:09 完成，33594 只全部请求成功，0 失败，耗时 7.3 小时。33533 只基金有经理记录，7218 个不同姓名，42403 行为现任（无 end_date），1732 行无 begin_date，(ts_code, name, begin_date) 无重复 |

**里程碑 1 已全部完成**，现在没有后台 Tushare 任务在跑，可以直接开始 M2。

经理数据的缺口：
- **61 只基金没有经理记录**：场外股票型 31、混合型 20、债券型 8，场内股票型 1，货币型 1。其中已清盘 7 只、存续 48 只、状态为空 6 只。M3 用 AkShare `fund_manager_em` 交叉核对。
- **1732 行无 begin_date**：已靠 NULLS NOT DISTINCT 唯一索引防止重复，计算经理任期时要排除或单独标注。

## 5. 已实测的接口事实（不要重新猜）

### 5.1 Tushare（中转），均已实际调用成功

| 接口 | 返回字段 | 实测结论 |
|---|---|---|
| `trade_cal` | exchange, cal_date, is_open, pretrade_date | |
| `fund_basic` | ts_code, name, management, custodian, fund_type, found_date, due_date, list_date, issue_date, delist_date, issue_amount, m_fee, c_fee, duration_year, p_value, min_amount, exp_return, benchmark, status, invest_type, type, trustee, purc_startdate, redm_startdate, market | **不分页时只返回 15000 行**，需要用 offset/limit=5000 分页。场外 30544 行，场内 3050 行 |
| `fund_company` | name … credit_code，共 17 列 | |
| `fund_manager` | ts_code, ann_date, name, gender, birth_year, edu, nationality, begin_date, end_date, resume | **ts_code、name、ann_date、start/end_date 至少要传一个**。按日期区间可以拉全市场（单页 5000 行）。没有经理 ID |
| `fund_nav` | ts_code, ann_date, nav_date, unit_nav, accum_nav, accum_div, net_asset, adj_nav, update_flag | 按单只基金查返回全部历史（110011.OF 返回 4504 行，2008 年至今）。按 `nav_date` 查返回全市场当天数据，约 26532 行，分页正常 |
| `fund_div` | ts_code, ann_date, imp_anndate, base_date, div_proc, record_date, ex_date, pay_date, earpay_date, net_ex_date, div_cash, base_unit, ear_distr, ear_amount, account_date, base_year | |
| `fund_portfolio` | ts_code, ann_date, end_date, symbol, mkv, amount, stk_mkv_ratio, stk_float_ratio | 110011.OF 返回 567 行 |
| `fund_share` | ts_code, trade_date, fd_share, fund_type, market | 510300.SH 返回**正好 3000 行**，疑似单页上限是 3000，见 6.1 |
| `fund_daily` | ts_code, trade_date, pre_close, open, high, low, close, change, pct_chg, vol, amount | 只测了场内基金 510300.SH |
| `fund_adj` | ts_code, trade_date, adj_factor | 只测了场内基金 |
| `index_daily` | ts_code, trade_date, close, open, high, low, pre_close, change, pct_chg, vol, amount | 只测了 000300.SH |
| `shibor` | date, on, 1w, 2w, 1m, 3m, 6m, 9m, 1y | |

**速度**：8 线程时，每次请求平均 2–5 秒。经理采集实测：33594 次请求用了 26294 秒（7.3 小时），约每分钟 77 只基金。所以**能按日期区间批量拉的接口，优先按日期拉**。

按单只基金拉净值时，单次返回的数据量远大于经理接口，耗时可能更长。正式回补前先用 50 只基金测出实际速度，估算全量所需时间，确认能在 Tushare 有效期内跑完。

**未验证**，使用前先实测：
- `fund_nav` 是否覆盖场内基金和货币基金，货币基金返回什么字段。
- 1998–2002 年成立的老基金，单只历史超过 5000 行时分页是否正常。
- `fund_div`、`fund_portfolio` 能否按日期区间拉全市场。
- `fund_share` 对场外基金是否有数据。
- 中债指数和海外指数（如 `index_global`）。
- 国债收益率曲线（如 `yc_cb`）。

### 5.2 AkShare 1.20.73：只确认了函数存在，一个都没实际调用过

- **存在**：`fund_name_em`、`fund_open_fund_info_em`、`fund_etf_hist_em`、`fund_lof_hist_em`、`fund_fee_em`、`fund_portfolio_hold_em`、`fund_portfolio_bond_hold_em`、`fund_portfolio_industry_allocation_em`、`fund_scale_change_em`、`fund_hold_structure_em`、`fund_individual_detail_hold_xq`、`fund_individual_basic_info_xq`、`fund_purchase_em`、`fund_manager_em`、`fund_etf_spot_em`、`fund_rating_all`。
- **不存在**：`fund_money_fund_info_em`、`fund_open_fund_daily_em`。货币基金的数据源要另找，可以用 `[n for n in dir(ak) if 'money' in n or 'fund' in n]` 搜索。
- AkShare 是爬虫，要限速（建议每秒 1–2 次），也要做原始落盘和 `fetch_log`。需要新写一个与 `tushare_client` 同构的 `akshare_client`，`source='akshare'`。

## 6. 已知问题（开工先处理）

### 6.1 【P0】分页可能静默截断

`tushare_client.query(paged=True)` 用固定的 `limit=5000`，返回行数少于 5000 就认为已经取完。如果某个接口的单页上限小于 5000（比如 `fund_share` 疑似 3000），只会取到第一页，而且不报错。

修复要求：
- 按接口配置页大小。
- 每个要用的接口都实测一次单页上限：传一个大 limit，看返回的是不是 2000、3000 这类整数。
- 采到的行数恰好等于页大小时打警告。

### 6.2 【P0】断点续跑

现有的 `collect_fund_managers` 不能续跑，重跑要重拉 7.3 小时。后面的按基金遍历任务都必须能续跑。

建议新增 `collect_task(task, key, status, rows, error, started_at, finished_at)` 表，唯一键为 `(task, key)`。启动时跳过 `status='ok'` 的 key；`failed` 的 key 可以单独重试。

### 6.3 打包

加 `pyproject.toml`，然后执行 `pip install -e .`，scripts 下的脚本就不用再设 `PYTHONPATH`。

### 6.4 数据缺口

- **状态为空的 698 个代码**：其中 694 个没有成立日。有 2024–2026 年新成立的份额（包括 QDII 美元份额），也有 2016 年前后的老代码，原因不明。
  - 净值采完后统计这些代码有没有净值。有净值的用 AkShare 补成立日和状态；没有净值的标记为疑似无效代码。不要删除。
- **管理费为空的 6476 个代码**：用 AkShare `fund_fee_em` 补，和 Tushare 的值冲突时都保留并记录。
- **经理没有 ID**：同名经理无法区分。可以试 AkShare `fund_manager_em` 有没有经理 ID；没有的话，在表里加一个派生的 `person_key`（姓名 + 首次任职的公司），并标明是推断出来的。

### 6.5 份额类别关联

A/C/E 份额各有独立代码，需要一个派生的 `main_code` 字段把同一只基金的各份额关联起来。

规则必须是确定性的并写进文档。例如：同一管理人、同一成立日，名称去掉末尾的 A/C/E 等后缀后相同。规则判不出来的保持 NULL，不要猜。

## 7. 剩余里程碑（按顺序）

### M2 净值、分红、拆分、复权（Tushare 部分必须在有效期内完成）

**新表**：
- `fund_nav`：主键 `(ts_code, nav_date)`；ann_date, unit_nav, accum_nav, accum_div, net_asset, adj_nav_src（Tushare 原值）, update_flag, source, fetched_at。净值用 NUMERIC(20,6)，净资产用 NUMERIC(24,4)。
- `fund_dividend`：保留 `div_proc` 的所有进度行（预案、实施等）。唯一键 `(ts_code, ann_date, div_proc, ex_date)`，用 NULLS NOT DISTINCT。
- `fund_split`：份额拆分或折算的日期和比例。来源先试 AkShare `fund_open_fund_info_em` 的"拆分详情"。
- `fund_nav_adj`（派生）：`(ts_code, nav_date, calc_version)`；adj_factor, adj_nav。
- `data_quality_issue`：`(id, table_name, ts_code, date, rule, detail, detected_at, resolved)`。

**采集**：
- 全量回补：按基金调 `fund_nav`，注意老基金的分页。
- 每日增量：按 `nav_date` 拉全市场。
- `fund_div`：先测能不能按日期区间拉。

**复权算法**：分红在除息日按当日单位净值再投资；拆分按比例调整。

```
adj_nav_t = unit_nav_t × Π_{ex_date_i ≤ t} (1 + div_cash_i / unit_nav(ex_date_i)) × Π(拆分因子)
```

**校验**（结果写入 `data_quality_issue`）：
- 自算 `adj_nav` 的日收益与 Tushare `adj_nav` 的日收益逐日比对，相对偏差超过 0.1% 记一条。
- 单日涨跌超过阈值（权益类 15%，债券类 3%），而且当天没有分红或拆分，记一条。
- 对照交易日历检查净值缺失的日期（暂停申赎、QDII 节假日不同，规则要区分）。
- `accum_nav` 与 `unit_nav + 累计每份分红` 是否一致。

**验收**：
- 每只存续基金都有净值，或者被明确标记为无数据并说明原因。
- 抽 5 只有分红和拆分的老基金（如 110011.OF、000001.OF、161725.OF），自算复权净值与 Tushare 一致，并人工对照天天基金网页的累计收益。
- 有 pytest：用人工构造的小序列（含分红和拆分）验证复权计算。

### M3 定期报告类数据（每张表都要有 end_date 和 ann_date）

- `fund_share_scale`：份额来自 Tushare `fund_share`，净资产来自 `fund_nav.net_asset`，申购赎回份额来自 AkShare `fund_scale_change_em`。
- `fund_stock_holding`：来源 Tushare `fund_portfolio`。主键含 `ann_date`，因为同一报告期可能先后出现在季报和半年报里，两者都要保留。派生 `rank` 和 `is_top10`。
- `fund_bond_holding`、`fund_industry_allocation`、`fund_asset_allocation`、`fund_holder_structure`：来源 AkShare。如果来源没给公告日：
  - `ann_date` 存 NULL；
  - 另存 `ann_date_est`，按法定最晚披露日估算（季报为季末后 15 个工作日，半年报为 2 个月，年报为 3 个月），并标记为估算值。
- `fund_fee_schedule`：ts_code, fee_type（申购/赎回/管理/托管/销售服务）, cond_min, cond_max, cond_unit（金额/持有天数）, rate, fixed_fee, source, fetched_at。
- `fund_history`（缓慢变化维，SCD2）：每次采基金列表时，跟踪字段（名称、类型、费率、基准、状态等）有变化，就把旧版本写入，带 valid_from 和 valid_to。
- 第 6.5 节的 `main_code`。

### M4 参考数据和场内行情

- `index_daily`：至少包括沪深300、中证500、中证1000、中证800、上证指数、深证成指、创业板指、上证50；一只债券指数（中债综合或替代）；恒生指数、标普500、纳斯达克100（先验证是否可得）。再加一张 `index_basic`。
- `risk_free_rate`：Shibor 全历史，国债收益率能拿到的话也加上。
- `etf_daily`：`fund_daily` 和 `fund_adj` 覆盖全部场内基金（ETF/LOF/封闭/REITs）。
- 折溢价率（派生）= 收盘价 / 同日单位净值 − 1。

### M5 确定性指标（口径固定，写进 `docs/metrics.md`）

表 `fund_metrics`：主键 `(ts_code, end_date, window, calc_version)`，计算参数也记录在表里。

**通用口径**：
- **净值**：一律用复权净值 `fund_nav_adj`。
- **日收益**：`r_t = adj_t / adj_{t-1} − 1`，只在基金自己有净值的日期上计算，不填补缺失日。
- **窗口**：1w、1m、3m、6m、ytd、1y、2y、3y、5y、inception。
  - 起点 = 不晚于"截止日减窗口长度"的最近一个净值日。
  - 成立时间不满窗口长度的，返回 NULL，不算不完整窗口。

**指标公式**：

| 指标 | 公式 |
|---|---|
| 区间收益 | `adj_end / adj_start − 1` |
| 年化收益 | `(1+R)^(365.25/自然日数) − 1`，窗口不足 1 年时不年化 |
| 年化波动率 | `std(r, ddof=1) × √252` |
| 下行波动率 | `√(mean(min(r − rf_d, 0)²)) × √252` |
| 最大回撤 | 窗口内 `min(adj / cummax(adj) − 1)`，同时记录峰值日、谷底日、修复日 |
| 当前回撤 | 最新净值相对窗口内最高点的回撤 |
| 夏普 | `(年化收益 − rf 年化均值) / 年化波动率` |
| 索提诺 | `(年化收益 − rf 年化均值) / 下行波动率` |
| 卡玛 | `年化收益 / |最大回撤|` |
| Beta、Alpha、跟踪误差、信息比率、月度胜率 | 对照固定的参考指数：权益类和混合类用沪深300，债券类用 M4 选定的债券指数，QDII 用 M4 选定的对应海外指数。基准名称写入结果。**不要解析业绩基准文本来自动匹配基准**，那是启发式规则，留到下一阶段 |
| 逐年收益 | 每个自然年的区间收益 |
| 同类排名百分位 | 同一 `fund_type + invest_type`、同一截止日、同一窗口，只在窗口完整的基金之间排名 |
| 其他描述类 | 综合年费率（管理费 + 托管费 + 销售服务费）、前十大持仓占比、经理当前任期、规模变化 |

**其他规则**：
- 无风险利率：Shibor 3M 按日对齐（向前填充），日利率 `rf_d = rate / 100 / 252`。这些参数写进 `calc_version`。
- 货币基金不算净值类指标，改为统计 7 日年化收益的均值和最近值。

**验收**：每个公式都有 pytest，用人工可算的小序列验证；另外抽 3 只基金，与天天基金或 Wind 公开的区间收益和最大回撤对照，偏差要能解释。

### M6 可视化（Streamlit + Plotly）

- **筛选页**：按类型、状态、规模、成立年限和各项指标筛选、排序。默认不显示已清盘基金，可勾选显示。
- **详情页**：
  - 净值曲线：单位、累计、复权三种可切换；可叠加参考指数；支持对数坐标。
  - 回撤曲线、滚动 1 年收益、逐年收益柱状图。
  - 资产配置和行业配置随时间的变化、最新前十大持仓。
  - 规模和份额走势、经理任职时间线、费率表、数据质量问题列表。
- **对比页**：最多 5 只基金，净值归一化后叠加显示，配指标对照表。
- **数据状态页**：各表行数、最近更新时间、覆盖率、`collect_task` 失败数、`data_quality_issue` 汇总。
- 页面只读数据库，不调用任何采集接口。查询要加缓存（`st.cache_data`）。

### M7 调度和部署

- **调度**：用 APScheduler 跑以下任务，每个任务都写 `collect_task` 和日志：
  - 每日 22:00 增量更新净值和场内行情；
  - 每周更新分红、经理、基金列表（含 SCD2 历史）；
  - 季报披露期每周更新持仓、规模、配置。
- **Tushare 不可用时的降级**：token 过期或中转失效时，净值增量自动改用 AkShare。不能静默失败，要在数据状态页显示出来。
- **部署文件**：`Dockerfile`、`docker-compose.yml`（postgres、collector、dashboard 三个服务；数据卷挂载 `data/raw` 和数据库）。
- **README**：说明部署步骤、如何更换 token、如何从本机迁移数据（`pg_dump` 加原始文件目录）。

## 8. 编码约定

- 每张来源表都带 `source` 和 `fetched_at`。日期存 DATE，金额和净值用 NUMERIC，不用 float。
- 所有写库都走 `upsert`。可空的唯一键列要用 `postgresql_nulls_not_distinct=True`，否则重跑会出现重复行。
- 所有接口调用都经过 client 封装，自动完成重试、原始落盘和 `fetch_log`，不要直接调用 `pro.query` 或 `ak.xxx`。
- 日志用 `logging`，每 500 条打印一次进度。失败的 key 记下来，不能吞掉。
- 不留死代码。探测脚本放在 `scripts/probes/`，不要混进主包。

## 9. 交付与审核

每完成一个里程碑：

1. 写 `docs/changes/M<x>.md`，内容包括：
   - 改了哪些文件；
   - 新增的迁移；
   - 运行过的命令和结果（行数、耗时、失败数）；
   - 新发现的接口事实；
   - 没做完的部分和原因。
2. 写 `scripts/check_m<x>.py`，可以重复运行，输出验收项的核对结果。
3. 执行 `pytest` 并贴出结果。
4. 停下，等审核。

**审核时会检查**：
- 是否满足第 0 节的约束，尤其是 PIT 字段、已清盘基金、原始落盘、幂等和断点续跑。
- 迁移能否在空库上从头执行到最新版本。
- 抽样数据与网页公开数据是否一致。
- 指标公式与 `docs/metrics.md` 是否一致。
- 密钥有没有泄露。
- 有没有混入第一阶段不该做的算法。
