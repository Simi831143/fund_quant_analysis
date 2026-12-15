import { useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, ShieldCheck } from 'lucide-react';
import { fmtInt, isValidNum } from '../../lib/format';
import type { FeesDqResponse, FundProfile } from '../../types';

interface FeesDqTabProps {
  prof: FundProfile;
  isUnrel: boolean;
  feesDq: FeesDqResponse | null;
  loading: boolean;
  onSwitchFund: (code: string) => void;
}

export function FeesDqTab({ prof, isUnrel, feesDq, loading, onSwitchFund }: FeesDqTabProps) {
  const [showAuditDiag, setShowAuditDiag] = useState(false);
  const [dqRuleFilter, setDqRuleFilter] = useState('');

  if (loading && !feesDq) {
    return (
      <div className="space-y-4 anim-fade">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="skeleton h-28 rounded-2xl" />
          <div className="skeleton h-28 rounded-2xl" />
          <div className="skeleton h-28 rounded-2xl" />
        </div>
        <div className="skeleton h-[220px] rounded-2xl" />
      </div>
    );
  }
  if (!feesDq) return null;

  const dqFiltered = (feesDq.dq_detail ?? []).filter((r) => !dqRuleFilter || r.rule === dqRuleFilter);

  return (
    <div className="space-y-5 anim-fade">
      {/* 3 Investor-First Cost Decision Tiles */}
      {feesDq.fee_summary && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div className="kpi-bento rounded-2xl p-4 flex flex-col justify-between">
            <div className="text-[11px] font-semibold text-[var(--ink-muted)]">年度运作总费率</div>
            <div className="mt-1.5 text-[22px] font-extrabold tabular-nums text-[var(--ink-primary)]">
              {isValidNum(feesDq.fee_summary.operating_total_pct)
                ? `${feesDq.fee_summary.operating_total_pct.toFixed(2)}%${feesDq.fee_summary.sales_fee_known ? '' : '*'}`
                : '—'}
            </div>
            <div className="mt-2 flex flex-wrap gap-x-2.5 gap-y-0.5 text-[11px] tabular-nums text-[var(--ink-muted)]">
              <span>管理 {isValidNum(feesDq.fee_summary.mgmt_fee_pct) ? `${feesDq.fee_summary.mgmt_fee_pct.toFixed(2)}%` : '—'}</span>
              <span>托管 {isValidNum(feesDq.fee_summary.custody_fee_pct) ? `${feesDq.fee_summary.custody_fee_pct.toFixed(2)}%` : '—'}</span>
              <span>销售 {isValidNum(feesDq.fee_summary.sales_fee_pct) ? `${feesDq.fee_summary.sales_fee_pct.toFixed(2)}%` : '未披露'}</span>
            </div>
          </div>

          <div className="kpi-bento rounded-2xl p-4 flex flex-col justify-between">
            <div className="text-[11px] font-semibold text-[var(--ink-muted)]">申赎成本与短期避坑</div>
            <div className="mt-1.5 flex items-baseline gap-2 flex-wrap tabular-nums">
              <span className="text-[18px] font-extrabold text-[var(--ink-primary)]">
                {isValidNum(feesDq.fee_summary.front_load_std_pct)
                  ? `申购 ${feesDq.fee_summary.front_load_std_pct.toFixed(2)}%`
                  : prof.market === 'E' ? '场内券商佣金' : '0 申购费 / 待披露'}
              </span>
              {isValidNum(feesDq.fee_summary.front_load_10pct) && (
                <span className="rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--accent-ink)]">
                  1折 {feesDq.fee_summary.front_load_10pct.toFixed(2)}%
                </span>
              )}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
              {isValidNum(feesDq.fee_summary.penalty_7d_pct) && (
                <span className="rounded-md bg-[var(--pos-soft)] px-1.5 py-0.5 font-semibold text-[var(--pos)]">
                  &lt;7天赎回 {feesDq.fee_summary.penalty_7d_pct.toFixed(2)}%
                </span>
              )}
              {feesDq.fee_summary.free_redemption_cond ? (
                <span className="rounded-md bg-[var(--neg-soft)] px-1.5 py-0.5 font-semibold text-[var(--neg)]">
                  {feesDq.fee_summary.free_redemption_cond}免赎回
                </span>
              ) : isValidNum(feesDq.fee_summary.min_redemption_rate_pct) ? (
                <span className="text-[var(--ink-muted)]">
                  最低赎回 {feesDq.fee_summary.min_redemption_rate_pct.toFixed(2)}%（{feesDq.fee_summary.min_redemption_cond}）
                </span>
              ) : null}
            </div>
          </div>

          <div className="kpi-bento rounded-2xl p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1 text-[11px] font-semibold text-[var(--ink-muted)]">
              <span>A / C 份额持有期费率平衡点</span>
              {feesDq.fee_summary.ac_compare && (
                <button
                  type="button"
                  onClick={() =>
                    onSwitchFund(
                      feesDq.fee_summary!.ac_compare!.self_is === 'A'
                        ? feesDq.fee_summary!.ac_compare!.c_code
                        : feesDq.fee_summary!.ac_compare!.a_code,
                    )
                  }
                  className="text-[10.5px] font-semibold text-[var(--accent)] hover:underline"
                >
                  切至{feesDq.fee_summary.ac_compare.self_is === 'A' ? 'C类' : 'A类'} ↗
                </button>
              )}
            </div>
            {feesDq.fee_summary.ac_compare ? (
              <>
                <div className="mt-1.5 flex items-baseline gap-1.5 tabular-nums">
                  <span className="text-[22px] font-extrabold text-[var(--accent-ink)]">
                    {feesDq.fee_summary.ac_compare.breakeven_days_10pct} 天
                  </span>
                  <span className="text-[11px] text-[var(--ink-muted)]">（1折申购口径）</span>
                </div>
                <div className="mt-1.5 text-[10.5px] leading-snug tabular-nums text-[var(--ink-muted)]">
                  纯费率算术：持有 &gt; {feesDq.fee_summary.ac_compare.breakeven_days_10pct} 天 A 类费率更低（标准费率平衡点{' '}
                  {feesDq.fee_summary.ac_compare.breakeven_days_std} 天；年费差 {feesDq.fee_summary.ac_compare.annual_diff_pct.toFixed(2)}%）
                </div>
              </>
            ) : (
              <>
                <div className="mt-1.5 text-[15px] font-bold text-[var(--ink-secondary)]">无 A/C 费率分化</div>
                <div className="mt-1.5 text-[11px] text-[var(--ink-muted)]">
                  {prof.siblings.length > 1
                    ? '同基金份额暂无完整 C 类销售服务费或 A 类前端申购费可比数据'
                    : '该基金为单一份额，无 A/C 类费率选择差异'}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Deduplicated Fee Schedule */}
      <div className="surface-card rounded-2xl p-4">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">完整运作费与申赎阶梯费率表</h3>
          <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">共 {feesDq.fees.length} 项（已合并多源相同项）</span>
        </div>
        {feesDq.fees.length > 0 ? (
          <div className="max-h-[300px] overflow-auto">
            <table className="w-full text-[12px] tabular-nums">
              <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-surface)] text-[11px] text-[var(--ink-muted)]">
                <tr>
                  <th className="py-2 text-left font-semibold">费用类型</th>
                  <th className="py-2 text-left font-semibold">适用条件</th>
                  <th className="py-2 text-right font-semibold">费率</th>
                  <th className="py-2 text-left pl-4 font-semibold">来源</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {feesDq.fees.map((f, i) => (
                  <tr key={i} className="hover:bg-[var(--bg-hover)]">
                    <td className="py-2 font-medium text-[var(--ink-primary)]">{f.fee_type}</td>
                    <td className="py-2 text-[var(--ink-secondary)]">{f.cond_raw || '—'}</td>
                    <td className="py-2 text-right font-semibold text-[var(--ink-primary)]">
                      {isValidNum(f.rate) ? `${f.rate.toFixed(2)}%` : isValidNum(f.fixed_fee) ? `${f.fixed_fee} 元/笔` : f.raw_rate || '—'}
                    </td>
                    <td className="py-2 pl-4 text-[11px] text-[var(--ink-muted)]">{f.source || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="py-8 text-center text-[12px] text-[var(--ink-muted)]">暂无阶梯费率明细</div>
        )}
      </div>

      {/* Historical Dividends Summary & Table */}
      <div className="surface-card rounded-2xl p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">历史分红记录</h3>
            {feesDq.dividends_summary && feesDq.dividends_summary.total_count > 0 && (
              <span className="inline-flex flex-wrap items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-2.5 py-0.5 text-[11px] tabular-nums text-[var(--ink-secondary)]">
                <span>累计 <strong>{feesDq.dividends_summary.total_count}</strong> 次</span>
                <span className="text-[var(--ink-faint)]">·</span>
                <span>近1年 <strong>{feesDq.dividends_summary.recent_1y_count}</strong> 次</span>
                {isValidNum(feesDq.dividends_summary.total_cash_div) && (
                  <>
                    <span className="text-[var(--ink-faint)]">·</span>
                    <span>累计每份派息 <strong className="text-[var(--pos)]">{feesDq.dividends_summary.total_cash_div.toFixed(4)} 元</strong></span>
                  </>
                )}
              </span>
            )}
          </div>
          {feesDq.dividends_summary?.latest_ex_date && (
            <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">最近除息：{feesDq.dividends_summary.latest_ex_date}</span>
          )}
        </div>
        {feesDq.dividends_summary && feesDq.dividends_summary.rows.length > 0 ? (
          <div className="max-h-[240px] overflow-auto rounded-xl border border-[var(--border)]">
            <table className="w-full text-[11.5px] tabular-nums">
              <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                <tr>
                  <th className="px-3 py-1.5 text-left font-semibold">除息日</th>
                  <th className="px-3 py-1.5 text-left font-semibold">红利发放日</th>
                  <th className="px-3 py-1.5 text-right font-semibold">每10份派息 (元)</th>
                  <th className="px-3 py-1.5 text-right font-semibold" title="按除息日单位净值折算：10万 ÷ 除息日单位净值 × 每份派息">投10万估算</th>
                  <th className="px-3 py-1.5 text-left font-semibold">进度</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {feesDq.dividends_summary.rows.map((dv, i) => (
                  <tr key={i} className="hover:bg-[var(--bg-hover)]">
                    <td className="px-3 py-1.5 font-mono-num font-medium text-[var(--ink-primary)]">{dv.ex_date || '—'}</td>
                    <td className="px-3 py-1.5 font-mono-num text-[var(--ink-muted)]">{dv.pay_date || '—'}</td>
                    <td className="px-3 py-1.5 text-right font-semibold text-[var(--pos)]">
                      {isValidNum(dv.per_10_cash) ? `10派 ¥${dv.per_10_cash.toFixed(4)}` : isValidNum(dv.div_cash) ? dv.div_cash.toFixed(4) : '—'}
                    </td>
                    <td className="px-3 py-1.5 text-right font-semibold text-[var(--ink-primary)]">
                      {isValidNum(dv.est_100k_cash) ? `¥${dv.est_100k_cash.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—'}
                    </td>
                    <td className="px-3 py-1.5 text-[var(--ink-muted)]">{dv.div_proc || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="py-5 text-center text-[12px] text-[var(--ink-muted)]">该基金暂无历史分红记录</div>
        )}
      </div>

      {/* Collapsible Engineering Data Quality & Lineage Diagnostics */}
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] overflow-hidden shadow-[var(--shadow-xs)]">
        <button
          type="button"
          onClick={() => setShowAuditDiag((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-hover)]"
        >
          <div className="flex flex-wrap items-center gap-2">
            {feesDq.dq_total === 0 ? <ShieldCheck className="h-4 w-4 text-[var(--neg)]" /> : <AlertTriangle className="h-4 w-4 text-[var(--warn)]" />}
            <span className="text-[12.5px] font-bold text-[var(--ink-primary)]">底层数据体检与代码变更记录</span>
            <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-[var(--ink-secondary)]">
              {feesDq.dq_total === 0 ? '0 条异常' : `${fmtInt(feesDq.dq_total)} 条记录`}
            </span>
            {(feesDq.lineage.length > 0 || feesDq.history.length > 1) && (
              <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                谱系/变更 {feesDq.lineage.length + Math.max(0, feesDq.history.length - 1)} 条
              </span>
            )}
          </div>
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink-muted)]">
            <span>{showAuditDiag || isUnrel ? '收起' : '展开详情'}</span>
            {showAuditDiag || isUnrel ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </span>
        </button>

        {(showAuditDiag || isUnrel) && (
          <div className="border-t border-[var(--border-subtle)] px-4 py-3.5 space-y-4">
            {feesDq.dq_total === 0 ? (
              <div className="rounded-xl bg-[var(--neg-soft)] px-4 py-2.5 text-[12px] text-[var(--neg)]">
                该基金当前在 <code>data_quality_issue</code> 中无异常校验记录。
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => setDqRuleFilter('')}
                      className={`rounded-full px-2.5 py-1 text-[11px] font-medium ${!dqRuleFilter ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]' : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)]'}`}
                    >
                      全部 ({fmtInt(feesDq.dq_total)})
                    </button>
                    {feesDq.dq_summary.map((s, i) => (
                      <button
                        key={`${s.table_name}-${s.rule}-${s.resolved}-${i}`}
                        type="button"
                        onClick={() => setDqRuleFilter(dqRuleFilter === s.rule ? '' : s.rule)}
                        className={`rounded-full px-2.5 py-1 text-[11px] font-medium tabular-nums transition-colors ${
                          dqRuleFilter === s.rule ? 'bg-[var(--accent)] text-white' : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                        }`}
                      >
                        {s.rule} · {fmtInt(s.issue_count)} {s.resolved ? '(已解)' : ''}
                      </button>
                    ))}
                  </div>
                  {feesDq.dq_total > feesDq.dq_shown && (
                    <span className="text-[10.5px] text-[var(--ink-muted)]">展示最新 {feesDq.dq_shown} 条</span>
                  )}
                </div>
                <div className="max-h-[240px] overflow-auto rounded-xl border border-[var(--border)]">
                  <table className="w-full text-[11.5px] tabular-nums">
                    <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-semibold">日期</th>
                        <th className="px-3 py-1.5 text-left font-semibold">表</th>
                        <th className="px-3 py-1.5 text-left font-semibold">规则</th>
                        <th className="px-3 py-1.5 text-left font-semibold">状态</th>
                        <th className="px-3 py-1.5 text-left font-semibold">详情</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {dqFiltered.map((d, i) => (
                        <tr key={i} className="hover:bg-[var(--bg-hover)]">
                          <td className="px-3 py-1.5 font-mono-num whitespace-nowrap">{d.date || '—'}</td>
                          <td className="px-3 py-1.5 font-mono-num text-[var(--ink-muted)] whitespace-nowrap">{d.table_name}</td>
                          <td className="px-3 py-1.5 font-mono-num text-[var(--ink-primary)] whitespace-nowrap">{d.rule}</td>
                          <td className="px-3 py-1.5 whitespace-nowrap">
                            <span className={`rounded px-1.5 py-0.5 text-[10px] ${d.resolved ? 'bg-[var(--neg-soft)] text-[var(--neg)]' : 'bg-[var(--warn-soft)] text-[var(--warn)]'}`}>
                              {d.resolved ? '已解决' : '待关注'}
                            </span>
                          </td>
                          <td className="px-3 py-1.5 text-[var(--ink-secondary)] max-w-[360px] truncate" title={d.detail ?? ''}>
                            {d.detail || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            {(feesDq.lineage.length > 0 || feesDq.history.length > 1) && (
              <div className="space-y-2.5 pt-2 border-t border-[var(--border-subtle)]">
                <div className="text-[12px] font-bold text-[var(--ink-primary)]">代码谱系与 SCD2 变更历史</div>
                {feesDq.lineage.length > 0 && (
                  <div className="space-y-1.5">
                    {feesDq.lineage.map((l, i) => (
                      <div key={i} className="flex flex-wrap items-center gap-2 rounded-lg bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-[11.5px]">
                        <span className="font-mono-num font-semibold">{l.old_code}</span>
                        <span className="text-[var(--ink-faint)]">→</span>
                        <span className="font-mono-num font-semibold text-[var(--accent-ink)]">{l.new_code}</span>
                        {l.relation_type && <span className="rounded bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10.5px]">{l.relation_type}</span>}
                        {l.effective_date && <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">{l.effective_date}</span>}
                      </div>
                    ))}
                  </div>
                )}
                {feesDq.history.length > 0 && (
                  <div className="overflow-x-auto">
                    <table className="w-full text-[11.5px] tabular-nums">
                      <thead className="border-b border-[var(--border)] text-[var(--ink-muted)]">
                        <tr>
                          <th className="py-1.5 text-left">生效区间</th>
                          <th className="py-1.5 text-left">名称</th>
                          <th className="py-1.5 text-left">类型</th>
                          <th className="py-1.5 text-right">管理/托管费</th>
                          <th className="py-1.5 text-left pl-3">变更字段</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-subtle)]">
                        {feesDq.history.map((h, i) => (
                          <tr key={i}>
                            <td className="py-1.5 whitespace-nowrap text-[var(--ink-muted)]">
                              {h.valid_from || '—'} ~ {h.is_current ? '当前' : h.valid_to || '—'}
                            </td>
                            <td className="py-1.5 font-medium text-[var(--ink-primary)]">{h.name || '—'}</td>
                            <td className="py-1.5 text-[var(--ink-secondary)]">{h.fund_type || '—'}</td>
                            <td className="py-1.5 text-right text-[var(--ink-secondary)]">
                              {isValidNum(h.m_fee) ? `${h.m_fee}%` : '—'} / {isValidNum(h.c_fee) ? `${h.c_fee}%` : '—'}
                            </td>
                            <td className="py-1.5 pl-3 text-[var(--ink-muted)]">{h.change_fields || '初始快照'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
