import { useMemo } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  GitCompareArrows,
  Maximize2,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Star,
  X,
} from 'lucide-react';
import { apiUrl, buildScreenerQuery } from '../lib/api';
import {
  fmtPct,
  fmtYiCompact,
  isValidNum,
  shortFundType,
  valueTone,
  WIN_SHORT_CN,
} from '../lib/format';
import type { MetaResponse, ScreenerFilters, ScreenerRow, SparklineItem } from '../types';
import { Sparkline } from './Sparkline';

interface FundStreamProps {
  meta: MetaResponse;
  filters: ScreenerFilters;
  activeLens: string;
  rows: ScreenerRow[];
  total: number;
  page: number;
  maxPage: number;
  isMoneyOnly: boolean;
  loading: boolean;
  sparklines: Record<string, SparklineItem>;
  sparkLoading: boolean;
  selectedCode: string;
  compareCodes: string[];
  watchlistCodes: string[];
  watchlistActive: boolean;
  maxCompare: number;
  activeFilterCount: number;
  isCompareMode: boolean;
  onSelectFund: (code: string) => void;
  onToggleCompare: (code: string, name?: string) => void;
  onToggleWatchlistMode: () => void;
  onCompareWatchlist: () => void;
  onPatchFilters: (patch: Partial<ScreenerFilters>, resetLens?: boolean) => void;
  onSelectLens: (lensName: string) => void;
  onOpenFilterDrawer: () => void;
  onExpandTable: () => void;
  onReset: () => void;
}

const COMPACT_LENS_LABEL: Record<string, string> = {
  '非货主力': '非货主力',
  '全部': '全部',
  '百亿大盘': '百亿大盘',
  '场内 ETF/LOF': '场内 ETF',
  '偏股权益': '偏股权益',
  '债券固收': '债券固收',
  '货币现金': '货币现金',
  '低费率 ≤0.5%': '低费率',
  '老牌 ≥5年': '老牌 ≥5年',
};

const QUICK_SORT_OPTIONS = [
  'latest_net_asset',
  'total_return',
  'ann_return',
  'max_drawdown',
  'sharpe',
  'calmar',
  'volatility',
  'peer_percentile',
  'total_fee_rate_pct',
  'money_7d_yield_mean',
  'mgr_tenure_years',
  'scale_change_yoy',
  'found_date',
];

