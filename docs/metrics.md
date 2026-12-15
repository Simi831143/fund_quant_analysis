# 确定性指标计算口径规范（`calc_version = 'v1'`）

> 本文件与 [HANDOFF.md](file:///e:/Project/fund_quant_analysis/docs/HANDOFF.md) §7 M5 严格一致，是第一阶段所有指标计算的唯一口径说明。所有公式均为确定性数学计算，不包含任何选基、打分、预测或交易逻辑。实现代码位于 [metrics.py](file:///e:/Project/fund_quant_analysis/fund_quant/calc/metrics.py)。

---

## 1. 数据表与版本参数

| 表名 | 主键 | 说明 |
|---|---|---|
| `fund_metrics` | `(ts_code, end_date, "window", calc_version)` | 10 个标准滚动窗口指标 + 同类排名 + PIT 描述类字段 + `calc_params`（JSONB） |
| `fund_yearly_return` | `(ts_code, year, calc_version)` | 每个自然年（1998–2026）的逐年收益、波动率、最大回撤、货基 7 日年化均值及完整自然年同类排名 |

**默认计算参数（`calc_version = 'v1'`，逐行写入 `fund_metrics.calc_params`）：**
```json
{
  "calc_version": "v1",
  "nav_adj_version": "v2",
  "rf_type": "shibor",
  "rf_tenor": "3m",
  "rf_source": "tushare",
  "trading_days_per_year": 252,
  "cal_days_per_year": 365.25,
  "money_days_per_year": 365,
  "max_stale_days": 45,
  "max_start_lag_1w": 14,
  "max_start_lag_1m": 30,
  "min_bmk_obs": 20,
  "min_win_months": 3,
  "money_7d_min_gap_days": 5,
  "money_7d_max_gap_days": 14,
  "money_7d_max_abs_step": 0.05
}
```

### 1.1 数值单位约定
- **比例/收益/波动/回撤/胜率/持仓占比/规模变化**：一律以**小数比值**存储（例如 `0.12340000` 表示 `+12.34%`，`-0.25000000` 表示 `-25.00%`，与 M4 `etf_premium_discount.premium_rate` 保持一致）。
- **费率字段（`mgmt_fee_pct`、`cust_fee_pct`、`sales_fee_pct`、`total_fee_rate_pct`）**：以**年化百分点 `%`** 存储（例如 `1.2000` 表示 `1.20%/年`，与 `fund.m_fee`、`fund.c_fee` 及 `fund_fee_schedule.rate` 保持一致）。
- **基金规模（`latest_net_asset`）**：**元**（全基金合并资产净值）。
- **经理任期（`mgr_tenure_years`）**：**年**（自然日数 ÷ `365.25`）。

---

## 2. 通用口径与样本范围

1. **净值输入**：非货币基金一律使用 `fund_nav_adj` 中 `calc_version = 'v2'` 且 `adj_nav IS NOT NULL` 且 `adj_nav > 0` 的复权净值序列。M2 标记隔离的 `1,063` 只不可靠基金（`adj_unreliable`）在 `v2` 中 `adj_nav = NULL`，**自动排除**，绝不使用损坏曲线。
2. **日收益**：`r_t = adj_t / adj_{t-1} - 1`，**仅在基金自身有净值的相邻日期上计算，不填补缺失日**。
3. **货币类基金识别（`is_money_fund = true`）**：`fund_type IN ('货币型', '短期理财债券型')` 或已知历史误标短期理财债 `ts_code = '001041.OF'`（见 M2/M3 文档）。货币类基金**不算净值类指标**，改为统计 7 日年化收益率的均值与最近值（见 §5）。
4. **幸存者偏差防护（§0.8）**：已清盘基金（`status = 'D'`）全部保留：
   - 在 `fund_yearly_return` 中保留其存续期全部自然年收益（完整自然年参与当年同类排名）；
   - 在 `fund_metrics` 中保留其 `inception` 全生命周期指标（`as_of_nav_date` 为其最后净值日，标记 `is_stale = true`）；若最后净值日早于 `end_date - 45` 天，则 `1w..5y` 滚动窗口记 `is_complete = false`、指标置 `NULL`，**绝不混入当期存续基金的滚动窗口同类排名**。

---

## 3. 窗口定义与完整性判定

10 个标准窗口及目标起点 `target_start(end_date, window)`：

| 窗口 | `target_start` 定义 | 说明 |
|---|---|---|
| `1w` | `end_date - 7 天` | 近 1 周 |
| `1m` | `end_date` 减 1 个自然月（月末自动截断至该月最后一天） | 近 1 月 |
| `3m` | `end_date` 减 3 个自然月 | 近 3 月 |
| `6m` | `end_date` 减 6 个自然月 | 近 6 月 |
| `ytd` | `date(end_date.year - 1, 12, 31)` | 年初至今（以上年末最后净值日为起点） |
| `1y` | `end_date` 减 1 个自然年（`02-29 → 02-28`） | 近 1 年 |
| `2y` | `end_date` 减 2 个自然年 | 近 2 年 |
| `3y` | `end_date` 减 3 个自然年 | 近 3 年 |
| `5y` | `end_date` 减 5 个自然年 | 近 5 年 |
| `inception` | 基金首个非空复权净值日（`<= end_date`） | 成立以来 |

- **终点 `as_of_nav_date`**：不晚于 `end_date` 的最近一个净值日。
- **陈旧标记 `is_stale`**：`(end_date - as_of_nav_date).days > 45`（适用于已清盘基金、半年披露净值的 REITs 或长期停更基金）。
- **起点 `start_date`**：不晚于 `target_start` 的最近一个净值日（货币类为不早于 `target_start` 的首个有效 7 日年化日）。
- **起点断档滞后上限（`max_start_lag_days`）**：防止长期净值断档的定开/停更基金（如 `006083.OF` 2018-12-31 → 2026-11-30 断档 8 年）将跨数年区间误标为短期完整窗口：
  - `1w`：`<= 14` 自然日；
  - `1m`：`<= 30` 自然日；
  - `3m / 6m / ytd / 1y / 2y / 3y / 5y`：`<= max_stale_days`（默认 `45` 自然日）。
- **完整性规则（`is_complete`）**：
  - 对 `1w..5y` 与 `ytd`：必须同时满足 ① `not is_stale`；② 存在 `nav_date <= target_start`；③ 若 `fund.found_date` 非空，则 `found_date <= target_start`；④ `start_date < as_of_nav_date`（`obs_days >= 2`）；⑤ 起点滞后 `(target_start - start_date).days <= max_start_lag_days(window)`（货币类为 `(start_date - target_start).days <= max_start_lag_days(window)`）。**任一不满足则返回 `is_complete = false`，所有收益/风险指标为 `NULL`**。
  - 对 `inception`：满足 `obs_days >= 2` 且 `start_date < as_of_nav_date` 即记 `is_complete = true`（即使已清盘也保留全生命周期指标；但同类排名仅纳入 `not is_stale` 的当期活跃基金）。

---

## 4. 非货币基金指标公式

令窗口内净值序列为 `(d_0, adj_0), (d_1, adj_1), ..., (d_n, adj_n)`（`n >= 1`，`obs_days = n + 1`，`cal_days = (d_n - d_0).days`），相邻日收益为 `r_i = adj_i / adj_{i-1} - 1`（`i = 1..n`）。

### 4.1 无风险利率对齐
- 来源：`risk_free_rate` 中 `rate_type = 'shibor', tenor = '3m', source = 'tushare'`（年化 `%`，起始日 `2006-10-08`，0 缺失上交所交易日）。
- 对每个收益日 `d_i` 取 **不晚于 `d_i` 的最近一条 Shibor 3M**（严格向前填充，**绝不向 2006-10-08 之前回填未来利率**）。
- 日利率：`rf_{d,i} = (rate_i / 100) / 252`；窗口无风险年化均值：`rf_ann_mean = mean(rate_i / 100)`（在有匹配利率的 `d_i` 上计算；若全部 `d_i < 2006-10-08` 则为 `NULL`）。

### 4.2 收益与风险公式
| 指标列 | 公式 | 边界/空值条件 |
|---|---|---|
| `total_return` | `adj_n / adj_0 - 1` | 窗口不完整为 `NULL` |
| `ann_return` | `(1 + total_return)^(365.25 / cal_days) - 1` | 窗口为 `1w/1m/3m/6m` 时恒为 `NULL`；`ytd`/`inception` 当 `cal_days < 365` 时为 `NULL`；`1y/2y/3y/5y` 允许因 T+1 净值/周频披露滞后（`<=45` 天，如 `510300.SH` `364` 天）按实际 `cal_days >= 320` 精确年化；`1 + R <= 0` 时为 `NULL` |
| `volatility` | `std(r, ddof=1) × √252` | `n < 2` 时为 `NULL` |
| `downside_vol` | `√(mean(min(r_i - rf_{d,i}, 0)²)) × √252` | 分母为匹配到的**全部** `N` 期（标准 Sortino 目标下行偏差）；`N < 2` 为 `NULL` |
| `max_drawdown` | `min_i (adj_i / cummax(adj)_i - 1)`（`<= 0`） | 同步记录最早谷底日 `mdd_trough_date`、谷底前最早达到该峰值的 `mdd_peak_date`、谷底后窗口内最早满足 `adj_j >= adj_peak` 的 `mdd_recovery_date`（未修复为 `NULL`；`max_drawdown = 0` 时修复日等于峰值日） |
| `current_drawdown` | `adj_n / max(adj_0..adj_n) - 1`（`<= 0`） | — |
| `sharpe` | `(ann_return - rf_ann_mean) / volatility` | `ann_return` 或 `rf_ann_mean` 为 `NULL` 或 `volatility <= 0` 时为 `NULL` |
| `sortino` | `(ann_return - rf_ann_mean) / downside_vol` | `ann_return` 或 `rf_ann_mean` 为 `NULL` 或 `downside_vol <= 0` 时为 `NULL` |
| `calmar` | `ann_return / |max_drawdown|` | `ann_return` 为 `NULL` 或 `max_drawdown == 0` 时为 `NULL` |

### 4.3 固定参考指数与相对基准指标
**严禁解析 `fund.benchmark` 业绩基准文本**（留待下一阶段）。按 `(fund_type, 法定名称 QDII/市场标签)` 确定性映射：

| 条件 | `benchmark_code` | `benchmark_name` |
|---|---|---|
| 非 QDII `股票型` / `混合型` | `000300.SH` | 沪深300 |
| 非 QDII `债券型`（非货币化） | `CBA00101.CS` | 中债-新综合财富(总值)指数 |
| QDII `股票型` / `混合型`：名称含 `恒生科技` | `HKTECH` | 恒生科技指数 |
| QDII `股票型` / `混合型`：名称含 `恒生` / `港股` / `香港` / `H股` / `中国互联` / `港美` | `HSI` | 恒生指数 |
| QDII `股票型` / `混合型`：名称含 `纳斯达克` / `纳指` | `NDX` | 纳斯达克100指数 |
| 其余 QDII `股票型` / `混合型` | `SPX` | 标普500 |
| QDII `债券型` / `REITs` / `其他`（商品期货等） / 货币类 | `NULL` | `NULL`（无对应固定宽基，不做失真对比） |

> QDII 判定仅看证监会法定基金简称是否包含 `QDII`（不区分大小写）。

**日期对齐**：在 `[start_date, as_of_nav_date]` 内取基金与基准指数 `close > 0` 的**公共日期交集** `t_0 < t_1 < ... < t_m`（天然兼容海外节假日与 `2021-05-11` 上游单日缺口），在相同区间上计算成对收益 `r_{p,k} = adj_{t_k}/adj_{t_{k-1}} - 1` 与 `r_{b,k} = bmk_{t_k}/bmk_{t_{k-1}} - 1`（`k = 1..m`，`bmk_obs_days = m`）。

| 指标列 | 公式 | 边界/空值条件 |
|---|---|---|
| `bmk_return` | `bmk_{t_m} / bmk_{t_0} - 1` | `m < 1` 为 `NULL` |
| `beta` | `cov(r_p, r_b, ddof=1) / var(r_b, ddof=1)` | `m < min_bmk_obs`（默认 `20`）或 `var(r_b) <= 0` 为 `NULL` |
| `alpha` | `ann_p - (rf_ann_mean + beta × (ann_b - rf_ann_mean))` | `ann_p` / `ann_b` 按与 `ann_return` 相同的年化资格判定（`1y/2y/3y/5y` 允许对齐跨度 `>= 320` 天，`ytd/inception` 需 `>= 365` 天，`1w..6m` 恒为 `NULL`）；`beta`/`rf` 空为 `NULL` |
| `tracking_error` | `std(r_p - r_b, ddof=1) × √252` | `m < min_bmk_obs` 为 `NULL` |
| `info_ratio` | `(ann_p - ann_b) / tracking_error` | 不满足年化资格或 `tracking_error <= 0` 为 `NULL` |
| `monthly_win_rate` | `count(R_{p,j} > R_{b,j}) / K` | 在公共日期交集上按自然月 `YYYY-MM` 取月末最后一点，计算连续月收益（`j = 1..K`）；`K < min_win_months`（默认 `3`）为 `NULL` |

---

## 5. 货币类基金 7 日年化收益口径

实证验证（`000198.OF` 2014/2017/2020/2024 四个历史时点与公开数据逐一吻合）：Tushare `fund_nav.adj_nav_src` 对货币基金记录的是**复利累计净值**（摊余成本货基以 `10,000.0` 起算，浮动净值货基以 `1.0` 起算）。

对每个净值日 `t`（`adj_nav_src > 0`），取不晚于 `t - 7 天` 的最近净值日 `s`：
- 若 `5 <= (t - s).days <= 14` 且 `|v_t / v_s - 1| <= 0.05`（过滤个别基金如 `003816.OF` 历史 `1 → 100` 基数切换跳变），则：
  ```
  y7d_t = (v_t / v_s) ^ (365 / (t - s).days) - 1
  ```
- 窗口 `[start_date, as_of_nav_date]` 内：`money_7d_yield_mean = mean(y7d_t)`，`money_7d_yield_latest` 为窗口内最近一日有效 `y7d_t`。
- **官方 7 日年化主表衔接（M7 新增 `fund_money_yield`）**：因 Tushare `fund_nav` 对摊余成本货基于 `2026-06-12` 后停更，M7 独立建表 `fund_money_yield` 存储 AkShare/东财每日官方 `7日年化收益率`（原值 `%`）与 `每万份收益`（原值元/万份，遵循 §0.9 与 `fund_nav` 严格分离）。计算与可视化统一调用 `merge_money_7d_series`：重叠日期优先采用 `fund_money_yield.yield_7d_pct / 100`，历史缺口、已清盘货基及浮动净值货基（如 `511880.SH`）无缝回退至 `fund_nav.adj_nav_src` 复利推导值（抽样核对重叠区间偏差 `0.0 bps`）。存续货基由此实时追平最新交易日（`is_stale = false`），`money_ref_date` 自动同步推进至最新快照日。

---

## 6. 同类排名与逐年收益

- **同类分组 `peer_group`**：`"{COALESCE(fund_type, '未知')}|{COALESCE(invest_type, '未知')}"`。
- **滚动窗口同类排名（`fund_metrics`）**：
  - 非货币基金：同一 `(end_date, "window", calc_version, peer_group)` 内，仅在 **`is_complete = true AND not is_stale AND total_return IS NOT NULL`** 的基金之间按 `total_return DESC` 用竞赛排名 `RANK()` 计算 `peer_rank`（`1` = 最高）。
  - 货币类基金：同组内按 `money_7d_yield_mean DESC` 在 **`is_complete = true AND money_7d_yield_mean IS NOT NULL AND as_of_nav_date >= money_ref_date - 45 天`** 的基金间排名（其中 `money_ref_date` 动态取当期 `status='L'` 存续货基 `as_of_nav_date` 的中位数：历史回测日等于 `end_date`，`2026-12-02` 自动取 `2026-06-12`，从而排除早期已清盘货基，`is_money_fund = true` 仅与同类货基比较）。
  - **百分位 `peer_percentile = peer_rank / peer_count`**（范围 `(0, 1]`，越小越靠前，如 `0.01` 表示**同类前 1%**，符合国内公募行业惯例）。
- **逐年收益（`fund_yearly_return`）**：
  - 非货币基金：对每个自然年 `Y`（`<= end_date.year`），若存在 `<= (Y-1)-12-31` 的净值且距 `(Y-1)-12-31` **`<= 45` 天**（`has_fresh_prev`，防止跨多年断档的基金将陈旧净值当作上年年末锚点），则 `start_date` 取上年最后一个净值日；否则回退至 `Y` 年内首个净值日（若年内不足 2 个净值点则不生成该年行）。`end_date` 取 `Y` 年内 `<= as_of_date` 的最后一个净值日。`is_full_year = has_fresh_prev AND (Y < as_of_date.year) AND (end_date >= date(Y, 12, 15))`。
  - 货币类基金：要求有上年净值、当年首个有效 7 日年化日距 `Y-01-01` `<= 45` 天、`Y < as_of_date.year` 且 `end_date >= date(Y, 12, 15)` 才记 `is_full_year = true`。
  - 仅在 **`is_full_year = true`** 的基金之间计算当年 `(year, peer_group)` 同类排名（含当年存续但后来已清盘的基金，**无幸存者偏差**）。

---

## 7. PIT 描述类字段（均严格满足公告日 `<= end_date`）

| 字段 | 口径说明 |
|---|---|
| `mgmt_fee_pct` / `cust_fee_pct` | 用 `fund_history.valid_from` 或 `fund.fetched_at` 选择截止日可见的最新管理费与托管费。缺失字段回退至截止日已观测的 AkShare 标量费率 |
| `sales_fee_pct` / `sales_fee_known` | 取截止日已观测的 `fund_fee_schedule(source='akshare', fee_type='销售服务费', rate IS NOT NULL)`；无截止日可用的费率时 `sales_fee_pct = NULL`、`sales_fee_known = false` |
| `total_fee_rate_pct` | 当 `mgmt_fee_pct` 与 `cust_fee_pct` 均非空时等于 `mgmt + cust + COALESCE(sales_fee_pct, 0)`（`%`/年） |
| `top10_holding_ratio` / `top10_report_date` | 取 `COALESCE(ann_date, ann_date_est) <= end_date` 中最新 `end_date`（同报告期优先 `tushare` 最新 `ann_date`）。因 M3 实证 Tushare `stk_mkv_ratio` 存在子份额分母失真，统一用 **`sum(top10 mkv × 单位倍率) / merged_net_asset`**（`tushare` 倍率 `1`、`akshare` 倍率 `10,000`，分母采用下述 `resolve_merged_net_asset` 统一后的全基金合并净资产）；若 `akshare` 缺同日 `net_asset` 则回退 `sum(akshare top10 stk_mkv_ratio) / 100`；有效范围严格限定 **`[0, 1.00]`**（超出记 `NULL`）。**ETF 联接基金（名称含 `联接`）**：实证 Tushare 将目标母 ETF 的股票 `mkv` 复制到体量更小的联接基金上（实际联接基金主要持有母 ETF 而非直接持股），故当 `source = 'tushare'` 时将 `top10_holding_ratio` 与 `top10_report_date` 置 `NULL` |
| `mgr_tenure_years` / `mgr_count` / `mgr_has_null_begin` | 筛选在 `end_date` 在任且 `ann_date <= end_date` 的经理（`end_date IS NULL OR end_date >= :as_of` 且 `begin_date IS NULL OR begin_date <= :as_of`）；按 HANDOFF §4 排除 `begin_date IS NULL` 的 `1,732` 行（以 `mgr_has_null_begin` 单独标注），取最早在任 `begin_date` 计算 `(as_of - min_begin) / 365.25`。**已清盘基金 PIT 过滤**：若 `fund.status = 'D'` 且 `min(delist_date, due_date) < end_date`（两日均空时视作已清盘），过滤 Tushare 未闭合的 `end_date IS NULL` 幽灵记录，置 `mgr_count = NULL`、`mgr_tenure_years = NULL`（若历史回测 `end_date <= 清盘日`，则仍保留当时在任任期） |
| `latest_net_asset` / `latest_scale_date` / `scale_change_qoq` / `scale_change_yoy` | **Tushare 多份额口径统一（`resolve_merged_net_asset`）**：实证 Tushare `fund_share_scale.net_asset` 在 `<= 2026-03-31` 对 99.95% 多份额基金存**单份额净资产**，自 `2026-06-30` 起 100.00% 切换为**全基金合并净资产**（2015–2019 年亦有部分基金存合并值）。按 `(COALESCE(main_code, ts_code), end_date)` 聚合全部 PIT 可见（`COALESCE(ann_date, ann_date_est) <=` 指标截止日、报告期不晚于截止日且 `net_asset > 0`）兄弟份额：若 `max(vals) / min(vals) <= 1.0001`（误差 `<= 1 bp`）视为已合并取 `max(vals)`，否则求和 `sum(vals)` 得全基金合并净资产（元；单基金重算时亦加载全部兄弟份额，保证与全市场重算逐位一致；上界 `max_abs = 1e19` 适配 `Numeric(24,4)`，完整保留千亿级基金）。每只份额的截止季末不超过其自身最后规模日（防止已清盘子份额继承存续兄弟份额的后续规模）；`scale_change_qoq` 对比前 1 个季末（间隔 `60..130` 天），`scale_change_yoy` 对比约 1 年前季末（间隔 `330..400` 天），公式 `(na_now / na_prev) - 1` |
