import { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Download } from 'lucide-react';
import { api, apiUrl } from '../../lib/api';
import { fmtInt, fmtPct, isValidNum, toneColorVar, valueTone } from '../../lib/format';
import type { FundOverviewResponse, MetaResponse, NavHistoryResponse } from '../../types';
import { PeerTrack } from '../Tooltip';

type SubTab = 'perf' | 'nav' | 'dca' | 'div';

const WINDOW_ORDER = ['1w', '1m', '3m', '6m', 'ytd', '1y', '2y', '3y', '5y', 'inception'] as const;
const CHART_COMPAT_PRESETS = new Set(['1m', '3m', '6m', 'ytd', '1y', '3y', '5y', 'inception']);

interface PerfHistoryCardProps {
  tsCode: string;
  overview: FundOverviewResponse;
  meta: MetaResponse;
  activePreset: string;
  onSelectHorizon: (presetKey: string) => void;
}

export function PerfHistoryCard({
  tsCode,
  overview,
  meta,
  activePreset,
  onSelectHorizon,
}: PerfHistoryCardProps) {
  const isMoney = overview.profile.is_money;
  const dcaRows = overview.dca_returns ?? [];
  const divRows = overview.dividends ?? [];
  const hasDca = !isMoney && dcaRows.length > 0;

  const [subTab, setSubTab] = useState<SubTab>('perf');
  const [navPage, setNavPage] = useState(1);
  const [navPageSize, setNavPageSize] = useState(20);
  const [navYear, setNavYear] = useState<number | null>(null);
  const [navData, setNavData] = useState<NavHistoryResponse | null>(null);
  const [navLoading, setNavLoading] = useState(false);

  // Lazy-fetch paginated historical NAV / money-yield rows only when the user opens `历史净值明细`
  useEffect(() => {
    if (subTab !== 'nav') return;
    const ctrl = new AbortController();
    setNavLoading(true);
    api
      .fundNavHistory(tsCode, { page: navPage, pageSize: navPageSize, year: navYear }, ctrl.signal)
      .then((res) => setNavData(res))
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setNavLoading(false);
      });
    return () => ctrl.abort();
  }, [subTab, tsCode, navPage, navPageSize, navYear]);

  const byW = overview.metrics_by_window;
  const peerGroup = overview.metrics.find((m) => m.peer_group)?.peer_group ?? null;
  const peerGroupDisplay = peerGroup ? peerGroup.split('|').filter((v, i, a) => a.indexOf(v) === i).join(' · ') : null;

  const tabs: { key: SubTab; label: string; count?: number }[] = [
    { key: 'perf', label: '阶段业绩与同类排名' },
    { key: 'nav', label: isMoney ? '历史收益明细' : '历史净值明细' },
    ...(hasDca ? [{ key: 'dca' as const, label: '普通定投测算' }] : []),
    ...(!isMoney ? [{ key: 'div' as const, label: '历史分红', count: divRows.length }] : []),
  ];

  // Dividend quick summary
  const divCut1y = (() => {
    const d = new Date(overview.snapshot_date || Date.now());
    d.setDate(d.getDate() - 366);
    return d.toISOString().slice(0, 10);
  })();
  const div1yCnt = divRows.filter((dv) => (dv.ex_date || dv.ann_date || '') >= divCut1y).length;
  const divCashSum = divRows.reduce((acc, dv) => (isValidNum(dv.div_cash) ? acc + dv.div_cash : acc), 0);

  return (
    <div className="surface-card rounded-2xl p-4">
      {/* Segmented sub-tab header */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
        <div className="no-scrollbar flex items-center gap-1 overflow-x-auto" role="tablist">
          {tabs.map((t) => {
            const active = subTab === t.key;
            return (
              <button
                key={t.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSubTab(t.key)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12px] font-semibold transition-all whitespace-nowrap ${
                  active
                    ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)] shadow-[var(--shadow-xs)]'
                    : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                }`}
              >
                <span>{t.label}</span>
                {typeof t.count === 'number' && t.count > 0 && (
                  <span
                    className={`rounded-full px-1.5 py-[1px] font-mono-num text-[10px] ${
                      active ? 'bg-white/20 text-[var(--brand-ink)]' : 'bg-[var(--bg-subtle)] text-[var(--ink-muted)]'
                    }`}
                  >
                    {t.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        {subTab === 'perf' && peerGroupDisplay && (
          <span className="text-[11px] text-[var(--ink-muted)]" title={`M5 确定性同类分组：${peerGroup}`}>
            同类口径：<strong className="font-semibold text-[var(--ink-secondary)]">{peerGroupDisplay}</strong>
          </span>
        )}
        {subTab === 'nav' && navData && (
          <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
            共 {fmtInt(navData.total)} 条记录
          </span>
        )}
        {subTab === 'dca' && (
          <span className="text-[11px] text-[var(--ink-muted)]">等额定期买入 · 复权净值 v2 客观算术</span>
        )}
        {subTab === 'div' && divRows.length > 0 && (
          <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
            累计 {divRows.length} 次 · 近1年 {div1yCnt} 次 · 累计每份派息 ¥{divCashSum.toFixed(4)}
          </span>
        )}
      </div>

      {/* SUB-TAB 1: 阶段业绩与同类排名 */}
      {subTab === 'perf' && (
        <div className="overflow-x-auto anim-fade">
          <table className="w-full text-[12px] tabular-nums">
            <thead className="border-b border-[var(--border)] text-[11px] text-[var(--ink-muted)]">
              <tr>
                <th className="py-2 text-left font-semibold">时间区间</th>
                <th className="py-2 text-right font-semibold">{isMoney ? '本基金 7日年化均值' : '本基金涨跌幅'}</th>
                <th className="py-2 text-right font-semibold">同类平均</th>
                <th className="py-2 text-right font-semibold">超同类</th>
                <th className="w-[210px] py-2 pl-4 text-left font-semibold">同类排名与客观分位</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {WINDOW_ORDER.map((w) => {
                const m = byW[w];
                const selfVal = isMoney ? m?.money_7d_yield_mean : m?.total_return;
                const peerAvg = isMoney ? m?.peer_avg_y7d : m?.peer_avg_return;
                const excess = m?.peer_excess;
                const presetKey = w === 'inception' ? 'all' : w;
                const clickable = CHART_COMPAT_PRESETS.has(w);
                const isChartFocus = activePreset === presetKey;
                const label = (meta.window_labels[w] ?? w).replace('以来', '来');
                const rangeTip = m?.start_date
                  ? `${m.start_date} ~ ${m.as_of_nav_date ?? m.end_date ?? ''}`
                  : '成立未满该窗口期';
                return (
                  <tr
                    key={w}
                    onClick={() => {
                      if (clickable) onSelectHorizon(presetKey);
                    }}
                    title={clickable ? `${rangeTip} · 点击将上方走势图切至「${label}」` : rangeTip}
                    className={`transition-colors ${clickable ? 'cursor-pointer hover:bg-[var(--bg-hover)]' : ''} ${
                      isChartFocus ? 'bg-[var(--bg-active)]/55' : ''
                    }`}
                  >
                    <td className="py-2.5 pr-2 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className={`font-semibold ${isChartFocus ? 'text-[var(--accent-ink)]' : 'text-[var(--ink-primary)]'}`}>
                          {label}
                        </span>
                        {m && !m.is_complete && (
                          <span className="rounded bg-[var(--bg-subtle)] px-1 py-[1px] text-[9.5px] text-[var(--ink-faint)]" title="成立未满该窗口，不参与完整窗口同类排名">
                            未满
                          </span>
                        )}
                      </div>
                    </td>
                    <td
                      className="py-2.5 text-right font-bold"
                      style={{ color: isMoney ? (isValidNum(selfVal) ? 'var(--accent-ink)' : 'var(--ink-faint)') : toneColorVar(valueTone(selfVal)) }}
                    >
                      {isMoney ? fmtPct(selfVal, 3) : fmtPct(selfVal, 2, { signed: true })}
                    </td>
                    <td className="py-2.5 text-right text-[var(--ink-secondary)]">
                      {isMoney ? fmtPct(peerAvg, 3) : fmtPct(peerAvg, 2, { signed: true })}
                    </td>
                    <td
                      className="py-2.5 text-right font-semibold"
                      style={{ color: toneColorVar(valueTone(excess)) }}
                    >
                      {isValidNum(excess)
                        ? isMoney
                          ? `${excess > 0 ? '+' : ''}${(excess * 100).toFixed(2)}%`
                          : fmtPct(excess, 2, { signed: true })
                        : '—'}
                    </td>
                    <td className="py-2 pl-4">
                      {isValidNum(m?.peer_percentile) && isValidNum(m?.peer_rank) && isValidNum(m?.peer_count) ? (
                        <div className="max-w-[200px]">
                          <PeerTrack percentile={m.peer_percentile} rank={m.peer_rank} count={m.peer_count} />
                        </div>
                      ) : (
                        <span className="text-[11px] text-[var(--ink-faint)]">
                          {m && !m.is_complete ? '未满窗口不排名' : '—'}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[10.5px] text-[var(--ink-faint)]">
            <span>同类平均为快照日 {overview.snapshot_date} 同分组完整窗口存续基金算术均值；点击区间行可联动上方走势图。</span>
            <span>客观分位 = 排名 / 同类数（越小越靠前）</span>
          </div>
        </div>
      )}

      {/* SUB-TAB 2: 历史净值明细 / 货基历史收益明细 */}
      {subTab === 'nav' && (
        <div className="space-y-3 anim-fade">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <select
                value={navYear ?? ''}
                onChange={(e) => {
                  const v = e.target.value;
                  setNavYear(v ? Number(v) : null);
                  setNavPage(1);
                }}
                aria-label="按年份筛选历史净值"
                className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1 text-[11.5px] font-medium tabular-nums text-[var(--ink-secondary)] focus:border-[var(--accent)] focus:outline-none"
              >
                <option value="">全部年份</option>
                {(navData?.years ?? []).map((yr) => (
                  <option key={yr} value={yr}>{yr} 年</option>
                ))}
              </select>
              <select
                value={navPageSize}
                onChange={(e) => {
                  setNavPageSize(Number(e.target.value));
                  setNavPage(1);
                }}
                aria-label="每页显示条数"
                className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1 text-[11.5px] font-medium tabular-nums text-[var(--ink-secondary)] focus:border-[var(--accent)] focus:outline-none"
              >
                {[20, 50, 100].map((sz) => (
                  <option key={sz} value={sz}>每页 {sz} 条</option>
                ))}
              </select>
            </div>

            <a
              href={apiUrl(`/api/fund/${encodeURIComponent(tsCode)}/nav_history.csv${navYear ? `?year=${navYear}` : ''}`)}
              download
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              title="下载当前筛选范围的完整历史净值 CSV"
            >
              <Download className="h-3.5 w-3.5" />
              <span>导出完整 CSV</span>
            </a>
          </div>

          {navLoading && !navData ? (
            <div className="space-y-2 py-2">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="skeleton h-8 rounded-lg" />
              ))}
            </div>
          ) : navData && navData.items.length > 0 ? (
            <>
              <div className={`overflow-x-auto rounded-xl border border-[var(--border)] ${navLoading ? 'opacity-60' : ''}`}>
                <table className="w-full text-[12px] tabular-nums">
                  <thead className="border-b border-[var(--border)] bg-[var(--bg-subtle)] text-[11px] text-[var(--ink-muted)]">
                    {isMoney ? (
                      <tr>
                        <th className="px-3 py-2 text-left font-semibold">日期</th>
                        <th className="px-3 py-2 text-right font-semibold">7日年化收益率</th>
                        <th className="px-3 py-2 text-right font-semibold">每万份收益 (元)</th>
                        <th className="px-3 py-2 text-right font-semibold">数据口径</th>
                      </tr>
                    ) : (
                      <tr>
                        <th className="px-3 py-2 text-left font-semibold">净值日期</th>
                        <th className="px-3 py-2 text-right font-semibold">单位净值</th>
                        <th className="px-3 py-2 text-right font-semibold">累计净值</th>
                        <th className="px-3 py-2 text-right font-semibold">复权净值 (v2)</th>
                        <th className="px-3 py-2 text-right font-semibold">日涨跌幅</th>
                      </tr>
                    )}
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {navData.items.map((row) =>
                      isMoney ? (
                        <tr key={row.date} className="hover:bg-[var(--bg-hover)]">
                          <td className="px-3 py-2 font-mono-num font-medium text-[var(--ink-primary)]">{row.date}</td>
                          <td className="px-3 py-2 text-right font-bold text-[var(--accent-ink)]">
                            {isValidNum(row.yield_7d_pct) ? `${row.yield_7d_pct.toFixed(3)}%` : '—'}
                          </td>
                          <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">
                            {isValidNum(row.income_per_10k) ? row.income_per_10k.toFixed(4) : '—'}
                          </td>
                          <td className="px-3 py-2 text-right text-[11px] text-[var(--ink-muted)]">
                            {row.source === 'official' ? '官方披露' : '复利净值推导'}
                          </td>
                        </tr>
                      ) : (
                        <tr key={row.date} className="hover:bg-[var(--bg-hover)]">
                          <td className="px-3 py-2 whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <span className="font-mono-num font-medium text-[var(--ink-primary)]">{row.date}</span>
                              {isValidNum(row.div_cash) && row.div_cash > 0 && (
                                <span
                                  className="rounded-md bg-[var(--warn-soft)] px-1.5 py-[1px] text-[10px] font-semibold text-[var(--warn)]"
                                  title={`除息日每份现金分红 ¥${row.div_cash.toFixed(4)}（每10份派 ¥${(row.div_cash * 10).toFixed(4)}）`}
                                >
                                  分红 ¥{row.div_cash.toFixed(4)}
                                </span>
                              )}
                              {isValidNum(row.split_ratio) && row.split_ratio > 0 && (
                                <span
                                  className="rounded-md bg-[var(--accent-soft)] px-1.5 py-[1px] text-[10px] font-semibold text-[var(--accent-ink)]"
                                  title={`份额折算/拆分比例 ${row.split_ratio}`}
                                >
                                  拆分 ×{row.split_ratio.toFixed(2)}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="px-3 py-2 text-right font-semibold text-[var(--ink-primary)]">
                            {isValidNum(row.unit_nav) ? row.unit_nav.toFixed(4) : '—'}
                          </td>
                          <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">
                            {isValidNum(row.accum_nav) ? row.accum_nav.toFixed(4) : '—'}
                          </td>
                          <td className="px-3 py-2 text-right text-[var(--ink-muted)]">
                            {isValidNum(row.adj_nav) ? row.adj_nav.toFixed(4) : '—'}
                          </td>
                          <td
                            className="px-3 py-2 text-right font-bold"
                            style={{ color: toneColorVar(valueTone(row.daily_return_pct)) }}
                            title={row.ret_basis === 'unit' ? '按原始单位净值计算' : '按复权净值(v2)计算（已还原分红拆分）'}
                          >
                            {isValidNum(row.daily_return_pct)
                              ? `${row.daily_return_pct > 0 ? '+' : ''}${row.daily_return_pct.toFixed(2)}%`
                              : '—'}
                          </td>
                        </tr>
                      ),
                    )}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] tabular-nums text-[var(--ink-muted)]">
                <span>
                  {isMoney
                    ? '优先采用官方披露 7 日年化与万份收益，早期缺口由复利净值推导衔接。'
                    : navData.is_adj_unreliable
                      ? '复权不可靠基金已按原始单位净值计算日涨跌幅。'
                      : '日涨跌幅基于复权净值(v2)计算，分红/拆分当日已还原真实收益。'}
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={navData.page <= 1}
                    onClick={() => setNavPage((p) => Math.max(1, p - 1))}
                    className="inline-flex items-center gap-0.5 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    <span>上一页</span>
                  </button>
                  <span className="px-1.5 font-mono-num text-[var(--ink-secondary)]">
                    {navData.page} / {navData.max_page}
                  </span>
                  <button
                    type="button"
                    disabled={navData.page >= navData.max_page}
                    onClick={() => setNavPage((p) => Math.min(navData.max_page, p + 1))}
                    className="inline-flex items-center gap-0.5 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                  >
                    <span>下一页</span>
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="py-8 text-center text-[12px] text-[var(--ink-muted)]">暂无历史净值记录</div>
          )}
        </div>
      )}

      {/* SUB-TAB 3: 普通定投测算 (Deterministic Arithmetic ONLY) */}
      {subTab === 'dca' && hasDca && (
        <div className="overflow-x-auto anim-fade">
          <table className="w-full text-[12px] tabular-nums">
            <thead className="border-b border-[var(--border)] text-[11px] text-[var(--ink-muted)]">
              <tr>
                <th className="py-2 text-left font-semibold">时间区间</th>
                <th className="py-2 text-left font-semibold">定投节奏与期数</th>
                <th className="py-2 text-right font-semibold">普通定投收益率</th>
                <th className="py-2 text-right font-semibold">同期一次性买入</th>
                <th className="py-2 text-right font-semibold">定投 − 一次性</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {dcaRows.map((d) => {
                const label = (meta.window_labels[d.window] ?? d.window).replace('以来', '来');
                return (
                  <tr
                    key={d.window}
                    className="hover:bg-[var(--bg-hover)]"
                    title={d.start_date ? `${d.start_date} ~ ${d.end_date}` : '成立未满该区间'}
                  >
                    <td className="py-2.5 font-semibold text-[var(--ink-primary)]">{label}</td>
                    <td className="py-2.5 text-[11.5px] text-[var(--ink-muted)]">
                      {d.is_complete && d.periods >= 2 ? (
                        <span className="rounded-md bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10.5px] text-[var(--ink-secondary)]">
                          {d.cadence === 'weekly' ? '周定投' : '月定投'} · {d.periods} 期
                        </span>
                      ) : (
                        <span className="text-[var(--ink-faint)]">未满区间</span>
                      )}
                    </td>
                    <td className="py-2.5 text-right font-bold" style={{ color: toneColorVar(valueTone(d.dca_return)) }}>
                      {fmtPct(d.dca_return, 2, { signed: true })}
                    </td>
                    <td className="py-2.5 text-right text-[var(--ink-secondary)]" style={{ color: toneColorVar(valueTone(d.lump_return)) }}>
                      {fmtPct(d.lump_return, 2, { signed: true })}
                    </td>
                    <td className="py-2.5 text-right font-medium" style={{ color: toneColorVar(valueTone(d.diff_return)) }}>
                      {fmtPct(d.diff_return, 2, { signed: true })}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2.5 text-[10.5px] text-[var(--ink-faint)]">
            公式：等额定期买入累计份额 × 期末复权净值 ÷ 总投入本金 − 1（近1月按周、其余按月，不含申赎费与主观择时策略，仅供历史分布研究）。
          </p>
        </div>
      )}

      {/* SUB-TAB 4: 历史分红 */}
      {subTab === 'div' && !isMoney && (
        <div className="anim-fade">
          {divRows.length > 0 ? (
            <div className="max-h-[300px] overflow-auto rounded-xl border border-[var(--border)]">
              <table className="w-full text-[12px] tabular-nums">
                <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-subtle)] text-[11px] text-[var(--ink-muted)]">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold">除息日</th>
                    <th className="px-3 py-2 text-left font-semibold">分红方案 (每10份)</th>
                    <th
                      className="px-3 py-2 text-right font-semibold"
                      title="按除息日单位净值折算：10万 ÷ 除息日单位净值 × 每份派息"
                    >
                      投10万估算派息
                    </th>
                    <th className="px-3 py-2 text-left font-semibold">红利发放日</th>
                    <th className="px-3 py-2 text-left font-semibold">进度</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {divRows.slice(0, 60).map((dv, i) => (
                    <tr key={`${dv.ex_date}-${i}`} className="hover:bg-[var(--bg-hover)]">
                      <td className="px-3 py-2 font-mono-num font-medium text-[var(--ink-primary)]">{dv.ex_date || '—'}</td>
                      <td className="px-3 py-2 font-semibold text-[var(--pos)]">
                        {isValidNum(dv.per_10_cash)
                          ? `10派 ¥${dv.per_10_cash.toFixed(4)}`
                          : isValidNum(dv.div_cash)
                            ? `每份 ¥${dv.div_cash.toFixed(4)}`
                            : '—'}
                      </td>
                      <td
                        className="px-3 py-2 text-right font-semibold text-[var(--ink-primary)]"
                        title={isValidNum(dv.ex_unit_nav) ? `除息日单位净值 ${dv.ex_unit_nav.toFixed(4)}` : undefined}
                      >
                        {isValidNum(dv.est_100k_cash)
                          ? `¥${dv.est_100k_cash.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                          : '—'}
                      </td>
                      <td className="px-3 py-2 font-mono-num text-[var(--ink-muted)]">{dv.pay_date || '—'}</td>
                      <td className="px-3 py-2 text-[var(--ink-muted)]">{dv.div_proc || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="py-7 text-center text-[12px] text-[var(--ink-muted)]">该基金暂无历史分红记录</div>
          )}
        </div>
      )}
    </div>
  );
}