export function FundStream({
  meta,
  filters,
  activeLens,
  rows,
  total,
  page,
  maxPage,
  isMoneyOnly,
  loading,
  sparklines,
  sparkLoading,
  selectedCode,
  compareCodes,
  watchlistCodes,
  watchlistActive,
  maxCompare,
  activeFilterCount,
  isCompareMode,
  onSelectFund,
  onToggleCompare,
  onToggleWatchlistMode,
  onCompareWatchlist,
  onPatchFilters,
  onSelectLens,
  onOpenFilterDrawer,
  onExpandTable,
  onReset,
}: FundStreamProps) {
  const sortLabelMap = useMemo(
    () => Object.fromEntries(meta.sort_fields.map((s) => [s.key, s.label])),
    [meta.sort_fields],
  );
  const sortOpts = useMemo(() => {
    const set = new Set(QUICK_SORT_OPTIONS);
    set.add(filters.sort_by);
    return meta.sort_fields.filter((s) => set.has(s.key));
  }, [meta.sort_fields, filters.sort_by]);

  const winShort = WIN_SHORT_CN[filters.window] ?? filters.window;
  const csvHref = apiUrl(`/api/export/screener.csv?${buildScreenerQuery(filters)}`);
  const hasAnyResettable =
    watchlistActive ||
    activeFilterCount > 0 ||
    filters.search.trim().length > 0 ||
    (activeLens !== '非货主力' && activeLens !== '全部') ||
    filters.main_share_only ||
    filters.include_delisted ||
    !filters.exclude_unreliable;

  // Dynamic sort-aware secondary readout ("所排即所见")
  const getSecondaryReadout = (row: ScreenerRow, isMoney: boolean): { text: string; highlight: boolean } => {
    const sb = filters.sort_by;
    if (sb === 'sharpe') return { text: isValidNum(row.sharpe) ? `夏普 ${row.sharpe.toFixed(2)}` : '夏普 —', highlight: true };
    if (sb === 'sortino') return { text: isValidNum(row.sortino) ? `索提 ${row.sortino.toFixed(2)}` : '索提 —', highlight: true };
    if (sb === 'calmar') return { text: isValidNum(row.calmar) ? `卡玛 ${row.calmar.toFixed(2)}` : '卡玛 —', highlight: true };
    if (sb === 'ann_return') return { text: isValidNum(row.ann_return) ? `年化 ${fmtPct(row.ann_return, 1, { signed: true })}` : '年化 —', highlight: true };
    if (sb === 'volatility') return { text: isValidNum(row.volatility) ? `波动 ${(row.volatility * 100).toFixed(1)}%` : '波动 —', highlight: true };
    if (sb === 'total_fee_rate_pct') {
      return { text: isValidNum(row.total_fee_rate_pct) ? `费率 ${row.total_fee_rate_pct.toFixed(2)}%${row.sales_fee_known ? '' : '*'}` : '费率 —', highlight: true };
    }
    if (sb === 'mgr_tenure_years') return { text: isValidNum(row.mgr_tenure_years) ? `任期 ${row.mgr_tenure_years.toFixed(1)}年` : '任期 —', highlight: true };
    if (sb === 'peer_percentile') return { text: isValidNum(row.peer_percentile) ? `前 ${(row.peer_percentile * 100).toFixed(1)}%` : '排名 —', highlight: true };
    if (sb === 'scale_change_yoy') return { text: isValidNum(row.scale_change_yoy) ? `同比 ${fmtPct(row.scale_change_yoy, 0, { signed: true })}` : '同比 —', highlight: true };
    if (sb === 'scale_change_qoq') return { text: isValidNum(row.scale_change_qoq) ? `环比 ${fmtPct(row.scale_change_qoq, 0, { signed: true })}` : '环比 —', highlight: true };
    if (sb === 'alpha') return { text: isValidNum(row.alpha) ? `α ${fmtPct(row.alpha, 1, { signed: true })}` : 'α —', highlight: true };
    if (sb === 'beta') return { text: isValidNum(row.beta) ? `β ${row.beta.toFixed(2)}` : 'β —', highlight: true };
    if (sb === 'tracking_error') return { text: isValidNum(row.tracking_error) ? `跟误 ${(row.tracking_error * 100).toFixed(1)}%` : '跟误 —', highlight: true };
    if (sb === 'info_ratio') return { text: isValidNum(row.info_ratio) ? `IR ${row.info_ratio.toFixed(2)}` : 'IR —', highlight: true };
    if (sb === 'monthly_win_rate') return { text: isValidNum(row.monthly_win_rate) ? `胜率 ${(row.monthly_win_rate * 100).toFixed(0)}%` : '胜率 —', highlight: true };
    if (sb === 'top10_holding_ratio') return { text: isValidNum(row.top10_holding_ratio) ? `前十 ${(row.top10_holding_ratio * 100).toFixed(1)}%` : '前十 —', highlight: true };
    if (sb === 'found_date') return { text: isValidNum(row.age_years) ? `${row.age_years.toFixed(1)}年` : '—', highlight: true };
    if (isMoney) {
      return {
        text: isValidNum(row.total_fee_rate_pct) ? `费 ${row.total_fee_rate_pct.toFixed(2)}%` : '7日年化',
        highlight: false,
      };
    }
    return {
      text: isValidNum(row.max_drawdown) ? `撤 ${(row.max_drawdown * 100).toFixed(1)}%` : '—',
      highlight: false,
    };
  };

  const activeChips = useMemo(() => {
    const out: { key: string; label: string; clear: () => void }[] = [];
    if (filters.min_scale_yi) out.push({ key: 'min_sc', label: `规模≥${filters.min_scale_yi}亿`, clear: () => onPatchFilters({ min_scale_yi: '', page: 1 }, true) });
    if (filters.max_scale_yi) out.push({ key: 'max_sc', label: `规模≤${filters.max_scale_yi}亿`, clear: () => onPatchFilters({ max_scale_yi: '', page: 1 }, true) });
    if (filters.min_age_years) out.push({ key: 'min_age', label: `成立≥${filters.min_age_years}年`, clear: () => onPatchFilters({ min_age_years: '', page: 1 }, true) });
    if (filters.max_age_years) out.push({ key: 'max_age', label: `成立≤${filters.max_age_years}年`, clear: () => onPatchFilters({ max_age_years: '', page: 1 }, true) });
    if (filters.min_return_pct) out.push({ key: 'min_r', label: `收益≥${filters.min_return_pct}%`, clear: () => onPatchFilters({ min_return_pct: '', page: 1 }, true) });
    if (filters.max_return_pct) out.push({ key: 'max_r', label: `收益≤${filters.max_return_pct}%`, clear: () => onPatchFilters({ max_return_pct: '', page: 1 }, true) });
    if (filters.min_ann_return_pct) out.push({ key: 'min_ann', label: `年化≥${filters.min_ann_return_pct}%`, clear: () => onPatchFilters({ min_ann_return_pct: '', page: 1 }, true) });
    if (filters.max_drawdown_pct) out.push({ key: 'max_dd', label: `回撤≤${filters.max_drawdown_pct}%`, clear: () => onPatchFilters({ max_drawdown_pct: '', page: 1 }, true) });
    if (filters.min_sharpe) out.push({ key: 'min_sh', label: `夏普≥${filters.min_sharpe}`, clear: () => onPatchFilters({ min_sharpe: '', page: 1 }, true) });
    if (filters.max_fee_pct) out.push({ key: 'max_fee', label: `费率≤${filters.max_fee_pct}%`, clear: () => onPatchFilters({ max_fee_pct: '', page: 1 }, true) });
    if (filters.min_mgr_tenure) out.push({ key: 'min_mgr', label: `任期≥${filters.min_mgr_tenure}年`, clear: () => onPatchFilters({ min_mgr_tenure: '', page: 1 }, true) });
    if (filters.max_peer_pct) out.push({ key: 'max_peer', label: `排名前${filters.max_peer_pct}%`, clear: () => onPatchFilters({ max_peer_pct: '', page: 1 }, true) });
    if (filters.include_delisted) out.push({ key: 'delist', label: '含已清盘', clear: () => onPatchFilters({ include_delisted: false, page: 1 }) });
    if (filters.only_complete) out.push({ key: 'comp', label: '仅完整窗口', clear: () => onPatchFilters({ only_complete: false, page: 1 }) });
    return out;
  }, [filters, onPatchFilters]);

  return (
    <section
      aria-label="基金筛选列表"
      className="flex h-full min-h-0 flex-col bg-[var(--bg-surface)]"
    >
      {/* Top Filter Controls — serene, compact, whisper-clean */}
      <div className="shrink-0 space-y-2.5 border-b border-[var(--border)] px-3.5 pt-3 pb-2.5">
        {/* Line 1: Search + Filter Drawer + Wide Table */}
        <div className="flex items-center gap-1.5">
          <div className="flex flex-1 items-center gap-2 rounded-[10px] border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-2.5 py-1.5 transition-colors focus-within:border-[var(--accent)] focus-within:bg-[var(--bg-surface)]">
            <Search className="h-3.5 w-3.5 shrink-0 text-[var(--ink-faint)]" />
            <input
              type="text"
              value={filters.search}
              onChange={(e) => onPatchFilters({ search: e.target.value, page: 1 })}
              placeholder="筛选代码 / 简称 / 公司…"
              className="w-full min-w-0 bg-transparent text-[12.5px] text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] focus:outline-none"
            />
            {filters.search && (
              <button
                type="button"
                onClick={() => onPatchFilters({ search: '', page: 1 })}
                className="text-[var(--ink-faint)] hover:text-[var(--ink-primary)]"
                aria-label="清空列表搜索"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={onOpenFilterDrawer}
            className={`flex shrink-0 items-center gap-1 rounded-[10px] border px-2.5 py-1.5 text-[12px] font-medium transition-colors ${
              activeFilterCount > 0
                ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
            }`}
            title="展开全部 15+ 确定性指标、类型、规模、年限与快照日筛选"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>筛选</span>
            {activeFilterCount > 0 && (
              <span className="ml-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[10px] font-bold tabular-nums text-white">
                {activeFilterCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={onExpandTable}
            className="flex h-[32px] w-[32px] shrink-0 items-center justify-center rounded-[10px] border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            title="展开 19 列机构级全宽筛选表"
            aria-label="展开全表"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Line 2: Watchlist + All 8 Objective Quick-Lens Pills wrapped cleanly (zero clipping!) */}
        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={onToggleWatchlistMode}
            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-[3px] text-[11px] font-semibold transition-all whitespace-nowrap ${
              watchlistActive
                ? 'bg-amber-600 text-white dark:bg-amber-400 dark:text-slate-950 shadow-[var(--shadow-xs)]'
                : 'bg-[var(--warn-soft)] text-[var(--warn)] hover:brightness-95'
            }`}
            title="本地自选观察池（浏览器持久化，不写数据库）"
          >
            <Star className={`h-2.5 w-2.5 ${watchlistActive || watchlistCodes.length > 0 ? 'fill-current' : ''}`} />
            <span>自选{watchlistCodes.length > 0 ? ` (${watchlistCodes.length})` : ''}</span>
          </button>
          {meta.quick_lenses.map((lens) => {
            const on = !watchlistActive && activeLens === lens.name;
            return (
              <button
                key={lens.name}
                type="button"
                onClick={() => onSelectLens(lens.name)}
                className={`rounded-full px-2.5 py-[3px] text-[11px] font-medium transition-all whitespace-nowrap ${
                  on
                    ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)] shadow-[var(--shadow-xs)]'
                    : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)]'
                }`}
                title={`客观筛选快捷视图：${lens.name}`}
              >
                {COMPACT_LENS_LABEL[lens.name] ?? lens.name}
              </button>
            );
          })}
        </div>

        {/* Active Filter Chips (only visible when numeric/scope Drawer filters are active!) */}
        {!watchlistActive && activeChips.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            {activeChips.map((ch) => (
              <button
                key={ch.key}
                type="button"
                onClick={ch.clear}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)]/75 px-1.5 py-[1px] text-[10px] font-semibold text-[var(--accent-ink)] hover:bg-[var(--pos-soft)] hover:border-[var(--pos-border)] hover:text-[var(--pos)]"
                title="点击移除该筛选条件"
              >
                <span>{ch.label}</span>
                <X className="h-2.5 w-2.5" />
              </button>
            ))}
          </div>
        )}

        {/* Line 3: Compact metadata + Window + Sort + Dir + Main-share */}
        <div className="flex items-center justify-between gap-2 pt-0.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="text-[11.5px] font-semibold tabular-nums text-[var(--ink-primary)] whitespace-nowrap">
              {total.toLocaleString('en-US')} 只
            </span>
            {watchlistActive && watchlistCodes.length >= 2 && (
              <button
                type="button"
                onClick={onCompareWatchlist}
                className="inline-flex items-center gap-1 rounded-md bg-[var(--accent)] px-1.5 py-0.5 text-[10px] font-semibold text-white hover:bg-[var(--accent-hover)] whitespace-nowrap"
                title={`一键将自选池前 ${Math.min(maxCompare, watchlistCodes.length)} 只装入同屏对比`}
              >
                <GitCompareArrows className="h-2.5 w-2.5" />
                <span>对比自选</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => onPatchFilters({ main_share_only: !filters.main_share_only, page: 1 })}
              className={`rounded-md px-1.5 py-0.5 text-[10.5px] font-medium transition-colors whitespace-nowrap ${
                filters.main_share_only
                  ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                  : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
              }`}
              title="去重 C/E/I/Y 子份额（main_code = ts_code）"
            >
              仅主份额
            </button>
            {hasAnyResettable && (
              <button
                type="button"
                onClick={onReset}
                className="flex items-center gap-0.5 rounded-md px-1 py-0.5 text-[10.5px] text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--pos)]"
                title="重置全部筛选与排序"
              >
                <RotateCcw className="h-2.5 w-2.5" />
                <span>重置</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <select
              value={filters.window}
              onChange={(e) => onPatchFilters({ window: e.target.value, page: 1 })}
              aria-label="统计窗口"
              className="rounded-lg border border-transparent bg-[var(--bg-subtle)]/80 px-1.5 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border)] focus:border-[var(--accent)] focus:outline-none"
            >
              {Object.entries(meta.window_labels).map(([k, lbl]) => (
                <option key={k} value={k}>{lbl}</option>
              ))}
            </select>

            <select
              value={filters.sort_by}
              onChange={(e) => {
                const sb = e.target.value;
                const defaultAsc = ['peer_percentile', 'total_fee_rate_pct', 'volatility', 'tracking_error', 'ts_code'].includes(sb);
                onPatchFilters({ sort_by: sb, sort_dir: defaultAsc ? 'asc' : 'desc', page: 1 });
              }}
              aria-label="排序字段"
              className="max-w-[110px] truncate rounded-lg border border-transparent bg-[var(--bg-subtle)]/80 px-1.5 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border)] focus:border-[var(--accent)] focus:outline-none"
              title={`排序：${sortLabelMap[filters.sort_by] ?? filters.sort_by}`}
            >
              {sortOpts.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label.replace('（合并）', '').replace('（年化）', '')}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => onPatchFilters({ sort_dir: filters.sort_dir === 'desc' ? 'asc' : 'desc', page: 1 })}
              className="flex h-6 w-6 items-center justify-center rounded-lg bg-[var(--bg-subtle)]/80 text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)]"
              title={filters.sort_dir === 'desc' ? '当前降序，点击切升序' : '当前升序，点击切降序'}
              aria-label="切换升降序"
            >
              {filters.sort_dir === 'desc' ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />}
            </button>
          </div>
        </div>
      </div>

      {/* Subtle column labels + Compare-mode helper */}
      <div className="flex shrink-0 items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-subtle)]/35 px-3.5 py-1.5 text-[10.5px] font-medium text-[var(--ink-faint)]">
        <span>{isCompareMode ? '点行看详情 · 点 + 实时叠加对比' : '基金 · 代码 / 规模'}</span>
        <div className="flex items-center gap-3 pr-7">
          <span className="hidden sm:inline w-[58px] text-center">近1年</span>
          <span className="w-[74px] text-right">{isMoneyOnly ? '7日年化' : `${winShort}收益`}</span>
        </div>
      </div>

      {/* Scrollable tactile fund list */}
      <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-subtle)]">
        {loading && rows.length === 0 ? (
          <div className="space-y-1 p-2">
            {Array.from({ length: 12 }).map((_, i) => (
              <div key={i} className="flex items-center justify-between gap-3 rounded-xl px-2.5 py-3">
                <div className="space-y-1.5 flex-1">
                  <div className="skeleton h-3.5 w-36" />
                  <div className="skeleton h-2.5 w-24" />
                </div>
                <div className="skeleton h-5 w-14" />
                <div className="space-y-1 text-right">
                  <div className="skeleton h-4 w-16 ml-auto" />
                  <div className="skeleton h-2.5 w-12 ml-auto" />
                </div>
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
            {watchlistActive && watchlistCodes.length === 0 ? (
              <>
                <Star className="h-6 w-6 text-[var(--warn)] opacity-75" />
                <p className="mt-2 text-[13px] font-semibold text-[var(--ink-secondary)]">我的自选观察池为空</p>
                <p className="mt-1 text-[11.5px] text-[var(--ink-muted)]">
                  在右侧详情页点击 <strong>☆ 自选</strong>（或按键盘 <kbd className="font-mono">S</kbd>），即可收藏长期跟踪的基金
                </p>
                <button
                  type="button"
                  onClick={onReset}
                  className="mt-3 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                >
                  返回全部基金
                </button>
              </>
            ) : (
              <>
                <p className="text-[13px] font-medium text-[var(--ink-secondary)]">未命中任何基金</p>
                <p className="mt-1 text-[11.5px] text-[var(--ink-muted)]">尝试放宽筛选阈值或重置全部条件</p>
                <button
                  type="button"
                  onClick={onReset}
                  className="mt-3 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                >
                  重置筛选
                </button>
              </>
            )}
          </div>
        ) : (
          <div className={loading ? 'opacity-65 transition-opacity' : 'transition-opacity'}>
            {rows.map((row) => {
              const isSelected = !isCompareMode && row.ts_code === selectedCode;
              const inCompare = compareCodes.includes(row.ts_code);
              const inWatch = watchlistCodes.includes(row.ts_code);
              const cmpFull = compareCodes.length >= maxCompare && !inCompare;
              const isMoney = Boolean(row.is_money_like || row.is_money_fund);
              const isDelisted = row.status === 'D';
              const isUnrel = Boolean(row.is_adj_unreliable);
              const sp = sparklines[row.ts_code];

              const retVal = row.total_return;
              const tone = isMoney ? 'accent' : valueTone(retVal);
              const badgeStyle = isMoney
                ? isValidNum(row.money_7d_yield_mean)
                  ? { color: 'var(--accent-ink)', background: 'var(--accent-soft)' }
                  : { color: 'var(--ink-faint)', background: 'transparent' }
                : tone === 'pos'
                  ? { color: 'var(--pos)', background: 'var(--pos-soft)' }
                  : tone === 'neg'
                    ? { color: 'var(--neg)', background: 'var(--neg-soft)' }
                    : { color: 'var(--ink-faint)', background: 'transparent' };

              const primaryMetric = isMoney
                ? fmtPct(row.money_7d_yield_mean, 3)
                : fmtPct(retVal, 2, { signed: true });

              const sec = getSecondaryReadout(row, isMoney);

              return (
                <div
                  key={row.ts_code}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectFund(row.ts_code)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectFund(row.ts_code);
                    }
                  }}
                  className={`group relative flex cursor-pointer items-center gap-2 px-3.5 py-2.5 transition-colors border-b border-[var(--border-subtle)] last:border-b-0 ${
                    isSelected
                      ? 'bg-[var(--bg-active)]'
                      : 'hover:bg-[var(--bg-hover)]'
                  }`}
                >
                  {/* Crisp active cobalt rail */}
                  <span
                    className={`absolute inset-y-1.5 left-0 w-[3px] rounded-r-full transition-opacity ${
                      isSelected ? 'bg-[var(--accent)] opacity-100' : 'opacity-0'
                    }`}
                  />

                  {/* Two-line editorial identity */}
                  <div className="min-w-0 flex-1 pr-1">
                    <div className="flex items-center gap-1.5">
                      <span
                        className={`truncate text-[12.75px] leading-snug ${
                          isSelected ? 'font-bold text-[var(--ink-primary)]' : 'font-semibold text-[var(--ink-primary)]'
                        }`}
                        title={row.name || row.ts_code}
                      >
                        {row.name || row.ts_code}
                      </span>
                      {inWatch && (
                        <Star className="h-3 w-3 shrink-0 fill-[var(--warn)] text-[var(--warn)]" aria-label="已在自选" />
                      )}
                      {row.market === 'E' && (
                        <span className="shrink-0 rounded bg-[var(--accent-soft)] px-1 py-[1px] text-[9.5px] font-semibold text-[var(--accent-ink)]">
                          场内
                        </span>
                      )}
                      {isDelisted && (
                        <span className="shrink-0 rounded bg-[var(--pos-soft)] px-1 py-[1px] text-[9.5px] font-medium text-[var(--pos)]">
                          清盘
                        </span>
                      )}
                      {isUnrel && (
                        <span className="shrink-0 rounded bg-[var(--warn-soft)] px-1 py-[1px] text-[9.5px] font-medium text-[var(--warn)]">
                          隔离
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10.75px] text-[var(--ink-muted)] truncate">
                      <span className="font-mono-num shrink-0">{row.ts_code}</span>
                      <span className="text-[var(--ink-faint)]">·</span>
                      <span className="truncate">{shortFundType(row.fund_type)}</span>
                      {isValidNum(row.latest_net_asset) && (
                        <>
                          <span className="text-[var(--ink-faint)]">·</span>
                          <span className="tabular-nums shrink-0">{fmtYiCompact(row.latest_net_asset)}</span>
                        </>
                      )}
                      {row.market === 'E' && !isMoney && isValidNum(row.etf_premium_rate) && Math.abs(row.etf_premium_rate) < 2 && (
                        <>
                          <span className="text-[var(--ink-faint)]">·</span>
                          <span
                            className="tabular-nums shrink-0 font-semibold"
                            style={{
                              color:
                                row.etf_premium_rate > 0.001
                                  ? 'var(--pos)'
                                  : row.etf_premium_rate < -0.001
                                    ? 'var(--neg)'
                                    : 'var(--ink-muted)',
                            }}
                            title={`最新场内折溢价率（${row.etf_trade_date ?? ''}）`}
                          >
                            {row.etf_premium_rate >= 0 ? '溢' : '折'}
                            {Math.abs(row.etf_premium_rate * 100).toFixed(2)}%
                          </span>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Inline real 1Y SVG Sparkline */}
                  <div className="hidden sm:flex shrink-0 items-center justify-center w-[58px]">
                    <Sparkline data={sp} loading={sparkLoading} width={56} height={22} />
                  </div>

                  {/* Return capsule + secondary risk/fee */}
                  <div className="w-[74px] shrink-0 text-right tabular-nums">
                    <div
                      className="inline-block rounded-md px-1.5 py-[2px] text-[12px] font-semibold leading-tight"
                      style={badgeStyle}
                    >
                      {primaryMetric}
                    </div>
                    <div
                      className={`mt-0.5 text-[10px] leading-tight ${
                        sec.highlight ? 'font-semibold text-[var(--accent-ink)]' : 'text-[var(--ink-muted)]'
                      }`}
                    >
                      {sec.text}
                    </div>
                  </div>

                  {/* 1-Click Inline Compare Pin Button */}
                  <button
                    type="button"
                    disabled={cmpFull}
                    onClick={(e) => {
                      e.stopPropagation();
                      onToggleCompare(row.ts_code, row.name);
                    }}
                    title={
                      inCompare
                        ? `移出对比栏：${row.ts_code}`
                        : cmpFull
                          ? `对比栏已满 ${maxCompare} 只`
                          : `加入对比栏：${row.ts_code}`
                    }
                    aria-label={inCompare ? `移出对比 ${row.ts_code}` : `加入对比 ${row.ts_code}`}
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border transition-all disabled:opacity-30 ${
                      inCompare
                        ? 'border-[var(--accent)] bg-[var(--accent)] text-white shadow-xs'
                        : isCompareMode
                          ? 'border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]'
                          : 'border-transparent text-[var(--ink-faint)] opacity-55 group-hover:opacity-100 group-hover:border-[var(--border-strong)] group-hover:bg-[var(--bg-surface)] hover:!border-[var(--accent)] hover:!text-[var(--accent)]'
                    }`}
                  >
                    {inCompare ? <Check className="h-3 w-3 stroke-[2.5]" /> : <Plus className="h-3.5 w-3.5" />}
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Compact Pagination Footer */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-t border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-[11px] text-[var(--ink-muted)]">
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => onPatchFilters({ page: page - 1 })}
            className="flex h-6.5 w-6.5 items-center justify-center rounded-lg border border-[var(--border)] text-[var(--ink-secondary)] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
            aria-label="上一页"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="px-1.5 tabular-nums">
            <strong className="font-semibold text-[var(--ink-primary)]">{page}</strong> / {maxPage.toLocaleString('en-US')}
          </span>
          <button
            type="button"
            disabled={page >= maxPage}
            onClick={() => onPatchFilters({ page: page + 1 })}
            className="flex h-6.5 w-6.5 items-center justify-center rounded-lg border border-[var(--border)] text-[var(--ink-secondary)] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-35"
            aria-label="下一页"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          <select
            value={filters.page_size}
            onChange={(e) => onPatchFilters({ page_size: Number(e.target.value), page: 1 })}
            aria-label="每页条数"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[11px] tabular-nums text-[var(--ink-secondary)] focus:outline-none"
          >
            {[50, 100, 200].map((n) => (
              <option key={n} value={n}>{n} 条</option>
            ))}
          </select>
          <a
            href={csvHref}
            download
            className="flex h-6.5 items-center gap-1 rounded-lg border border-[var(--border)] px-2 text-[11px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            title="导出当前页完整 21 列 CSV"
          >
            <Download className="h-3 w-3" />
            <span>CSV</span>
          </a>
        </div>
      </div>
    </section>
  );
}
