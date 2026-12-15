import { useState } from 'react';
import { ArrowDownRight, ArrowUpRight, ChevronDown, ChevronUp } from 'lucide-react';
import type { ChartPalette } from '../../lib/chartTheme';
import { fmtYi, isValidNum } from '../../lib/format';
import type { HoldingsResponse } from '../../types';
import { EChart } from '../EChart';
import { DetailNotice } from './DetailNotice';
import { buildStackedAllocOption } from './detailCharts';

interface HoldingsTabProps {
  tsCode: string;
  isMoney: boolean;
  wide: boolean;
  cp: ChartPalette;
  holdings: HoldingsResponse | null;
  loading: boolean;
  indTopN: number;
  onChangeIndTopN: (n: number) => void;
  holdPeriodKey: string;
  onChangeHoldPeriodKey: (k: string) => void;
  onOpenStock: (symbol: string, stockName?: string | null) => void;
}

function BondHoldingsTable({
  rows,
  srcCode,
  meta,
}: {
  rows: HoldingsResponse['bonds']['rows'];
  srcCode?: string | null;
  meta?: HoldingsResponse['bonds']['meta'];
}) {
  const maxRatio = Math.max(10, ...rows.map((b) => (isValidNum(b.nav_ratio) ? b.nav_ratio : 0)));
  return (
    <div className="surface-card rounded-2xl p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">重仓债券明细与调仓</h3>
          {isValidNum(meta?.top5_sum_pct) && (
            <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--accent-ink)]">
              前5大重仓债合计 {meta!.top5_sum_pct!.toFixed(2)}%
            </span>
          )}
          {meta?.has_prev && meta.prev_end_date && (
            <span className="inline-flex flex-wrap items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-2.5 py-0.5 text-[10.5px] tabular-nums text-[var(--ink-secondary)]">
              <span className="text-[var(--ink-muted)]">较 {meta.prev_end_date}：</span>
              {meta.new_count > 0 && <strong className="text-[var(--accent-ink)]">新增 {meta.new_count}</strong>}
              {meta.up_count > 0 && <strong className="text-[var(--pos)]">增持 {meta.up_count}</strong>}
              {meta.down_count > 0 && <strong className="text-[var(--neg)]">减持 {meta.down_count}</strong>}
            </span>
          )}
        </div>
        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
          {meta?.curr_end_date ? `更新于 ${meta.curr_end_date} · ` : ''}
          {rows.length} 只{srcCode ? ` · 来源 ${srcCode}` : ''}
        </span>
      </div>
      <div className="max-h-[320px] overflow-auto">
        <table className="w-full text-[12px] tabular-nums">
          <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-surface)] text-[11px] text-[var(--ink-muted)]">
            <tr>
              <th className="w-8 py-2 text-left font-semibold">#</th>
              <th className="py-2 text-left font-semibold">债券代码</th>
              <th className="py-2 text-left font-semibold">债券简称</th>
              <th className="py-2 text-right font-semibold">市值 (万元)</th>
              <th className="w-[170px] py-2 pl-4 text-left font-semibold">占净值比</th>
              <th className="py-2 pl-3 text-right font-semibold">较上期变动</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-subtle)]">
            {rows.map((b, i) => {
              const ratio = isValidNum(b.nav_ratio) ? b.nav_ratio : null;
              const barW = ratio !== null ? Math.min(100, (ratio / maxRatio) * 100) : 0;
              const ds = b.diff_status;
              return (
                <tr key={i} className="hover:bg-[var(--bg-hover)]">
                  <td className="py-2 font-mono-num text-[11px] text-[var(--ink-faint)]">{b.rank ?? i + 1}</td>
                  <td className="py-2 font-mono-num text-[var(--ink-secondary)]">{String(b.bond_code ?? b.symbol ?? '—')}</td>
                  <td className="py-2 font-semibold text-[var(--ink-primary)]">{String(b.bond_name ?? '—')}</td>
                  <td className="py-2 text-right text-[var(--ink-secondary)]">
                    {isValidNum(b.mkv) ? Number(b.mkv).toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—'}
                  </td>
                  <td className="py-2 pl-4">
                    {ratio !== null ? (
                      <div className="flex items-center gap-2">
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                          <div className="h-full rounded-full" style={{ width: `${barW}%`, background: 'var(--accent)' }} />
                        </div>
                        <span className="w-12 text-right font-semibold text-[var(--ink-primary)]">{ratio.toFixed(2)}%</span>
                      </div>
                    ) : <span className="text-[var(--ink-faint)]">—</span>}
                  </td>
                  <td className="py-2 pl-3 text-right">
                    {ds === 'new' ? (
                      <span className="inline-flex items-center rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--accent-ink)]">新增</span>
                    ) : ds === 'up' && isValidNum(b.delta_ratio_pct) ? (
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-[var(--pos-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--pos)]">
                        <ArrowUpRight className="h-3 w-3" />+{b.delta_ratio_pct.toFixed(2)}%
                      </span>
                    ) : ds === 'down' && isValidNum(b.delta_ratio_pct) ? (
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-[var(--neg-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--neg)]">
                        <ArrowDownRight className="h-3 w-3" />{b.delta_ratio_pct.toFixed(2)}%
                      </span>
                    ) : ds === 'flat' ? (
                      <span className="rounded-md bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--ink-muted)]">持平</span>
                    ) : <span className="text-[var(--ink-faint)]">—</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function HoldingsTab({
  tsCode,
  isMoney,
  wide,
  cp,
  holdings,
  loading,
  indTopN,
  onChangeIndTopN,
  holdPeriodKey,
  onChangeHoldPeriodKey,
  onOpenStock,
}: HoldingsTabProps) {
  const [showAssetTbl, setShowAssetTbl] = useState(false);
  const [showIndTbl, setShowIndTbl] = useState(false);
  const [showExitedTop10, setShowExitedTop10] = useState(false);

  if (loading && !holdings) {
    return (
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 anim-fade">
        <div className="skeleton h-[340px] rounded-2xl" />
        <div className="skeleton h-[340px] rounded-2xl" />
      </div>
    );
  }
  if (!holdings) return null;

  if (
    isMoney &&
    holdings.asset.stacked.dates.length === 0 &&
    holdings.industry.stacked.dates.length === 0 &&
    holdings.top10.length === 0
  ) {
    return (
      <div className="space-y-4 anim-fade">
        <div className="surface-card rounded-2xl p-6 text-center space-y-2">
          <div className="text-[14px] font-bold text-[var(--ink-primary)]">货币类基金不持有股票</div>
          <p className="mx-auto max-w-[520px] text-[12px] leading-relaxed text-[var(--ink-muted)]">
            货币基金依法投资于同业存单、短融、买入返售金融资产及现金，无股票重仓与股票行业配置；
            查看货基收益稳定性、规模变动及综合费率请切至「走势与风险」「规模与经理」或「费率与分红」。
          </p>
        </div>
        {holdings.bonds.rows.length > 0 && (
          <BondHoldingsTable rows={holdings.bonds.rows} srcCode={holdings.bonds.src_code} meta={holdings.bonds.meta} />
        )}
      </div>
    );
  }

  return (
    <div className="space-y-5 anim-fade">
      <div className={`grid gap-4 ${wide ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
        {/* Asset allocation card */}
        <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
          <div className="mb-2 flex h-8 items-center justify-between gap-2">
            <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">资产配置随时间变化</h3>
            <span className="text-[11px] text-[var(--ink-muted)]">
              {holdings.asset.src_code && holdings.asset.src_code !== tsCode ? `主份额 ${holdings.asset.src_code}` : 'PIT 定期报告'}
            </span>
          </div>
          {holdings.asset.stacked.dates.length > 0 ? (
            <>
              {holdings.asset.latest_snapshot && holdings.asset.latest_snapshot.items.length > 0 && (
                <div className="mb-2.5 flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-3 py-2 tabular-nums">
                  <span className="text-[10.5px] font-medium text-[var(--ink-muted)]">
                    最新 ({holdings.asset.latest_snapshot.end_date})
                  </span>
                  {holdings.asset.latest_snapshot.items.map((it) => (
                    <span key={it.asset_type} className="inline-flex items-baseline gap-1 text-[11.5px]">
                      <span className="text-[var(--ink-secondary)]">{it.asset_type}</span>
                      <strong className="font-bold text-[var(--ink-primary)]">{it.ratio.toFixed(2)}%</strong>
                    </span>
                  ))}
                </div>
              )}
              <EChart option={buildStackedAllocOption(holdings.asset.stacked.dates, holdings.asset.stacked.series, cp)} height={285} />
              <div className="mt-2 flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]">
                <span className="text-[10.5px] text-[var(--ink-muted)]">
                  {holdings.asset.has_leverage_gt_100 ? '注：债券基金正回购杠杆可使占比 > 100%。' : `${holdings.asset.stacked.dates.length} 个报告期`}
                </span>
                <button type="button" onClick={() => setShowAssetTbl((v) => !v)} className="text-[11px] font-medium text-[var(--accent)] hover:underline">
                  {showAssetTbl ? '收起明细' : '展开明细'}
                </button>
              </div>
              {showAssetTbl && (
                <div className="mt-2 max-h-[200px] overflow-auto rounded-lg border border-[var(--border)]">
                  <table className="w-full text-[11px] tabular-nums">
                    <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left">报告期</th>
                        <th className="px-2.5 py-1.5 text-left">资产类别</th>
                        <th className="px-2.5 py-1.5 text-right">占比(%)</th>
                        <th className="px-2.5 py-1.5 text-left">来源</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {holdings.asset.rows.slice(0, 120).map((r, i) => (
                        <tr key={i}>
                          <td className="px-2.5 py-1">{String(r.end_date ?? '')}</td>
                          <td className="px-2.5 py-1">{String(r.asset_type ?? '')}</td>
                          <td className="px-2.5 py-1 text-right">{isValidNum(r.ratio) ? r.ratio.toFixed(2) : '—'}</td>
                          <td className="px-2.5 py-1 text-[var(--ink-muted)]">{String(r.source ?? '')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : (
            <div className="flex h-[220px] items-center justify-center px-4 text-center text-[12px] text-[var(--ink-muted)]">
              {isMoney ? '货币基金资产配置（同业存单/债券/逆回购/现金）暂未纳入 M3 补采范围' : '该基金暂未披露或上游未收录资产配置数据'}
            </div>
          )}
        </div>

        {/* Industry allocation card */}
        <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
          <div className="mb-2 flex h-8 items-center justify-between gap-2">
            <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">行业配置随时间变化</h3>
            <div className="flex items-center gap-2">
              {holdings.industry.src_code && holdings.industry.src_code !== tsCode && (
                <span className="text-[10.5px] text-[var(--ink-muted)]">主份额 {holdings.industry.src_code}</span>
              )}
              <select
                value={indTopN}
                onChange={(e) => onChangeIndTopN(Number(e.target.value))}
                aria-label="展示前 N 大行业"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)] focus:outline-none"
              >
                {[5, 6, 8, 10, 12].map((n) => <option key={n} value={n}>前 {n} 行业</option>)}
              </select>
            </div>
          </div>
          {holdings.industry.stacked.dates.length > 0 ? (
            <>
              <EChart option={buildStackedAllocOption(holdings.industry.stacked.dates, holdings.industry.stacked.series, cp)} height={285} />
              <div className="mt-2 flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]">
                <span className="text-[10.5px] text-[var(--ink-muted)]">
                  {holdings.industry.stacked.dates.length} 个报告期 · 底部图例可左右翻页
                </span>
                <button type="button" onClick={() => setShowIndTbl((v) => !v)} className="text-[11px] font-medium text-[var(--accent)] hover:underline">
                  {showIndTbl ? '收起明细' : '展开明细'}
                </button>
              </div>
              {showIndTbl && (
                <div className="mt-2 max-h-[200px] overflow-auto rounded-lg border border-[var(--border)]">
                  <table className="w-full text-[11px] tabular-nums">
                    <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left">报告期</th>
                        <th className="px-2.5 py-1.5 text-left">行业</th>
                        <th className="px-2.5 py-1.5 text-right">占比(%)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {holdings.industry.rows.slice(0, 150).map((r, i) => (
                        <tr key={i}>
                          <td className="px-2.5 py-1">{String(r.end_date ?? '')}</td>
                          <td className="px-2.5 py-1">{String(r.industry ?? '')}</td>
                          <td className="px-2.5 py-1 text-right">{isValidNum(r.nav_ratio) ? r.nav_ratio.toFixed(2) : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : (
            <div className="flex h-[220px] items-center justify-center px-4 text-center text-[12px] text-[var(--ink-muted)]">
              {isMoney ? '货币基金依法不投资股票，无股票行业配置' : '暂无行业配置数据（纯债/QDII/新发基金通常无股票行业配置）'}
            </div>
          )}
        </div>
      </div>

      {/* Pure-bond perspective: promote bond holdings above empty stock card */}
      {holdings.top10.length === 0 && holdings.bonds.rows.length > 0 && (
        <BondHoldingsTable rows={holdings.bonds.rows} srcCode={holdings.bonds.src_code} meta={holdings.bonds.meta} />
      )}

      {/* Top-10 Stock Holdings with Period-over-Period Diff & Streak Pills */}
      {(holdings.top10.length > 0 || holdings.bonds.rows.length === 0) && (
      <div className="surface-card rounded-2xl p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">前十大股票持仓与调仓透视</h3>
              {isValidNum(holdings.top10_meta.sum_ratio_pct) && !holdings.top10_meta.feeder_suppressed && (
                <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--accent-ink)]">
                  合计 {holdings.top10_meta.sum_ratio_pct.toFixed(2)}%
                </span>
              )}
              {holdings.top10_meta.diff_summary?.has_prev && holdings.top10_meta.prev_end_date && (
                <span className="inline-flex flex-wrap items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-2.5 py-0.5 text-[10.5px] tabular-nums text-[var(--ink-secondary)]">
                  <span className="text-[var(--ink-muted)]">较 {holdings.top10_meta.prev_end_date}：</span>
                  {holdings.top10_meta.diff_summary.new_count > 0 && <strong className="text-[var(--accent-ink)]">新进 {holdings.top10_meta.diff_summary.new_count}</strong>}
                  {holdings.top10_meta.diff_summary.up_count > 0 && <strong className="text-[var(--pos)]">增持 {holdings.top10_meta.diff_summary.up_count}</strong>}
                  {holdings.top10_meta.diff_summary.down_count > 0 && <strong className="text-[var(--neg)]">减持 {holdings.top10_meta.diff_summary.down_count}</strong>}
                  {holdings.top10_meta.diff_summary.exited_count > 0 && <span className="text-[var(--ink-muted)]">退出 {holdings.top10_meta.diff_summary.exited_count}</span>}
                </span>
              )}
            </div>
            <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
              {holdings.top10_meta.query_code !== tsCode ? `关联主份额 ${holdings.top10_meta.query_code} · ` : ''}
              以全基金合并净资产作分母
              {isValidNum(holdings.top10_meta.merged_net_asset) ? `（当期 ${fmtYi(holdings.top10_meta.merged_net_asset)}）` : ''}
            </p>
          </div>
          {holdings.stock_periods.length > 0 && (
            <select
              value={holdPeriodKey || `${holdings.stock_periods[0].end_date}|${holdings.stock_periods[0].source}|${holdings.stock_periods[0].ann_date ?? ''}`}
              onChange={(e) => onChangeHoldPeriodKey(e.target.value)}
              aria-label="选择持仓报告期"
              className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1.5 text-[11.5px] tabular-nums text-[var(--ink-secondary)] focus:outline-none"
            >
              {holdings.stock_periods.map((p, i) => {
                const k = `${p.end_date}|${p.source}|${p.ann_date ?? ''}`;
                const ann = p.ann_date ? p.ann_date : p.ann_date_est ? `${p.ann_date_est}(估)` : '—';
                return <option key={k + i} value={k}>{p.end_date} · {p.source} · 公告 {ann}</option>;
              })}
            </select>
          )}
        </div>

        {(holdings.top10_meta.feeder_suppressed || holdings.top10_meta.note) && (
          <div className="mb-3">
            <DetailNotice kind="info">
              {holdings.top10_meta.note || '该基金为 ETF 联接基金，Tushare 原始前十大持仓占比口径易含目标 ETF 穿透重复，按 M5 口径已抑制占比汇总展示，仅保留明细。'}
            </DetailNotice>
          </div>
        )}

        {holdings.top10.length > 0 ? (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-[12px] tabular-nums">
                <thead className="border-b border-[var(--border)] text-[11px] text-[var(--ink-muted)]">
                  <tr>
                    <th className="w-9 py-2 text-left font-semibold">#</th>
                    <th className="py-2 text-left font-semibold">代码</th>
                    <th className="py-2 text-left font-semibold">股票简称</th>
                    <th className="py-2 text-right font-semibold">持仓市值 (万)</th>
                    <th className="py-2 text-right font-semibold">持股数 (万股)</th>
                    <th className="w-[175px] py-2 pl-4 text-left font-semibold">占合并净资产比</th>
                    <th className="py-2 pl-3 text-right font-semibold">较上期变动</th>
                    <th className="py-2 pl-2 text-right font-semibold">连持</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {holdings.top10.map((h, i) => {
                    const maxPct = Math.max(10, ...holdings.top10.map((x) => x.ratio_pct ?? 0));
                    const barW = isValidNum(h.ratio_pct) ? Math.min(100, (h.ratio_pct / maxPct) * 100) : 0;
                    const ds = h.diff_status;
                    return (
                      <tr key={`${h.symbol}-${i}`} className="hover:bg-[var(--bg-hover)]">
                        <td className="py-2.5 font-mono-num text-[11px] text-[var(--ink-faint)]">{h.rank ?? i + 1}</td>
                        <td className="py-2.5 font-mono-num text-[var(--ink-secondary)]">
                          {h.symbol ? (
                            <button type="button" onClick={() => onOpenStock(h.symbol!, h.stock_name)} className="hover:text-[var(--accent)] hover:underline" title={`反查全市场重仓 ${h.stock_name || h.symbol} 的基金`}>
                              {h.symbol}
                            </button>
                          ) : '—'}
                        </td>
                        <td className="py-2.5 font-semibold text-[var(--ink-primary)]">
                          {h.symbol ? (
                            <button type="button" onClick={() => onOpenStock(h.symbol!, h.stock_name)} className="group inline-flex items-center gap-1 hover:text-[var(--accent)]" title={`点击反查全市场重仓「${h.stock_name || h.symbol}」的基金`}>
                              <span>{h.stock_name || '—'}</span>
                              <ArrowUpRight className="h-3 w-3 text-[var(--ink-faint)] opacity-0 transition-opacity group-hover:opacity-100 group-hover:text-[var(--accent)]" />
                            </button>
                          ) : h.stock_name || '—'}
                        </td>
                        <td className="py-2.5 text-right text-[var(--ink-secondary)]">
                          {isValidNum(h.mkv_wan) ? h.mkv_wan.toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—'}
                        </td>
                        <td className="py-2.5 text-right text-[var(--ink-muted)]">
                          {isValidNum(h.amount_wan) ? h.amount_wan.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—'}
                        </td>
                        <td className="py-2.5 pl-4">
                          {isValidNum(h.ratio_pct) ? (
                            <div className="flex items-center gap-2">
                              <div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                                <div className="h-full rounded-full transition-all duration-500" style={{ width: `${barW}%`, background: 'var(--accent)' }} />
                              </div>
                              <span className="w-11 text-right font-semibold text-[var(--ink-primary)]">{h.ratio_pct.toFixed(2)}%</span>
                            </div>
                          ) : <span className="text-[var(--ink-faint)]">—</span>}
                        </td>
                        <td className="py-2.5 pl-3 text-right">
                          {ds === 'new' ? (
                            <span className="inline-flex items-center rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--accent-ink)]">新进</span>
                          ) : ds === 'up' && isValidNum(h.delta_ratio_pct) ? (
                            <span className="inline-flex items-center gap-0.5 rounded-md bg-[var(--pos-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--pos)]">
                              <ArrowUpRight className="h-3 w-3" />+{h.delta_ratio_pct.toFixed(2)}%
                            </span>
                          ) : ds === 'down' && isValidNum(h.delta_ratio_pct) ? (
                            <span className="inline-flex items-center gap-0.5 rounded-md bg-[var(--neg-soft)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--neg)]">
                              <ArrowDownRight className="h-3 w-3" />{h.delta_ratio_pct.toFixed(2)}%
                            </span>
                          ) : ds === 'flat' ? (
                            <span className="rounded-md bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--ink-muted)]">持平</span>
                          ) : <span className="text-[var(--ink-faint)]">—</span>}
                        </td>
                        <td className="py-2.5 pl-2 text-right">
                          {isValidNum(h.streak_q) && h.streak_q > 0 ? (
                            <span
                              className={`inline-block rounded-md px-1.5 py-0.5 font-mono-num text-[10.5px] font-semibold ${
                                h.streak_q >= 4 ? 'bg-[var(--warn-soft)] text-[var(--warn)]' : 'bg-[var(--bg-subtle)] text-[var(--ink-muted)]'
                              }`}
                              title={`连续 ${h.streak_q} 个报告期位列前十大重仓`}
                            >
                              {h.streak_q}期
                            </span>
                          ) : <span className="text-[var(--ink-faint)]">—</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {holdings.exited_top10 && holdings.exited_top10.length > 0 && (
              <div className="mt-3 border-t border-[var(--border-subtle)] pt-2.5">
                <button
                  type="button"
                  onClick={() => setShowExitedTop10((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                >
                  <span>本期退出前十大重仓（{holdings.exited_top10.length} 只 · 对比 {holdings.top10_meta.prev_end_date}）</span>
                  {showExitedTop10 ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                </button>
                {showExitedTop10 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {holdings.exited_top10.map((ex) => (
                      <button
                        key={ex.symbol}
                        type="button"
                        onClick={() => onOpenStock(ex.symbol, ex.stock_name)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1 text-[11px] tabular-nums text-[var(--ink-secondary)] transition-colors hover:border-[var(--accent-border)] hover:bg-[var(--accent-soft)]"
                        title={`反查全市场重仓「${ex.stock_name || ex.symbol}」的基金`}
                      >
                        <span className="font-mono-num text-[var(--ink-muted)]">{ex.symbol}</span>
                        <span className="font-semibold text-[var(--ink-primary)]">{ex.stock_name || '—'}</span>
                        {isValidNum(ex.prev_ratio_pct) && <span className="text-[var(--ink-muted)]">上期 {ex.prev_ratio_pct.toFixed(2)}%</span>}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        ) : (
          <div className="py-10 text-center text-[12px] text-[var(--ink-muted)]">
            {isMoney ? '货币基金依法不投资股票，无前十大股票持仓明细' : '暂无前十大股票持仓明细'}
          </div>
        )}
      </div>
      )}

      {holdings.top10.length > 0 && holdings.bonds.rows.length > 0 && (
        <BondHoldingsTable rows={holdings.bonds.rows} srcCode={holdings.bonds.src_code} meta={holdings.bonds.meta} />
      )}
    </div>
  );
}
