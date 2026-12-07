# 里程碑 M2 首行占位规则修正与文档更正（M2-fix3.1）

- **交付时间**：2026-12-07｜**执行范围**：仅重算既有 `first_row_placeholder` 登记的 **76 只**基金（每只单事务原子提交，全局规则不动；共 upsert `189,870` 行 `fund_nav_adj`、`256` 行 `data_quality_issue`，耗时 **`939.8s`**）。
- **硬约束合规**：未改动 `fund_nav` 原始表与 `v1`；未调用 Tushare/AkShare（`check_m2.py` 未传 `--check-eastmoney`）；未启动 M3/M4；新脚本不提供 `--resume` 参数（传参即以退出码 `1` 拒绝）；密钥扫描 **0 泄露**。
- **变更文件**：[nav_adj.py](file:///e:/Project/fund_quant_analysis/fund_quant/calc/nav_adj.py)（`FIRST_ROW_PLACEHOLDER_GAP_DAYS`: `30 → 365`，[validate_m2.py](file:///e:/Project/fund_quant_analysis/fund_quant/calc/validate_m2.py) 直接复用该常量）、[run_m2_fix3_recalc.py](file:///e:/Project/fund_quant_analysis/scripts/run_m2_fix3_recalc.py)（移除硬编码）、[run_m2_fix31_recalc.py](file:///e:/Project/fund_quant_analysis/scripts/run_m2_fix31_recalc.py)（新增）、[test_nav_adj.py](file:///e:/Project/fund_quant_analysis/tests/test_nav_adj.py)（扩展单测）、[check_m2.py](file:///e:/Project/fund_quant_analysis/scripts/check_m2.py)（新增第 18 项断言）。
- **产物日志**：重算日志 [m2_fix31_recalc_20261207.log](file:///e:/Project/fund_quant_analysis/logs/m2_fix31_recalc_20261207.log)｜差异报告 [m2_fix31_diff_20261207.json](file:///e:/Project/fund_quant_analysis/logs/m2_fix31_diff_20261207.json)｜验收日志 [m2_fix31_check_20261207.log](file:///e:/Project/fund_quant_analysis/logs/m2_fix31_check_20261207.log)。

## 1. 规则修改与不变量校验

- **唯一规则变更**：`FIRST_ROW_PLACEHOLDER_GAP_DAYS` 由 `30` 调整为 **`365`**。判定条件不变（Q4 截断后剩余序列首条 `unit_nav = 1.0000`，且下一条满足 `(a)` 事件调整后 `|r| > Q3 阈值` 或 `(b)` 间隔 `> 365` 天）；处理方式不变（首行 `adj_factor/adj_nav` 置 `NULL`，次行 `factor=1` 起算）。
- **单基金原子事务**：每只基金在单事务内 `DELETE` 非全局 `data_quality_issue`（保留 `nav_code_not_in_fund`、`live_fund_no_nav`、`null_status_no_nav`、`pre_inception_nav`、`split_ratio_missing`）、`upsert` `v2` 复权行、`upsert` 新非全局 issue；同时共享全市场 `MarketCrowdIndex`（`min_abs_r=0.03`）。

| 不变量指标 | 重算前（BEFORE） | 重算后（AFTER） | 结论 |
|---|---:|---:|---|
| `fund_nav` 行数 | `38,961,474` | `38,961,474` | 一致 |
| `fund_nav` `sum(unit_nav)` | `54895406.961828` | `54895406.961828` | 一致 |
| `fund_nav` `sum(accum_nav)` | `49710064.696508` | `49710064.696508` | 一致 |
| `fund_nav` `max(fetched_at)` | `2026-12-03 11:27:05.668844+08` | `2026-12-03 11:27:05.668844+08` | 一致 |
| `fund_nav_adj(v1)` 行数 | `38,961,390` | `38,961,390` | 一致 |
| `fund_nav_adj(v1)` `sum(adj_nav)` | `55488655.778477` | `55488655.778477` | 一致 |

## 2. 预期结果逐项对照（16/16 全部精确吻合）

| 核对项 | 预期值 | 实测值 | 结论 |
|---|---:|---:|---|
| `first_row_placeholder` 基金数 | `76 → 24` | `76 → 24`（21 只可靠 + 3 只隔离） | PASS |
| 命中—跳变（`\|adj_r\| > Q3`） | 7 只（指定名单） | **7 只**（名单完全一致，见下） | PASS |
| 命中—间隔 `> 365` 天 | 17 只（指定名单） | **17 只**（名单完全一致，见下） | PASS |
| 不命中（恢复首行） | 52 只 + `511520.SH` 等 ETF | **52 只**（节选 16 只 + `511520.SH` 均未命中） | PASS |
| 恢复 52 只首行复权 | 51 只 `factor=1, adj_nav=1.0`；`150357.SZ` 仍 `NULL` | 51 只精确为 `1.000000`；`150357.SZ` 为 `NULL` | PASS |
| 样例 `200002.OF` 前两行 `adj_nav` | `1.0 → 0.9407` | `2004-05-21: 1.000000 → 2004-06-30: 0.940700` | PASS |
| 恢复 52 只首步分红/拆分 | 0 笔 | **0 笔** | PASS |
| 恢复 52 只最大首步涨跌 | 权益 `+8.82%` / 债券 `+3.01%` | 混合 `+8.82%`（`026539.OF`）/ 债券 `+3.01%`（`014485.OF`） | PASS |
| `adj_unreliable` | `1,063`（名单完全不变） | `1,063`（恢复 `0`、新增 `0`） | PASS |
| `dividend_conflict` | `161` 只 | `161` 只 / `422` 行（不变） | PASS |
| `nav_spike` / `nav_level_shift` | 不新增 | `45` 只 `62` 行 / `549` 只 `792` 行（不变） | PASS |
| 其余 23 类 DQ 规则（含全局规则） | 全部不变 | 全部精确不变（`data_quality_issue` 总数 `194,178 → 194,126`） | PASS |
| `v2` 总行数 | `38,961,474`（不变） | `38,961,474`（不变） | PASS |
| `v2` 非空 `adj_nav` 行数 | `34,624,257 → 34,624,308`（`+51`） | `34,624,257 → 34,624,308`（**`+51`**） | PASS |
| `v2` `sum(adj_nav)` 校验 | 预期精确 `+51.000000` | `49623615.465027 → 49623666.465027`（**`+51.000000`**） | PASS |

- **保留命中—跳变 7 只**：`003810.OF`（隔离）、`004049.OF`、`005214.OF`、`007350.OF`、`007501.OF`、`011148.OF`、`027951.OF`（隔离）。
- **保留命中—间隔 > 365 天 17 只**：`002839.OF`、`003441.OF`、`003449.OF`（隔离）、`003570.OF`、`003864.OF`、`004051.OF`、`004922.OF`、`004924.OF`、`004980.OF`、`005408.OF`、`005466.OF`、`005792.OF`、`006326.OF`、`006831.OF`、`007909.OF`、`008627.OF`、`024028.OF`。
- **恢复 52 只分类与抽查**：混合型 31 只（`-5.53%` `121002.OF` ~ `+8.82%` `026539.OF`）、债券型 13 只（`0.00%` ~ `+3.01%` `014485.OF`，`305d`）、股票型 6 只（`-5.93%` `200002.OF` ~ `+0.55%` `014690.OF`）、孤儿代码 2 只（`000353.OF`、`37001B.OF`，`112d`、`0.00%`）；其中 `002105.OF`（`333d`, `-1.13%`）已恢复，`150357.SZ`（`34d`, `+0.01%`）因原隔离原因首行保持 `NULL`。全部 52 只清单见 [m2_fix31_diff_20261207.json](file:///e:/Project/fund_quant_analysis/logs/m2_fix31_diff_20261207.json)。

## 3. M2-fix3 文档与脚本更正

1. **fix3 重算实际分两次运行**（详见 [m2_fix3_recalc_20261204.log](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_recalc_20261204.log)）：
   - **首次全量（`2026-12-04 17:32:47`）**：目标并集 **`3,079` 只**（修复前隔离 `1,341` + 成立日前有净值 `1,742` + 首行占位候选 `119`，存在重叠）。于 `18:10:19` 完成全部 `3,079/3,079` 单基金原子提交（`adj_rows=5,324,503`、`dq_rows=110,314`），随后在只读 `check_pre_inception_nav()` 相关子查询 `EXISTS` 处阻塞而中止。
   - **二次续跑（`2026-12-04 18:35:40`）**：修复 `check_pre_inception_nav()` SQL 后以 `--resume-from-global` 续跑全局规则刷新、`VACUUM ANALYZE`、后置不变量与差异报告导出，于 `19:07:53` 完成（耗时 `1932.4s`）。
2. **`m2_fix3_diff_20261204.json` 中 `recalc_scope` 更正与去硬编码**：原 JSON（[m2_fix3_diff_20261204.json](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_diff_20261204.json)）的 `recalc_scope` 来自续跑，其中 `pre_inception_funds=0`、`placeholder_candidates=0` 为空集占位值，`total_recalc_funds=3050` 为续跑重建候选数，`adj_rows_upserted=5324503`（及 `total_dq_rows=110314`）为脚本内硬编码。更正后的真实值如下，且已删除 [run_m2_fix3_recalc.py](file:///e:/Project/fund_quant_analysis/scripts/run_m2_fix3_recalc.py) 中的硬编码数字，改为正则解析首次全量日志（缺失则输出 `null`）：

| `recalc_scope` 字段 | 原 JSON（续跑值） | 更正后真实值（来自 `17:32` 全量日志） |
|---|---:|---:|
| `total_recalc_funds` | `3,050` | **`3,079`** |
| `before_unrel` | `1,341` | **`1,341`** |
| `pre_inception_funds` | `0`（非真实值） | **`1,742`** |
| `placeholder_candidates` | `0`（非真实值） | **`119`** |
| `adj_rows_upserted` | `5,324,503`（原硬编码） | **`5,324,503`**（已改日志解析） |
| `dq_rows_upserted` | （原未输出，硬编码 `110,314`） | **`110,314`**（已改日志解析） |

3. **`v2 − v1` 84 行归属更正**：更正 [M2-fix3.md](file:///e:/Project/fund_quant_analysis/docs/changes/M2-fix3.md#L103-L105) 中“全部 42 个孤儿代码”的表述。核对 [m2_fix3_v2_minus_v1_20261204.csv](file:///e:/Project/fund_quant_analysis/logs/m2_fix3_v2_minus_v1_20261204.csv) 与 `fund` 表确认：**`41` 个**为孤儿代码（`in_fund_table=False`，共 83 行）；另有 **`1` 个**代码 **`017558.OF`**（华夏中证沪港深500ETF联接-C，`fund_type='股票型'`，`status='D'`，`found_date=2022-12-28`，唯一一条净值 `2024-09-11`、`unit_nav=0.859000`）**在 `fund` 表中**（合计 `41 + 1 = 42` 个代码、84 行）。

## 4. 测试与验收结果

- **单测扩展**（[test_nav_adj.py](file:///e:/Project/fund_quant_analysis/tests/test_nav_adj.py) `test_fix3_first_row_placeholder_1_to_1_5_recovers_and_keeps_1to1`）：覆盖 `1.0 → 40d +0.5%`（不命中、首行保留）、`365d` 边界（不命中）、`1.0 → 400d +0.5%`（命中）、`1.0 → 3d +51.42%`（命中）、`1.0 → 次日 100:1 缩股`（`split_ratio=0.01`，不命中）。
- **`pytest -v`**：**`44 passed in 13.27s`**（退出码 `0`）；`py_compile` 通过；`run_m2_fix31_recalc.py --resume` 实测报错退出码 `1`。
- **`scripts/check_m2.py --calc-version v2`**（第 1–18 项全部 PASS，退出码 `0`，**总耗时 `2595.2s`**）：

```text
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
  [PASS] 18. fix3.1: All first_row_placeholder satisfy (a) or (b) (>365d) & 0 false-null first rows: registered=24(jump=7,gap_only=17,bad=0), reliable_post_q4_null_funds=21, false_null_first_row=0

M2 CHECK PASSED: ALL ASSERTIONS SUCCEEDED in 2595.2s.
```
