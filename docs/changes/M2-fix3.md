# 里程碑 M2 第三轮复核补丁交付说明（M2-fix3）

- **交付时间**：2026-12-04 | **不变量**：`fund_nav` 原始表（`38,961,474` 行、`sum(unit_nav)=54895406.961828`、`sum(accum_nav)=49710064.696508`、`max(fetched_at)=2026-12-03 11:27:05.668844+08`）与 `v1`（`38,961,390` 行、`sum(adj_nav)=55488655.778477`）重算前后 **6 项完全一致**；未调用外部采集、未启动 M3/M4、未建 `fund_code_lineage`；密钥扫描 0 泄露。
- **变更文件**：[nav_adj.py](file:///e:/Project/fund_quant_analysis/fund_quant/calc/nav_adj.py)、[validate_m2.py](file:///e:/Project/fund_quant_analysis/fund_quant/calc/validate_m2.py)、[check_m2.py](file:///e:/Project/fund_quant_analysis/scripts/check_m2.py)、[run_m2_fix3_recalc.py](file:///e:/Project/fund_quant_analysis/scripts/run_m2_fix3_recalc.py)（新增，未改 fix2 脚本）、[test_nav_adj.py](file:///e:/Project/fund_quant_analysis/tests/test_nav_adj.py)、[test_validate_m2.py](file:///e:/Project/fund_quant_analysis/tests/test_validate_m2.py)。
- **长清单文件**：总差异 JSON [m2_fix3_diff_20261204.json](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_diff_20261204.json)｜共振豁免 985 条 [m2_fix3_market_move_exempt_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_market_move_exempt_20261204.csv)｜名单核对 [m2_fix3_benchmark_lists_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_benchmark_lists_20261204.csv)｜`v2-v1` 84 行 [m2_fix3_v2_minus_v1_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_v2_minus_v1_20261204.csv)｜§4.1 恒 1.0 [m2_fix3_const1_non_money_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_const1_non_money_20261204.csv)｜§4.2 全部 78 条（含前 50） [m2_fix3_equity_15to25_crowd_lt30_gap_le10_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_equity_15to25_crowd_lt30_gap_le10_20261204.csv)。

## 1. 市场共振豁免（§1）与按类型隔离/恢复对比

- **方法**：一次性扫描全市场非`{货币型, 短期理财债券型}`（含 `NULL`/孤儿代码）构建 `MarketCrowdIndex` 并共享给 `nav_adj.py` 与 `validate_m2.py`；设 `MARKET_CROWD_MIN = 30`。`nav_spike` 满足 `min(crowd(d_i, r1), crowd(d_{i+1}, r2)) >= 30`、`nav_level_shift` 满足 `crowd(d, r_calc) >= 30` 时改登记 `market_move_exempt`（共 **985 处 / 403 只**）。按审核确认增加未记录拆分拦截（`accum_nav` 与 `unit_nav` 偏离 > 10% 且扣除累加/累乘口径仍 > 10% 时禁止豁免），防止 `2100071.OF`（`2015-07-08` 30 只分级 B 暴跌致 `crowd=33`）被误豁免。`adj_unreliable.detail` 已取消 10 条截断（最长 93 条完整保留）。
- **保守误伤（§1.4）**：`150xxx.SZ` 分级子份额全部隔离 **331 只**（本身已由 B4 隔离），其中伴随未豁免 `nav_spike/nav_level_shift`（`crowd < 30`）的共 **76 只**。

| 基金类型 | fix2 隔离 | fix3 隔离 | 恢复可靠合计 | 其中共振豁免恢复 | 其中首行占位/Q4截断恢复 | 新隔离 |
|---|---:|---:|---:|---:|---:|---:|
| 股票型 | 488 | 362 | 126 | 124 | 2 (`002872`, `161022`) | 0 |
| 混合型 | 209 | 138 | 71 | 66 | 5 (`004049/007350/007501/011148/028789`) | 0 |
| 债券型 | 624 | 546 | 78 | 75 | 3 (`003570/005214/012618`) | 0 |
| REITs | 10 | 7 | 3 | 2 | 1 (`508012.SH`) | 0 |
| 其他 / 孤儿 | 10 | 10 | 0 | 0 | 0 | 0 |
| **合计** | **1,341** | **1,063** | **278** | **267**（基准 ~261，差 +2.3%） | **11**（占位 6 + Q4 截断 5） | **0** |

> 注：`003570.OF` 首行 `2016-12-07(1.0)` 占位被置空后，原 `2021-05-27` 成为有效首行（首日分红忽略），故 `dividend_conflict` 基金数由 162 变为 161。

### §1.4 两份名单逐只核对状态（51/51 全部吻合，完整明细见 CSV）
- **必须恢复可靠（6/6 全部 RELIABLE，均为 `market_move_exempt`）**：`000003.OF`、`000004.OF`、`001956.OF`、`002256.OF`、`003147.OF`、`003382.OF`。
- **fix2 §4.2 中按首行占位/Q4 截断恢复（5/5 全部 RELIABLE）**：`007350.OF`、`007501.OF`、`011148.OF`（`first_row_placeholder`）；`508012.SH`（Q4 `pre_found_1to7d`）；`161022.OF`（Q4 `code_reuse_or_reset` 截断前 1,794 行后后段 687 行干净，经确认并入除外恢复名单）。
- **必须保持隔离—显式 12 只（12/12 全部 ISOLATED）**：`002141.OF`、`002522.OF`、`012061.OF`、`027951.OF`（已记 `first_row_placeholder`，因 `07-24` 尖刺保持隔离）、`519051.OF`、`018826.OF`、`003244.OF`、`003245.OF`、`506009.OF`、`506009.SH`、`860018.OF`、`960033.OF`。
- **必须保持隔离—fix2 §4.2 其余 29 只（29/29 全部 ISOLATED）**：`001493.OF`、`002059.OF`、`002475.OF`、`003497.OF`、`003621.OF`、`005715.OF`、`005716.OF`、`006050.OF`、`006362.OF`、`006815.OF`、`007399.OF`、`007400.OF`、`007899.OF`、`007900.OF`、`012061.OF`（与上重）、`013835.OF`、`018521.OF`、`018968.OF`、`018969.OF`、`121008.OF`、`165807.SZ`、`166802.SZ`、`168601.SZ`、`2100071.OF`（未记录拆分拦截生效）、`519019.OF`、`519615.OF`、`519621.OF`、`5197141.OF`、`960031.OF`。

## 2. 首行 1.0 占位（§2）与 Q4 成立日前复权处置（§3）

- **首行占位（§2）**：在 Q4 截断后执行；条件 (a) 使用事件调整后涨跌，避免误伤 `511520.SH` 等次日正常 100:1 缩股的债券 ETF。全库共登记 `first_row_placeholder` **76 只**（72 只可靠、4 只因其他原因仍隔离：`003449`、`003810`、`027951`、`150357`）；`007350/007501/011148/004049/005214` 均经首行占位恢复，`002872/508012` 在前置 Q4 步骤已截断恢复，`018968/018969/500017/960031` 未触发。
- **Q4 复权口径重分类（§3.1）**：复用 v2 因子计算 `adj_jump`（置空前计算），原错分的 10 只全部改归 `transformation_date`：`share_conversion_at_found` 8 只（`001984/002337/004189/165310/850005/870005/870017/880007`）、`dividend_at_found` 2 只（`519662/519663`）。
- **Q4 各类别截断前后规模（§3.4，可靠基金成立日前非空复权行由 `686,302` / `1,600` 只变化如下）**：

| Q4 类别 | 基金总数 | 成立前总行数 | fix2 可靠非空（只/行） | fix3 可靠非空（只/行） | 处置 |
|---|---:|---:|---:|---:|---|
| `transformation_date` | 807（原 797+10） | 747,106 | 738 / 668,955 | 755 / 687,290 | 全历史连续不截断（含重分类 10 只及共振恢复） |
| `pre_found_1to7d` | 919 | 924 | 842 / 847 | **0 / 0** | 成立日前全置 `NULL`，成立后首行 `factor=1` |
| `code_reuse_or_reset` | 11（原 26-10-5） | 4,101 | 20 / 16,500（旧口径） | **0 / 0** | 成立日前全置 `NULL`，成立后首行 `factor=1` |
| `pre_only_no_post_nav` | 5 | 2,039 | （计入上行） | 2 / 2,035 | `003443/003451/005394`（4 行）置 `NULL`；`001041/001428`（2,035 行）不变 |
| **合计** | **1,742** | **754,170** | **1,600 / 686,302** | **757 / 689,325** | 截断 933 只成立日前复权行；`pre_found_1to7d` 与 `code_reuse_or_reset` 非空 = 0 |

- **`code_reuse_or_reset` 11 只明细（§3.2，全部成立日前置 NULL、成立后首行 `factor=1`、现均可靠）**：

| ts_code | 基金简称 | 成立前行数 | 断档天数 | adj_jump | 名称/代码变化 | 处置结论 |
|---|---|---:|---:|---:|---|---|
| `161022.OF` | 富国创业板ETF联接-A | 1,794 | 1,113 | 55.26% | 是（原 `161022.SZ` 指数分级/LOF 转联接） | 截断前 1,794 行，`2024-01-31` 起算 |
| `169107.OF` | 东方红恒阳五年持有期混合 | 25 | 2,146 | 20.84% | 是（原 `169107.SZ` 定开转持有期） | 截断前 25 行，`2026-06-02` 起算 |
| `217026.OF` | 招商理财7天债券-B | 1,969 | 443 | 1.27% | 否（短期理财整改净值化重启） | 截断前 1,969 行，`2020-12-31` 起算 |
| `003879.OF` | 嘉实6个月理财债券-A | 151 | 1,094 | 6.00% | 否（短期理财整改净值化重启） | 截断前 151 行，`2020-12-16` 起算 |
| `004356.OF` | 嘉实6个月理财债券-E | 151 | 1,100 | 0.00% | 否（短期理财整改净值化重启） | 截断前 151 行，`2020-12-22` 起算 |
| `002390.OF` | 招商安德灵活配置混合-C | 1 | 1,215 | 6.04% | 否（早年 1.0 占位后隔 3 年激活） | 截断前 1 行，`2019-06-17` 起算 |
| `002872.OF` | 华夏智胜价值成长股票-C | 1 | 869 | 26.78% | 否（早年 1.0 占位后隔 2 年激活） | 截断前 1 行，`2018-12-26` 起算 |
| `007609.OF` | 汇安嘉诚债券-A | 1 | 366 | 0.00% | 否（提前 1 年 1.0 占位行） | 截断前 1 行，`2019-08-09` 起算 |
| `007610.OF` | 汇安嘉诚债券-C | 1 | 366 | 0.00% | 否（提前 1 年 1.0 占位行） | 截断前 1 行，`2019-08-09` 起算 |
| `012618.OF` | 长安泓沣中短债债券-E | 4 | 25 | 23.66% | 否（成立前 1.0 占位后接入主份额） | 截断前 4 行，`2021-12-17` 起算 |
| `028789.OF` | 银华瑞泰灵活配置混合-C | 3 | 8 | 25.55% | 否（成立前 3 行旧值与成立日不衔接） | 截断前 3 行，`2026-08-21` 起算 |

- **`pre_only_no_post_nav` 5 只说明（§3.3）**：`003443.OF`（1 行）、`003451.OF`（1 行）、`005394.OF`（2 行）仅含 1.0 占位，v2 复权已全置 `NULL`；`001428.OF`（331 行，`2015-06-04..2016-10-13`，主表 `found_date=2018-02-09` 晚于退市前真实净值）与 `001041.OF`（1,704 行，原短期理财债恒 1.0，见 §4.1）保持不变。

## 3. 只报告不处理（§4）与 `v2 - v1` 84 行说明（§5.5）

### 3.1 非货币类型但 `unit_nav` 恒为 1.0 的 16 只基金（§4.1，债券 11 / 混合 4 / 股票 1）

| ts_code | 基金简称 | 类型/状态 | 行数 | 日期区间 | 同基金其他份额正常净值 | 可能原因 |
|---|---|---|---:|---|---|---|
| `003184.OF` | 财通中证财通中国可持续发展100(ECPI ESG)指数增强-C | 股票型/L | 2353 | 2017-04-14..2026-12-01 | 是 (`000042.OF`(0.861..2.2678)) | 零份额/未激活子份额恒挂1.0 |
| `022562.OF` | 万家启源稳健三个月持有期混合(FOF)-E | 混合型/L | 369 | 2025-03-18..2026-11-30 | 是 (`022560.OF`(0.9963..1.0777), `022561.OF`(0.9895..1.0722)) | 零份额/未激活子份额恒挂1.0 |
| `025052.OF` | 万家启泰稳健三个月持有期混合(FOF)-E | 混合型/L | 173 | 2026-01-07..2026-11-30 | 是 (`025025.OF`(0.9864..1.0199), `025026.OF`(0.9838..1.0188)) | 零份额/未激活子份额恒挂1.0 |
| `026451.OF` | 天弘稳益优选混合-C | 混合型/L | 113 | 2026-05-20..2026-12-02 | 是 (`026450.OF`(0.9758..1.0298)) | 零份额/未激活子份额恒挂1.0 |
| `027693.OF` | 华夏诚安混合-C | 混合型/L | 97 | 2026-06-16..2026-12-02 | 是 (`027692.OF`(0.9866..1.0108)) | 零份额/未激活子份额恒挂1.0 |
| `001041.OF` | 南方理财60天债券-E | 债券型/D | 1704 | 2015-03-10..2020-12-10 | 是（同系 `202306.OF` 转型后 1.0..1.0249；`2023051.OF` 亦恒 1.0） | 原短期理财债误标债券型 |
| `004256.OF` | 民生加银汇鑫一年定开债券-D | 债券型/D | 55 | 2017-04-25..2017-08-25 | 是 (`004254.OF`(1.0..1.2202), `004255.OF`(1.0..1.2396)) | 零份额/未激活子份额恒挂1.0 |
| `004912.OF` | 中加纯债定开债券-C | 债券型/L | 685 | 2017-07-20..2026-11-27 | 是 (`004911.OF`(1.0..1.0854)) | 零份额/未激活子份额恒挂1.0 |
| `005337.OF` | 中加颐慧三个月定开债券-C | 债券型/L | 574 | 2017-11-17..2026-11-27 | 是 (`005336.OF`(1.0..1.1665)) | 零份额/未激活子份额恒挂1.0 |
| `005673.OF` | 新华惠鑫债券(LOF)-A | 债券型/D | 219 | 2018-02-14..2019-01-08 | 是 (`164302.SZ`(0.9243..1.767)) | 零份额/未激活子份额恒挂1.0 |
| `005973.OF` | 交银裕如纯债债券-C | 债券型/L | 2063 | 2018-05-25..2026-12-01 | 是 (`005972.OF`(1.0..1.0998), `019289.OF`(1.0371..1.1446)) | 零份额/未激活子份额恒挂1.0 |
| `006694.OF` | 新华恒稳添利债券-A | 债券型/D | 125 | 2018-11-23..2019-07-05 | 是 (`002867.OF`(1.0..1.108), `006940.OF`(1.0..1.064)) | 零份额/未激活子份额恒挂1.0 |
| `006964.OF` | 中加颐瑾六个月定开债券-C | 债券型/L | 1700 | 2019-07-12..2026-12-01 | 是 (`006963.OF`(1.0..1.0611)) | 零份额/未激活子份额恒挂1.0 |
| `015023.OF` | 万家安恒纯债3个月持有期债券-C | 债券型/L | 1127 | 2022-02-16..2026-12-01 | 是 (`015022.OF`(0.9945..1.0725)) | 零份额/未激活子份额恒挂1.0 |
| `027017.OF` | 中航祥瑞债券-C | 债券型/L | 139 | 2026-04-21..2026-12-01 | 是 (`027016.OF`(0.965..1.0)) | 零份额/未激活子份额恒挂1.0 |
| `970014.OF` | 平安证券安赢添利半年滚动持有债券-D | 债券型/D | 731 | 2021-05-13..2024-05-12 | 是 (`970011.OF`(1.0001..1.0541), `970012.OF`(0.9983..1.0492)) | 零份额/未激活子份额恒挂1.0 |

> **处理建议**：① `001041.OF` 属历史摊余成本短期理财债误标 `债券型`，建议 M3 元数据清洗后归入不适用（`NULL`）；② 其余 15 只同基金 A/B/C 份额净值完全正常，属长期零份额/未激活子份额恒挂 `1.0000`，建议后续新增观察规则 `flat_unit_nav_suspected_empty_share`，在 M5 指标计算时自动剔除零波动空壳份额。

### 3.2 权益类 15%–25% 单日波动统计（§4.2，共 1,758 行 / 1,161 只可靠基金）
- **分组统计**：`crowd>=30 & gap<=10d`：**1,655 行**（non-QDII daily 1,463、QDII daily 155、non-QDII periodic 37）；`crowd>=30 & gap>10d`：**1 行**（non-QDII periodic）；`crowd<30 & gap>10d`：**24 行**（non-QDII daily 12、non-QDII periodic 11、QDII daily 1）；**`crowd<30 & gap<=10d`：78 行**（non-QDII daily 50、QDII daily 21、non-QDII periodic 7）。
- **`crowd<30 & gap<=10d` 前 50 条完整明细**见 [m2_fix3_equity_15to25_crowd_lt30_gap_le10_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_equity_15to25_crowd_lt30_gap_le10_20261204.csv) 与总差异 JSON（`sec4_2_equity_15to25.crowd_lt30_gap_le10_top50`），下表抽样展示绝对涨跌前 10 条：

| ts_code | 基金简称 | 区间(间隔) | ret | crowd | QDII/周期 |
|---|---|---|---:|---:|---|
| `002538.OF` | 招商丰嘉灵活配置混合-A | 2018-02-28→2018-03-01(1d) | +24.72% | 1 | N/D |
| `513360.SH` | 博时中证全球中国教育主题ETF(QDII) | 2021-07-22→2021-07-23(1d) | -24.59% | 0 | Y/D |
| `002596.OF` | 华商回报1号混合 | 2020-04-08→2020-04-09(1d) | -23.97% | 1 | N/D |
| `184696.SZ` | 博时裕华封闭 | 2000-06-09→2000-06-16(7d) | -23.79% | 0 | N/P |
| `002028.OF` | 九泰天宝灵活配置混合-C | 2017-04-10→2017-04-11(1d) | +23.78% | 2 | N/D |
| `003835.OF` | 鹏华沪深港新兴成长灵活配置混合-A | 2018-12-21→2018-12-31(10d) | +23.67% | 0 | N/D |
| `002671.OF` | 万家沪深300指数增强-C | 2017-08-14→2017-08-15(1d) | +23.42% | 0 | N/D |
| `519618.OF` | 银河君信灵活配置混合-I | 2025-09-19→2025-09-22(3d) | -23.33% | 0 | N/D |
| `160627.OF` | 鹏华策略优选灵活配置混合 | 2014-06-30→2014-07-03(3d) | +23.15% | 0 | N/D |
| `001481.OF` | 华宝标普石油天然气上游股票指数(QDII-LOF)-A-USD | 2015-09-30→2015-10-08(8d) | +22.89% | 26 | Y/D |

### 3.3 `v2` 比 `v1` 多出的 84 行说明（§5.5，完整清单见 CSV）
- 全部 **84 行**涉及 **42 个孤儿代码**（均不在 `fund` 表，如 `000104!1.OF`、`006050.OF`、`161730.OF` 等；**更正注**：此表述已于 [M2-fix3.1.md](file:///e:/Project/fund_quant_analysis/docs/changes/M2-fix3.1.md#L62) 修正，实际为 **41 个孤儿代码（83 行）+ `017558.OF`（1 行，在 `fund` 表中，`status='D'`，唯一净值 `2024-09-11`）**），精确分布在 **3 个日期**：`2021-09-06`（35 行）、`2021-12-27`（34 行）、`2024-09-11`（15 行）。
- **来源**：第一轮审核后执行 A1 按日补拉（`20210906/20211227/20240911`）时由 Tushare `fund_nav(nav_date=...)` 新增入库，而 `v1` 在 A1 前已冻结不再重算，`v2` 按 `SELECT DISTINCT ts_code FROM fund_nav` 覆盖全表故多出这 84 行。完整 84 行 `(ts_code, nav_date)` 见 [m2_fix3_v2_minus_v1_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_v2_minus_v1_20261204.csv)。

## 4. 验收输出（`pytest` 44/44 & `check_m2.py` 17/17，总耗时 `2724.8s`）

### 4.1 `pytest -v` 完整输出
```text
============================= test session starts =============================
platform win32 -- Python 3.11.9, pytest-9.2.0, pluggy-1.7.0 -- E:\Project\fund_quant_analysis\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: E:\Project\fund_quant_analysis
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0
collecting ... collected 44 items

tests/test_checkpoint.py::test_resume_skips_ok_and_retries_failed PASSED [  2%]
tests/test_checkpoint.py::test_retry_failed_only_and_force PASSED        [  4%]
tests/test_checkpoint.py::test_p1_token_expired_circuit_breaker_no_retry_and_resume PASSED [  6%]
tests/test_checkpoint.py::test_p1_permission_error_aborts_multithread_without_calling_remaining_keys PASSED [  9%]
tests/test_nav_adj.py::test_no_events_identity PASSED                    [ 11%]
tests/test_nav_adj.py::test_dividends_and_splits_hand_calculated PASSED  [ 13%]
tests/test_nav_adj.py::test_event_on_weekend_anchors_to_next_nav_date PASSED [ 15%]
tests/test_nav_adj.py::test_events_before_or_on_first_nav_date_ignored PASSED [ 18%]
tests/test_nav_adj.py::test_net_ex_date_preferred_over_ex_date PASSED    [ 20%]
tests/test_nav_adj.py::test_c3_correction_dividend_same_ex_date_different_amount PASSED [ 22%]
tests/test_nav_adj.py::test_c3_null_net_ex_date_duplicate_different_ex_date PASSED [ 25%]
tests/test_nav_adj.py::test_c3_dividend_conflict_logged_when_accum_diff_mismatch PASSED [ 27%]
tests/test_nav_adj.py::test_c3_split_nav_changes_next_day_shifted PASSED [ 29%]
tests/test_nav_adj.py::test_c3_split_on_first_nav_date_shifted_to_day2 PASSED [ 31%]
tests/test_nav_adj.py::test_c3_split_unmatched_marks_unreliable_and_nulls_adj PASSED [ 34%]
tests/test_nav_adj.py::test_c3_blank_ratio_split_preserved_and_flagged PASSED [ 36%]
tests/test_nav_adj.py::test_structured_subshare_classification PASSED    [ 38%]
tests/test_nav_adj.py::test_p4_small_split_flat_nav_rejected_by_proportional_tolerance PASSED [ 40%]
tests/test_nav_adj.py::test_p4_small_split_corroborated_by_accum_nav_on_volatile_day PASSED [ 43%]
tests/test_nav_adj.py::test_p5_money_fund_marked_na_null_adj PASSED      [ 45%]
tests/test_nav_adj.py::test_short_term_wealth_bond_marked_na_null_adj PASSED [ 47%]
tests/test_nav_adj.py::test_q2_nav_spike_marks_unreliable_and_nulls_adj PASSED [ 50%]
tests/test_nav_adj.py::test_q3_nav_level_shift_thresholds_by_fund_type PASSED [ 52%]
tests/test_nav_adj.py::test_fix3_market_crowd_exempts_spike_when_40_peers_and_isolates_when_2_peers PASSED [ 54%]
tests/test_nav_adj.py::test_fix3_level_shift_crowd_exemption_and_unrecorded_split_guard PASSED [ 56%]
tests/test_nav_adj.py::test_fix3_multi_reason_stays_isolated_and_no_detail_truncation PASSED [ 59%]
tests/test_nav_adj.py::test_fix3_q4_split_and_dividend_at_found_vs_code_reuse_and_pre_1to7d PASSED [ 61%]
tests/test_nav_adj.py::test_fix3_first_row_placeholder_1_to_1_5_recovers_and_keeps_1to1 PASSED [ 63%]
tests/test_pagination.py::test_per_api_page_limits_configured PASSED     [ 65%]
tests/test_pagination.py::test_paged_query_fetches_all_pages_for_3000_cap_api PASSED [ 68%]
tests/test_pagination.py::test_non_paged_warns_when_hitting_page_limit PASSED [ 70%]
tests/test_pagination.py::test_paged_warns_when_unconfigured_api_hits_suspicious_round_cap PASSED [ 72%]
tests/test_pagination.py::test_paged_caps_requested_limit_above_server_cap PASSED [ 75%]
tests/test_raw_archive.py::test_p2_tushare_same_day_same_params_does_not_overwrite PASSED [ 77%]
tests/test_raw_archive.py::test_p2_akshare_same_day_same_params_does_not_overwrite PASSED [ 79%]
tests/test_validate_m2.py::test_adj_ret_mismatch_and_jump_and_accum_rules PASSED [ 81%]
tests/test_validate_m2.py::test_jump_suppressed_on_split_date PASSED     [ 84%]
tests/test_validate_m2.py::test_missing_nav_distinguishes_daily_vs_qdii PASSED [ 86%]
tests/test_validate_m2.py::test_c1_live_fund_nav_stale_by_frequency_and_adj_self_jump PASSED [ 88%]
tests/test_validate_m2.py::test_p5_nav_jump_matches_shifted_split_effective_date PASSED [ 90%]
tests/test_validate_m2.py::test_q2_nav_spike_closes_10_to_15_pct_equity_blind_spot PASSED [ 93%]
tests/test_validate_m2.py::test_q3_nav_level_shift_detected_in_validate PASSED [ 95%]
tests/test_validate_m2.py::test_q4_pre_inception_nav_classification PASSED [ 97%]
tests/test_validate_m2.py::test_fix3_validate_single_fund_market_crowd_exemption PASSED [100%]

============================= 44 passed in 13.00s =============================
```

### 4.2 `scripts/check_m2.py --calc-version v2 --check-eastmoney` 基准与 17 项断言输出
```text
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
  [PASS] 4. adj_self_jump outside adj_unreliable == 0 & unreliable emits NULL: unmarked_adj_self_jump=0, unreliable_funds=1063, unreliable_with_nonnull_adj=0
  [PASS] 5. Duplicate dividend double-counting == 0: multi_row_record_date_groups=80, double_counted=0
  [PASS] 6. collect_task failed count == 0 (M2): m2_failed=0, all_tasks_failed=34
  [PASS] 7. Unique key duplicates == 0: {'div_dups': 0, 'split_dups': 0, 'mgr_dups': 0, 'dq_dups': 0}
  [PASS] 8. Blank-ratio splits preserved & flagged: null_ratio_rows=24, unregistered=0
  [PASS] 9. Sample 6 benchmark funds valid: all 6 sample funds non-null and within tolerance
  [PASS] 10. Unregistered live_fund_nav_stale == 0: ref_date=2026-12-02, registered=1097, unregistered=0, exempt_periodic_reits(<=150td)=23
  [PASS] 11. Amortized-cost funds (货币型 + 短期理财债券型) marked N/A (NULL adj, 1:1 rows): 货币型=1062(with_nav=1045), 短期理财债券型=151(with_nav=150), nav_rows=2759921, adj_rows(v2)=2759921, nonnull_adj=0
  [PASS] 12. Q1: All dividend_conflict funds in adj_unreliable & NULL adj: dividend_conflict_funds=161, not_in_adj_unreliable=0, nonnull_adj_rows=0
  [PASS] 13. Q2+fix3: Reliable raw spikes all have market_move_exempt & SQL crowd>=30; nav_spike isolated: nav_spike_funds=45, not_in_adj_unreliable=0, nonnull_adj=0, reliable_exempt_spikes=181, violations=0
  [PASS] 14. Q3+fix3: Reliable |adj_nav ret|>thr all have market_move_exempt(SQL crowd>=30) or first_row_placeholder: checked_reliable_funds=31887, exempt_q3_rows=257, violations=0
  [PASS] 15. Q4+fix3: code_reuse_or_reset & pre_found_1to7d pre-found NULL & first post adj_factor==1: checked_funds=930, pre_found_nonnull_rows=0, bad_first_post_factor=0
  [PASS] 16. Q4+fix3: No misclassified share-conversion/dividend fund in code_reuse_or_reset: code_reuse_or_reset_funds=11, misclassified=0
  [PASS] 17. fix3 §1.4: Must-recover & must-stay-isolated benchmark lists match: must_recover=11(bad=[]), must_isolate=40(bad=[])

M2 CHECK PASSED: ALL ASSERTIONS SUCCEEDED in 2724.8s.
```
