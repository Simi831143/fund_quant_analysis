import { useEffect, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronRight,
  Download,
  GitCompareArrows,
  Minimize2,
  RotateCcw,
  Search,
  SlidersHorizontal,
} from 'lucide-react';
import { apiUrl, buildScreenerQuery } from '../lib/api';
import {
  fmtPct,
  fmtRank,
  fmtRatio,
  isValidNum,
  shortFundType,
  toneColorVar,
  valueTone,
  WIN_SHORT_CN,
} from '../lib/format';
import type { MetaResponse, ScreenerFilters, ScreenerRow } from '../types';

interface FullTableViewProps {
  meta: MetaResponse;
  filters: ScreenerFilters;
  activeLens: string;
  rows: ScreenerRow[];
  total: number;
  page: number;
  maxPage: number;
  isMoneyOnly: boolean;
  loading: boolean;
  compareCodes: string[];
  maxCompare: number;
  activeFilterCount: number;
  onPatchFilters: (patch: Partial<ScreenerFilters>, resetLens?: boolean) => void;
  onSelectLens: (lens: string) => void;
  onOpenFilterDrawer: () => void;
  onCollapse: () => void;
  onInspectFund: (code: string) => void;
  onBatchAddCompare: (codes: string[]) => void;
  onReset: () => void;
}

type TableViewPreset = 'overview' | 'returns' | 'risk' | 'cost' | 'etf';

const TABLE_PRESETS: readonly { key: TableViewPreset; label: string }[] = [
  { key: 'overview', label: '综合概览' },
  { key: 'returns', label: '收益与排名' },
  { key: 'risk', label: '风险与回撤' },
  { key: 'cost', label: '费率与规模' },
  { key: 'etf', label: '场内 ETF' },
];

