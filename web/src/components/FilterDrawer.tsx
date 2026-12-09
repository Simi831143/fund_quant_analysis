import { RotateCcw, SlidersHorizontal, X } from 'lucide-react';
import type { MetaResponse, ScreenerFilters } from '../types';

interface FilterDrawerProps {
  open: boolean;
  onClose: () => void;
  meta: MetaResponse;
  filters: ScreenerFilters;
  total: number;
  activeCount: number;
  onPatch: (patch: Partial<ScreenerFilters>, resetLens?: boolean) => void;
  onReset: () => void;
}

function NumField({
  label,
  value,
  placeholder = '不限',
  onChange,
}: {
  label: string;
  value: string;
  placeholder?: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium text-[var(--ink-secondary)]">{label}</span>
      <input
        type="text"
        inputMode="decimal"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12.5px] tabular-nums text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] transition-colors hover:border-[var(--border-strong)] focus:border-[var(--accent)] focus:outline-none"
      />
    </label>
  );
}

export function FilterDrawer({
  open,
  onClose,
  meta,
  filters,
  total,
  activeCount,
  onPatch,
  onReset,
}: FilterDrawerProps) {
  if (!open) return null;

  const toggleArr = (cur: string[], val: string) =>
    cur.includes(val) ? cur.filter((x) => x !== val) : [...cur, val];

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/30 backdrop-blur-[2px] anim-fade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="精细筛选条件"
        className="flex h-full w-full max-w-[440px] flex-col border-l border-[var(--border)] bg-[var(--bg-surface)] anim-drawer"
        style={{ boxShadow: 'var(--shadow-modal)' }}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
              <SlidersHorizontal className="h-4 w-4" />
            </span>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-[14.5px] font-bold text-[var(--ink-primary)]">精细筛选</h2>
                {activeCount > 0 && (
                  <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-white">
                    {activeCount}
                  </span>
                )}
              </div>
              <p className="text-[11px] text-[var(--ink-muted)]">全部为纯客观确定性阈值过滤（无主观打分）</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]"
            aria-label="关闭筛选"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
          {/* Snapshot & full 10 windows */}
          <section className="space-y-2.5">
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              快照与统计窗口
            </div>
            <div className="grid grid-cols-2 gap-3">
              <label className="block space-y-1">
                <span className="text-[11px] font-medium text-[var(--ink-secondary)]">指标快照日</span>
                <select
                  value={filters.snapshot_date}
                  onChange={(e) => onPatch({ snapshot_date: e.target.value, page: 1 })}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12.5px] tabular-nums text-[var(--ink-primary)] focus:border-[var(--accent)] focus:outline-none"
                >
                  {meta.snapshot_dates.map((d) => (
                    <option key={d} value={d}>{d}</option>
                  ))}
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] font-medium text-[var(--ink-secondary)]">全部 10 窗口（含 1w/2y）</span>
                <select
                  value={filters.window}
                  onChange={(e) => onPatch({ window: e.target.value, page: 1 })}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12.5px] text-[var(--ink-primary)] focus:border-[var(--accent)] focus:outline-none"
                >
                  {Object.entries(meta.window_labels).map(([k, lbl]) => (
                    <option key={k} value={k}>{lbl} ({k})</option>
                  ))}
                </select>
              </label>
            </div>
          </section>

          {/* Fund types */}
          <section className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">基金类型</span>
              {filters.fund_types.length > 0 && (
                <button
                  type="button"
                  onClick={() => onPatch({ fund_types: [], page: 1 }, true)}
                  className="text-[11px] text-[var(--accent)] hover:underline"
                >
                  清除
                </button>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {meta.fund_types.map((ft) => {
                const on = filters.fund_types.includes(ft);
                return (
                  <button
                    key={ft}
                    type="button"
                    onClick={() => onPatch({ fund_types: toggleArr(filters.fund_types, ft), page: 1 }, true)}
                    className={`rounded-lg border px-2.5 py-1 text-[12px] font-medium transition-all ${
                      on
                        ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                        : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]'
                    }`}
                  >
                    {ft}
                  </button>
                );
              })}
            </div>
          </section>

          {/* Markets */}
          <section className="space-y-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">交易市场</span>
            <div className="grid grid-cols-2 gap-2">
              {([['O', '场外基金 (O)'], ['E', '场内 ETF/LOF/REITs (E)']] as const).map(([code, lbl]) => {
                const on = filters.markets.includes(code);
                return (
                  <button
                    key={code}
                    type="button"
                    onClick={() => onPatch({ markets: toggleArr(filters.markets, code), page: 1 }, true)}
                    className={`rounded-lg border px-3 py-2 text-[12px] font-medium text-left transition-all ${
                      on
                        ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                        : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]'
                    }`}
                  >
                    {lbl}
                  </button>
                );
              })}
            </div>
          </section>

          {/* Scope checkboxes */}
          <section className="space-y-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">范围与数据口径</span>
            <div className="grid grid-cols-1 gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/45 p-3">
              {[
                { key: 'main_share_only' as const, label: '仅主份额（去重 C/E/I/Y 子份额）', desc: '按 main_code = ts_code 去重' },
                { key: 'include_delisted' as const, label: '包含已清盘基金（status = D）', desc: '默认隐藏；回测/防幸存者偏差可勾选' },
                { key: 'only_complete' as const, label: '仅完整窗口基金', desc: '过滤成立未满所选窗口期的基金' },
                { key: 'exclude_unreliable' as const, label: '排除复权不可靠（adj_unreliable）', desc: '隐藏 M2 隔离的 434 只存续异常基金' },
                { key: 'include_unknown_status' as const, label: '包含状态为空基金', desc: '显示 Tushare status IS NULL 记录' },
              ].map((item) => (
                <label key={item.key} className="flex cursor-pointer items-start gap-2.5 py-0.5">
                  <input
                    type="checkbox"
                    checked={filters[item.key]}
                    onChange={(e) => onPatch({ [item.key]: e.target.checked, page: 1 })}
                    className="mt-0.5 h-3.5 w-3.5 rounded accent-[var(--accent)]"
                  />
                  <div className="leading-tight">
                    <div className="text-[12px] font-medium text-[var(--ink-primary)]">{item.label}</div>
                    <div className="mt-0.5 text-[10.5px] text-[var(--ink-muted)]">{item.desc}</div>
                  </div>
                </label>
              ))}
            </div>
          </section>

          {/* Scale & Age */}
          <section className="space-y-2.5">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">规模与成立年限</span>
            <div className="grid grid-cols-2 gap-3">
              <NumField label="最小合并规模 (亿元)" value={filters.min_scale_yi} onChange={(v) => onPatch({ min_scale_yi: v, page: 1 }, true)} placeholder="如 10" />
              <NumField label="最大合并规模 (亿元)" value={filters.max_scale_yi} onChange={(v) => onPatch({ max_scale_yi: v, page: 1 }, true)} />
              <NumField label="最短成立年限 (年)" value={filters.min_age_years} onChange={(v) => onPatch({ min_age_years: v, page: 1 }, true)} placeholder="如 3" />
              <NumField label="最长成立年限 (年)" value={filters.max_age_years} onChange={(v) => onPatch({ max_age_years: v, page: 1 }, true)} />
            </div>
          </section>

          {/* Return / Risk / Fee */}
          <section className="space-y-2.5">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              收益、风险与费率（当前窗口 {meta.window_labels[filters.window] ?? filters.window}）
            </span>
            <div className="grid grid-cols-2 gap-3">
              <NumField label="区间收益 ≥ (%)" value={filters.min_return_pct} onChange={(v) => onPatch({ min_return_pct: v, page: 1 }, true)} placeholder="如 10" />
              <NumField label="区间收益 ≤ (%)" value={filters.max_return_pct} onChange={(v) => onPatch({ max_return_pct: v, page: 1 }, true)} />
              <NumField label="年化收益 ≥ (%)" value={filters.min_ann_return_pct} onChange={(v) => onPatch({ min_ann_return_pct: v, page: 1 }, true)} placeholder="如 8" />
              <NumField label="最大回撤幅度 ≤ (%)" value={filters.max_drawdown_pct} onChange={(v) => onPatch({ max_drawdown_pct: v, page: 1 }, true)} placeholder="20 表示 ≥ -20%" />
              <NumField label="夏普比率 ≥" value={filters.min_sharpe} onChange={(v) => onPatch({ min_sharpe: v, page: 1 }, true)} placeholder="如 0.5" />
              <NumField label="综合年费率 ≤ (%)" value={filters.max_fee_pct} onChange={(v) => onPatch({ max_fee_pct: v, page: 1 }, true)} placeholder="如 0.6" />
              <NumField label="现任经理任期 ≥ (年)" value={filters.min_mgr_tenure} onChange={(v) => onPatch({ min_mgr_tenure: v, page: 1 }, true)} placeholder="如 3" />
              <NumField label="同类排名前 ≤ (%)" value={filters.max_peer_pct} onChange={(v) => onPatch({ max_peer_pct: v, page: 1 }, true)} placeholder="25 表示前25%" />
            </div>
          </section>
        </div>

        {/* Footer CTA */}
        <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] bg-[var(--bg-subtle)]/50 px-5 py-3.5">
          <button
            type="button"
            onClick={onReset}
            className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3.5 py-2 text-[12.5px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>重置全部</span>
          </button>
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-xl bg-[var(--brand-bg)] px-4 py-2 text-[12.5px] font-semibold tabular-nums text-[var(--brand-ink)] transition-colors hover:bg-[var(--brand-bg-hover)]"
          >
            查看 {total.toLocaleString('en-US')} 只命中基金
          </button>
        </div>
      </aside>
    </div>
  );
}