export function FullTableView({
  meta,
  filters,
  activeLens,
  rows,
  total,
  page,
  maxPage,
  isMoneyOnly,
  loading,
  compareCodes,
  maxCompare,
  activeFilterCount,
  onPatchFilters,
  onSelectLens,
  onOpenFilterDrawer,
  onCollapse,
  onInspectFund,
  onBatchAddCompare,
  onReset,
}: FullTableViewProps) {
  const [checked, setChecked] = useState<string[]>([]);
  const [colPreset, setColPreset] = useState<TableViewPreset>(() =>
    filters.markets.includes('E') ? 'etf' : 'overview',
  );
  useEffect(() => {
    if (filters.markets.includes('E')) setColPreset('etf');
    else if (colPreset === 'etf') setColPreset('overview');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.markets.join(',')]);

  const winShort = WIN_SHORT_CN[filters.window] ?? filters.window;
  const csvHref = apiUrl(`/api/export/screener.csv?${buildScreenerQuery(filters)}`);

  const toggleSort = (key: string) => {
    if (filters.sort_by === key) {
      onPatchFilters({ sort_dir: filters.sort_dir === 'desc' ? 'asc' : 'desc', page: 1 });
    } else {
      const asc = ['peer_percentile', 'total_fee_rate_pct', 'volatility', 'tracking_error', 'ts_code'].includes(key);
      onPatchFilters({ sort_by: key, sort_dir: asc ? 'asc' : 'desc', page: 1 });
    }
  };

  const toggleCheck = (code: string) =>
    setChecked((cur) => (cur.includes(code) ? cur.filter((x) => x !== code) : [...cur, code]));

  const SortTh = ({ label, sortKey, align = 'right' }: { label: string; sortKey?: string; align?: 'left' | 'right' }) => {
    const active = sortKey && filters.sort_by === sortKey;
    return (
      <th
        className={`sticky top-0 z-10 border-b border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2.5 text-[11px] font-semibold text-[var(--ink-secondary)] whitespace-nowrap ${
          align === 'left' ? 'text-left' : 'text-right'
        } ${sortKey ? 'cursor-pointer select-none hover:text-[var(--ink-primary)]' : ''}`}
        onClick={() => sortKey && toggleSort(sortKey)}
      >
        <span className={`inline-flex items-center gap-1 ${align === 'right' ? 'justify-end' : ''}`}>
          <span>{label}</span>
          {active && (filters.sort_dir === 'desc' ? <ArrowDown className="h-3 w-3 text-[var(--accent)]" /> : <ArrowUp className="h-3 w-3 text-[var(--accent)]" />)}
        </span>
      </th>
    );
  };

  return (
    <div className="mx-auto flex h-full max-w-[1920px] flex-col gap-3 p-4 pb-4 anim-fade">
      {/* Header toolbar */}
      <div className="surface-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={onCollapse}
            className="flex items-center gap-1.5 rounded-xl bg-[var(--brand-bg)] px-3 py-1.5 text-[12px] font-semibold text-[var(--brand-ink)] hover:bg-[var(--brand-bg-hover)]"
          >
            <Minimize2 className="h-3.5 w-3.5" />
            <span>返回分栏</span>
          </button>
          <span className="text-[14px] font-bold tabular-nums text-[var(--ink-primary)]">
            命中 {total.toLocaleString('en-US')} 只
          </span>
          <div className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-2.5 py-1">
            <Search className="h-3.5 w-3.5 text-[var(--ink-faint)]" />
            <input
              type="text"
              value={filters.search}
              onChange={(e) => onPatchFilters({ search: e.target.value, page: 1 })}
              placeholder="搜索代码 / 简称 / 管理人…"
              className="w-48 bg-transparent text-[12px] text-[var(--ink-primary)] focus:outline-none"
            />
          </div>
          <div className="hidden xl:flex items-center gap-1">
            {meta.quick_lenses.map((l) => (
              <button
                key={l.name}
                type="button"
                onClick={() => onSelectLens(l.name)}
                className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  activeLens === l.name
                    ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                    : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                }`}
              >
                {l.name}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {checked.length > 0 && (
            <button
              type="button"
              onClick={() => {
                onBatchAddCompare(checked.slice(0, maxCompare));
                setChecked([]);
              }}
              className="flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-[var(--accent-hover)]"
            >
              <GitCompareArrows className="h-3.5 w-3.5" />
              <span>加入对比 ({checked.length})</span>
            </button>
          )}
          <button
            type="button"
            onClick={onOpenFilterDrawer}
            className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>精细筛选{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
          </button>
          <button
            type="button"
            onClick={onReset}
            className="flex items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>重置</span>
          </button>
          <a
            href={csvHref}
            download
            className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
          >
            <Download className="h-3.5 w-3.5" />
            <span>导出 CSV</span>
          </a>
        </div>
      </div>

      {/* Column View Presets Ribbon (Koyfin / Jisilu inspired multi-view table) */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1">
        <div className="flex flex-wrap items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-1 shadow-[var(--shadow-xs)]">
          {TABLE_PRESETS.map((p) => {
            const active = colPreset === p.key;
            return (
              <button
                key={p.key}
                type="button"
                onClick={() => {
                  setColPreset(p.key);
                  if (p.key === 'etf' && !filters.markets.includes('E')) {
                    onSelectLens('场内 ETF/LOF');
                  }
                }}
                className={`rounded-lg px-3 py-1 text-[11.5px] font-semibold transition-all ${
                  active
                    ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)] shadow-[var(--shadow-xs)]'
                    : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                }`}
              >
                {p.label}
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-2 text-[11px] text-[var(--ink-muted)]">
          <span>
            当前视角：<strong className="text-[var(--ink-primary)]">{TABLE_PRESETS.find((x) => x.key === colPreset)?.label}</strong>
          </span>
          {colPreset === 'etf' && <span>· 含最新收盘价、场内折溢价率与近 20 日均成交额</span>}
        </div>
      </div>

      {/* Scrollable full table */}
      <div className="surface-card flex-1 min-h-0 overflow-hidden rounded-2xl flex flex-col">
        <div className="flex-1 overflow-auto">
          <table className={`w-full border-collapse text-[12px] tabular-nums ${loading ? 'opacity-60' : ''}`}>
            <thead>
              <tr>
                <th className="sticky top-0 left-0 z-20 w-9 border-b border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-2.5 text-center">
                  <span className="sr-only">选择</span>
                </th>
                <th
                  onClick={() => toggleSort('ts_code')}
                  className="sticky top-0 left-9 z-20 cursor-pointer border-b border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2.5 text-left text-[11px] font-semibold text-[var(--ink-secondary)] whitespace-nowrap"
                >
                  代码
                </th>
                <th className="sticky top-0 left-[122px] z-20 border-b border-r border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2.5 text-left text-[11px] font-semibold text-[var(--ink-secondary)] whitespace-nowrap">
                  基金简称（点击看详情）
                </th>
                <SortTh label="类型" align="left" />
                {colPreset === 'overview' && <SortTh label="市场" align="left" />}
                <SortTh label="状态" align="left" />
                {(colPreset === 'overview' || colPreset === 'cost') && <SortTh label="管理人" align="left" />}
                <SortTh label="规模(亿)" sortKey="latest_net_asset" />
                {(colPreset === 'overview' || colPreset === 'cost') && <SortTh label="年限" sortKey="found_date" />}

                {colPreset === 'etf' ? (
                  <>
                    <SortTh label="最新收盘" />
                    <SortTh label="折溢价率" />
                    <SortTh label="20日均成交(亿)" />
                    <SortTh label={`${winShort}收益`} sortKey="total_return" />
                    <SortTh label="最大回撤" sortKey="max_drawdown" />
                    <SortTh label="跟踪误差" sortKey="tracking_error" />
                    <SortTh label="年费率" sortKey="total_fee_rate_pct" />
                    <SortTh label="同类排名" sortKey="peer_percentile" />
                  </>
                ) : isMoneyOnly ? (
                  <>
                    <SortTh label="7日年化均值" sortKey="money_7d_yield_mean" />
                    <SortTh label="最新7日年化" sortKey="money_7d_yield_latest" />
                    <SortTh label="同类排名" sortKey="peer_percentile" />
                    <SortTh label="年费率" sortKey="total_fee_rate_pct" />
                    <SortTh label="经理任期" sortKey="mgr_tenure_years" />
                    <SortTh label="规模同比" sortKey="scale_change_yoy" />
                  </>
                ) : colPreset === 'returns' ? (
                  <>
                    <SortTh label={`${winShort}收益`} sortKey="total_return" />
                    <SortTh label="年化收益" sortKey="ann_return" />
                    <SortTh label="同类排名" sortKey="peer_percentile" />
                    <SortTh label="Alpha" sortKey="alpha" />
                    <SortTh label="信息比率" sortKey="info_ratio" />
                    <SortTh label="月度胜率" sortKey="monthly_win_rate" />
                    <SortTh label="最大回撤" sortKey="max_drawdown" />
                    <SortTh label="夏普" sortKey="sharpe" />
                  </>
                ) : colPreset === 'risk' ? (
                  <>
                    <SortTh label="最大回撤" sortKey="max_drawdown" />
                    <SortTh label="波动率" sortKey="volatility" />
                    <SortTh label="下行波动" sortKey="downside_vol" />
                    <SortTh label="夏普" sortKey="sharpe" />
                    <SortTh label="索提诺" sortKey="sortino" />
                    <SortTh label="卡玛" sortKey="calmar" />
                    <SortTh label="Beta" sortKey="beta" />
                    <SortTh label="跟踪误差" sortKey="tracking_error" />
                  </>
                ) : colPreset === 'cost' ? (
                  <>
                    <SortTh label="年费率" sortKey="total_fee_rate_pct" />
                    <SortTh label="前十大集中度" sortKey="top10_holding_ratio" />
                    <SortTh label="经理任期" sortKey="mgr_tenure_years" />
                    <SortTh label="规模环比" sortKey="scale_change_qoq" />
                    <SortTh label="规模同比" sortKey="scale_change_yoy" />
                    <SortTh label={`${winShort}收益`} sortKey="total_return" />
                    <SortTh label="同类排名" sortKey="peer_percentile" />
                  </>
                ) : (
                  <>
                    <SortTh label={`${winShort}收益`} sortKey="total_return" />
                    <SortTh label="年化收益" sortKey="ann_return" />
                    <SortTh label="最大回撤" sortKey="max_drawdown" />
                    <SortTh label="波动率" sortKey="volatility" />
                    <SortTh label="夏普" sortKey="sharpe" />
                    <SortTh label="卡玛" sortKey="calmar" />
                    <SortTh label="同类排名" sortKey="peer_percentile" />
                    <SortTh label="年费率" sortKey="total_fee_rate_pct" />
                    <SortTh label="前十大" sortKey="top10_holding_ratio" />
                    <SortTh label="经理任期" sortKey="mgr_tenure_years" />
                    <SortTh label="规模同比" sortKey="scale_change_yoy" />
                  </>
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {rows.map((r) => {
                const isChk = checked.includes(r.ts_code);
                const inCmp = compareCodes.includes(r.ts_code);
                return (
                  <tr
                    key={r.ts_code}
                    className={`transition-colors hover:bg-[var(--bg-hover)] ${isChk ? 'bg-[var(--bg-active)]' : ''}`}
                  >
                    <td className="sticky left-0 z-10 bg-[var(--bg-surface)] px-2.5 py-2 text-center">
                      <input
                        type="checkbox"
                        checked={isChk}
                        onChange={() => toggleCheck(r.ts_code)}
                        className="h-3.5 w-3.5 rounded accent-[var(--accent)]"
                      />
                    </td>
                    <td className="sticky left-9 z-10 bg-[var(--bg-surface)] px-3 py-2 font-mono-num text-[11.5px] text-[var(--ink-secondary)] whitespace-nowrap">
                      {r.ts_code}
                    </td>
                    <td className="sticky left-[122px] z-10 max-w-[200px] truncate border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2">
                      <button
                        type="button"
                        onClick={() => onInspectFund(r.ts_code)}
                        className="font-semibold text-[var(--ink-primary)] hover:text-[var(--accent)] hover:underline truncate max-w-full text-left"
                        title={r.name}
                      >
                        {r.name}
                      </button>
                      {inCmp && (
                        <span className="ml-1.5 rounded bg-[var(--accent-soft)] px-1 py-0.5 text-[9.5px] font-semibold text-[var(--accent-ink)]">
                          对比中
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-[var(--ink-secondary)] whitespace-nowrap">{shortFundType(r.fund_type)}</td>
                    {colPreset === 'overview' && (
                      <td className="px-3 py-2 text-[var(--ink-muted)] whitespace-nowrap">{r.market === 'E' ? '场内' : r.market === 'O' ? '场外' : '—'}</td>
                    )}
                    <td className="px-3 py-2 whitespace-nowrap">
                      <span className={`rounded px-1.5 py-0.5 text-[10.5px] font-medium ${
                        r.status === 'L' ? 'bg-[var(--neg-soft)] text-[var(--neg)]' : r.status === 'D' ? 'bg-[var(--pos-soft)] text-[var(--pos)]' : 'bg-[var(--bg-subtle)] text-[var(--ink-muted)]'
                      }`}>
                        {r.status === 'L' ? '存续' : r.status === 'D' ? '已清盘' : '未知'}
                      </span>
                    </td>
                    {(colPreset === 'overview' || colPreset === 'cost') && (
                      <td className="max-w-[120px] truncate px-3 py-2 text-[var(--ink-muted)]" title={r.management ?? ''}>{r.management ?? '—'}</td>
                    )}
                    <td className="px-3 py-2 text-right font-medium text-[var(--ink-primary)]">
                      {isValidNum(r.latest_net_asset) ? (r.latest_net_asset / 1e8).toFixed(1) : '—'}
                    </td>
                    {(colPreset === 'overview' || colPreset === 'cost') && (
                      <td className="px-3 py-2 text-right text-[var(--ink-muted)]">{isValidNum(r.age_years) ? r.age_years.toFixed(1) : '—'}</td>
                    )}

                    {colPreset === 'etf' ? (
                      <>
                        <td className="px-3 py-2 text-right font-mono-num font-medium text-[var(--ink-primary)]">
                          {isValidNum(r.etf_close) ? r.etf_close.toFixed(3) : '—'}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold">
                          {!(r.is_money_like || r.is_money_fund) && isValidNum(r.etf_premium_rate) && Math.abs(r.etf_premium_rate) < 2 ? (
                            <span
                              className="rounded px-1.5 py-0.5 text-[11px]"
                              style={{
                                color: r.etf_premium_rate > 0.0005 ? 'var(--pos)' : r.etf_premium_rate < -0.0005 ? 'var(--neg)' : 'var(--ink-secondary)',
                                background: r.etf_premium_rate > 0.005 ? 'var(--pos-soft)' : r.etf_premium_rate < -0.005 ? 'var(--neg-soft)' : 'transparent',
                              }}
                              title={r.etf_trade_date ? `折溢价截止日 ${r.etf_trade_date}` : undefined}
                            >
                              {r.etf_premium_rate > 0 ? '+' : ''}{(r.etf_premium_rate * 100).toFixed(2)}%
                            </span>
                          ) : '—'}
                        </td>
                        <td className="px-3 py-2 text-right font-medium text-[var(--ink-primary)]">
                          {isValidNum(r.etf_avg_amount_20d)
                            ? r.etf_avg_amount_20d >= 1e5
                              ? `${(r.etf_avg_amount_20d / 1e5).toFixed(2)} 亿`
                              : `${(r.etf_avg_amount_20d / 10).toFixed(0)} 万`
                            : '—'}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold" style={{ color: toneColorVar(valueTone(r.total_return)) }}>
                          {fmtPct(r.total_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right" style={{ color: isValidNum(r.max_drawdown) && r.max_drawdown < 0 ? 'var(--neg)' : 'var(--ink-faint)' }}>
                          {fmtPct(r.max_drawdown, 2)}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.tracking_error, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">
                          {isValidNum(r.total_fee_rate_pct) ? `${r.total_fee_rate_pct.toFixed(2)}%${r.sales_fee_known ? '' : '*'}` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)] whitespace-nowrap">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                      </>
                    ) : isMoneyOnly ? (
                      <>
                        <td className="px-3 py-2 text-right font-semibold text-[var(--accent-ink)]">{fmtPct(r.money_7d_yield_mean, 3)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-primary)]">{fmtPct(r.money_7d_yield_latest, 3)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)] whitespace-nowrap">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">
                          {isValidNum(r.total_fee_rate_pct) ? `${r.total_fee_rate_pct.toFixed(2)}%${r.sales_fee_known ? '' : '*'}` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{isValidNum(r.mgr_tenure_years) ? `${r.mgr_tenure_years.toFixed(1)}年` : '—'}</td>
                        <td className="px-3 py-2 text-right" style={{ color: toneColorVar(valueTone(r.scale_change_yoy)) }}>
                          {fmtPct(r.scale_change_yoy, 1, { signed: true })}
                        </td>
                      </>
                    ) : colPreset === 'returns' ? (
                      <>
                        <td className="px-3 py-2 text-right font-semibold" style={{ color: toneColorVar(valueTone(r.total_return)) }}>
                          {fmtPct(r.total_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right font-medium" style={{ color: toneColorVar(valueTone(r.ann_return)) }}>
                          {fmtPct(r.ann_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)] whitespace-nowrap">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                        <td className="px-3 py-2 text-right" style={{ color: toneColorVar(valueTone(r.alpha)) }}>
                          {fmtPct(r.alpha, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtRatio(r.info_ratio, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.monthly_win_rate, 1)}</td>
                        <td className="px-3 py-2 text-right" style={{ color: isValidNum(r.max_drawdown) && r.max_drawdown < 0 ? 'var(--neg)' : 'var(--ink-faint)' }}>
                          {fmtPct(r.max_drawdown, 2)}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-primary)]">{fmtRatio(r.sharpe, 2)}</td>
                      </>
                    ) : colPreset === 'risk' ? (
                      <>
                        <td className="px-3 py-2 text-right font-semibold" style={{ color: isValidNum(r.max_drawdown) && r.max_drawdown < 0 ? 'var(--neg)' : 'var(--ink-faint)' }}>
                          {fmtPct(r.max_drawdown, 2)}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.volatility, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.downside_vol, 2)}</td>
                        <td className="px-3 py-2 text-right font-semibold text-[var(--ink-primary)]">{fmtRatio(r.sharpe, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtRatio(r.sortino, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtRatio(r.calmar, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtRatio(r.beta, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.tracking_error, 2)}</td>
                      </>
                    ) : colPreset === 'cost' ? (
                      <>
                        <td className="px-3 py-2 text-right font-semibold text-[var(--ink-primary)]">
                          {isValidNum(r.total_fee_rate_pct) ? `${r.total_fee_rate_pct.toFixed(2)}%${r.sales_fee_known ? '' : '*'}` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.top10_holding_ratio, 1)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{isValidNum(r.mgr_tenure_years) ? `${r.mgr_tenure_years.toFixed(1)}年` : '—'}</td>
                        <td className="px-3 py-2 text-right" style={{ color: toneColorVar(valueTone(r.scale_change_qoq)) }}>
                          {fmtPct(r.scale_change_qoq, 1, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right" style={{ color: toneColorVar(valueTone(r.scale_change_yoy)) }}>
                          {fmtPct(r.scale_change_yoy, 1, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold" style={{ color: toneColorVar(valueTone(r.total_return)) }}>
                          {fmtPct(r.total_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)] whitespace-nowrap">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                      </>
                    ) : (
                      <>
                        <td className="px-3 py-2 text-right font-semibold" style={{ color: toneColorVar(valueTone(r.total_return)) }}>
                          {fmtPct(r.total_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right font-medium" style={{ color: toneColorVar(valueTone(r.ann_return)) }}>
                          {fmtPct(r.ann_return, 2, { signed: true })}
                        </td>
                        <td className="px-3 py-2 text-right" style={{ color: isValidNum(r.max_drawdown) && r.max_drawdown < 0 ? 'var(--neg)' : 'var(--ink-faint)' }}>
                          {fmtPct(r.max_drawdown, 2)}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.volatility, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-primary)]">{fmtRatio(r.sharpe, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtRatio(r.calmar, 2)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)] whitespace-nowrap">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">
                          {isValidNum(r.total_fee_rate_pct) ? `${r.total_fee_rate_pct.toFixed(2)}%${r.sales_fee_known ? '' : '*'}` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{fmtPct(r.top10_holding_ratio, 1)}</td>
                        <td className="px-3 py-2 text-right text-[var(--ink-secondary)]">{isValidNum(r.mgr_tenure_years) ? `${r.mgr_tenure_years.toFixed(1)}年` : '—'}</td>
                        <td className="px-3 py-2 text-right" style={{ color: toneColorVar(valueTone(r.scale_change_yoy)) }}>
                          {fmtPct(r.scale_change_yoy, 1, { signed: true })}
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-[var(--border)] px-4 py-2.5 text-[12px] text-[var(--ink-muted)]">
          <span>年费率后带 * 表示未采到销售服务费，暂按管理费+托管费展示 · 规模为全基金合并净资产</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => onPatchFilters({ page: page - 1 })}
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border)] hover:bg-[var(--bg-hover)] disabled:opacity-35"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="tabular-nums">第 <strong className="text-[var(--ink-primary)]">{page}</strong> / {maxPage.toLocaleString('en-US')} 页</span>
            <button
              type="button"
              disabled={page >= maxPage}
              onClick={() => onPatchFilters({ page: page + 1 })}
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border)] hover:bg-[var(--bg-hover)] disabled:opacity-35"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
