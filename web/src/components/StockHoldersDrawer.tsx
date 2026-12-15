import { useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, BarChart3, Check, Layers, Plus, X } from 'lucide-react';
import { api } from '../lib/api';
import { fmtPct, fmtYiCompact, isValidNum, shortFundType, toneColorVar, valueTone } from '../lib/format';
import type { StockHoldersResponse } from '../types';

interface StockHoldersDrawerProps {
  open: boolean;
  symbol: string | null;
  stockName: string | null;
  snapshotDate: string;
  currentFundCode: string;
  compareCodes: string[];
  maxCompare: number;
  onClose: () => void;
  onSelectFund: (code: string) => void;
  onToggleCompare: (code: string, name?: string) => void;
}

type SortKey = 'ratio' | 'mkv' | 'ret_1y';

export function StockHoldersDrawer({
  open,
  symbol,
  stockName,
  snapshotDate,
  currentFundCode,
  compareCodes,
  maxCompare,
  onClose,
  onSelectFund,
  onToggleCompare,
}: StockHoldersDrawerProps) {
  const [data, setData] = useState<StockHoldersResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [sortBy, setSortBy] = useState<SortKey>('ratio');

  useEffect(() => {
    if (!open || !symbol) return;
    const ctrl = new AbortController();
    setLoading(true);
    setErr(null);
    setSortBy('ratio');
    api
      .stockHolders({ symbol, snapshotDate: snapshotDate || undefined, limit: 80 }, ctrl.signal)
      .then((res) => setData(res))
      .catch((e) => {
        if (!ctrl.signal.aborted) setErr((e as Error).message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [open, symbol, snapshotDate]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const sortedItems = useMemo(() => {
    const list = [...(data?.items ?? [])];
    if (sortBy === 'mkv') {
      list.sort((a, b) => (b.mkv_wan ?? -1) - (a.mkv_wan ?? -1));
    } else if (sortBy === 'ret_1y') {
      list.sort((a, b) => (b.ret_1y ?? -999) - (a.ret_1y ?? -999));
    } else {
      list.sort((a, b) => (b.ratio_pct ?? -1) - (a.ratio_pct ?? -1) || (b.mkv_wan ?? -1) - (a.mkv_wan ?? -1));
    }
    return list;
  }, [data?.items, sortBy]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="重仓股反查基金">
      <div
        className="fixed inset-0 bg-slate-950/45 backdrop-blur-[3px] anim-fade"
        onClick={onClose}
      />

      <aside className="anim-drawer relative z-10 flex h-full w-full max-w-[660px] flex-col border-l border-[var(--border)] bg-[var(--bg-surface)] shadow-[var(--shadow-modal)]">
        {/* Header */}
        <div className="shrink-0 border-b border-[var(--border)] px-6 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-3 min-w-0">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
                <Layers className="h-4.5 w-4.5" />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[18.5px] font-extrabold tracking-[-0.025em] text-[var(--ink-primary)] truncate">
                    {(data?.stock_name && data.stock_name.toLowerCase() !== 'nan' ? data.stock_name : null) || stockName || symbol}
                  </h2>
                  <span className="rounded-md bg-[var(--brand-bg)] px-2 py-0.5 font-mono-num text-[11px] font-bold text-[var(--brand-ink)]">
                    {data?.symbol || symbol}
                  </span>
                  {data?.report_date && (
                    <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                      {data.report_date} 季报
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-[11.5px] text-[var(--ink-muted)]">
                  按最新定期报告前十大重仓反查存续主份额基金（已剔除 ETF 联接穿透重复）
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--ink-muted)] transition-colors hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]"
              aria-label="关闭重仓股反查"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
          {loading && !data ? (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-2.5">
                <div className="skeleton h-16 rounded-xl" />
                <div className="skeleton h-16 rounded-xl" />
              </div>
              <div className="skeleton h-64 rounded-xl" />
            </div>
          ) : err ? (
            <div className="rounded-xl border border-[var(--pos-border)] bg-[var(--pos-soft)] px-4 py-3 text-[12.5px] text-[var(--pos)]">
              加载重仓基金失败：{err}
            </div>
          ) : data ? (
            <>
              {/* 2 Summary Stat Tiles */}
              <div className="grid grid-cols-2 gap-2.5">
                <div className="kpi-bento rounded-xl px-3.5 py-2.5">
                  <div className="text-[10.5px] font-medium text-[var(--ink-muted)]">重仓持有基金（去重主份额）</div>
                  <div className="mt-1 text-[20px] font-extrabold tabular-nums text-[var(--ink-primary)]">
                    {data.holder_count.toLocaleString('en-US')} <span className="text-[12px] font-semibold text-[var(--ink-muted)]">只</span>
                  </div>
                </div>
                <div className="kpi-bento rounded-xl px-3.5 py-2.5">
                  <div className="text-[10.5px] font-medium text-[var(--ink-muted)]">前十大重仓合计市值</div>
                  <div className="mt-1 text-[20px] font-extrabold tabular-nums text-[var(--accent-ink)]">
                    {data.total_mkv_yi.toLocaleString('en-US', { maximumFractionDigits: 1 })} <span className="text-[12px] font-semibold text-[var(--ink-muted)]">亿元</span>
                  </div>
                </div>
              </div>

              {/* Sort Controls */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1 rounded-xl bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)]">
                  {([
                    ['ratio', '按持仓占比'],
                    ['mkv', '按持仓市值'],
                    ['ret_1y', '按近1年收益'],
                  ] as const).map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setSortBy(k)}
                      className={`rounded-lg px-2.5 py-1 text-[11.5px] font-semibold transition-all ${
                        sortBy === k
                          ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                          : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--ink-muted)]">
                  <BarChart3 className="h-3 w-3" />
                  <span>展示前 {sortedItems.length} 只 · 点基金跳详情 · 点 + 加对比</span>
                </span>
              </div>

              {/* Holders Table */}
              {sortedItems.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[var(--border-strong)] py-12 text-center text-[12.5px] text-[var(--ink-muted)]">
                  {data.report_date} 季报前十大持仓中暂无存续基金重仓该股票
                </div>
              ) : (
                <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
                  <table className="w-full text-[11.5px] tabular-nums">
                    <thead className="bg-[var(--bg-subtle)] text-[10.5px] text-[var(--ink-muted)]">
                      <tr>
                        <th className="px-3 py-2 text-left font-semibold">基金</th>
                        <th className="px-2.5 py-2 text-right font-semibold">占净值比</th>
                        <th className="px-2.5 py-2 text-right font-semibold">持仓市值</th>
                        <th className="px-2.5 py-2 text-right font-semibold">近1年 / 回撤</th>
                        <th className="w-10 px-2 py-2 text-center font-semibold">对比</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {sortedItems.map((it) => {
                        const isSelf = it.ts_code === currentFundCode;
                        const inCmp = compareCodes.includes(it.ts_code);
                        const cmpFull = compareCodes.length >= maxCompare && !inCmp;
                        return (
                          <tr
                            key={it.ts_code}
                            className={`transition-colors ${
                              isSelf ? 'bg-[var(--accent-soft)]/50' : 'hover:bg-[var(--bg-hover)]'
                            }`}
                          >
                            <td className="px-3 py-2.5 max-w-[235px]">
                              <button
                                type="button"
                                onClick={() => {
                                  onSelectFund(it.ts_code);
                                  onClose();
                                }}
                                className="group text-left block w-full"
                              >
                                <div className="flex items-center gap-1">
                                  <span className="truncate font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent)]">
                                    {it.fund_name}
                                  </span>
                                  {isSelf && (
                                    <span className="shrink-0 rounded bg-[var(--accent)] px-1 py-[0.5px] text-[9px] font-bold text-white">
                                      当前
                                    </span>
                                  )}
                                  <ArrowUpRight className="h-3 w-3 shrink-0 text-[var(--ink-faint)] opacity-0 transition-opacity group-hover:opacity-100 group-hover:text-[var(--accent)]" />
                                </div>
                                <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[var(--ink-muted)]">
                                  <span className="font-mono-num">{it.ts_code}</span>
                                  <span>·</span>
                                  <span>{shortFundType(it.fund_type)}</span>
                                  {isValidNum(it.latest_net_asset) && (
                                    <>
                                      <span>·</span>
                                      <span>{fmtYiCompact(it.latest_net_asset)}</span>
                                    </>
                                  )}
                                  {it.rank_in_fund != null && (
                                    <>
                                      <span>·</span>
                                      <span>第{it.rank_in_fund}重仓</span>
                                    </>
                                  )}
                                </div>
                              </button>
                            </td>
                            <td className="px-2.5 py-2.5 text-right whitespace-nowrap">
                              {isValidNum(it.ratio_pct) ? (
                                <span className="rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 font-bold text-[var(--accent-ink)]">
                                  {it.ratio_pct.toFixed(2)}%
                                </span>
                              ) : (
                                <span className="text-[var(--ink-faint)]">—</span>
                              )}
                            </td>
                            <td className="px-2.5 py-2.5 text-right whitespace-nowrap text-[var(--ink-secondary)]">
                              {isValidNum(it.mkv_wan)
                                ? it.mkv_wan >= 10_000
                                  ? `${(it.mkv_wan / 10_000).toFixed(2)} 亿`
                                  : `${it.mkv_wan.toLocaleString('en-US', { maximumFractionDigits: 0 })} 万`
                                : '—'}
                            </td>
                            <td className="px-2.5 py-2.5 text-right whitespace-nowrap">
                              <div
                                className="font-bold"
                                style={{ color: toneColorVar(valueTone(it.ret_1y)) }}
                              >
                                {fmtPct(it.ret_1y, 1, { signed: true })}
                              </div>
                              <div className="text-[10px] text-[var(--ink-muted)]">
                                {isValidNum(it.mdd_1y) ? `撤 ${(it.mdd_1y * 100).toFixed(1)}%` : '—'}
                              </div>
                            </td>
                            <td className="px-2 py-2.5 text-center">
                              <button
                                type="button"
                                disabled={cmpFull}
                                onClick={() => onToggleCompare(it.ts_code, it.fund_name)}
                                title={inCmp ? '移出对比栏' : cmpFull ? `对比栏已满 ${maxCompare} 只` : '加入对比栏'}
                                className={`inline-flex h-6 w-6 items-center justify-center rounded-full border transition-all disabled:opacity-30 ${
                                  inCmp
                                    ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                                    : 'border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]'
                                }`}
                              >
                                {inCmp ? <Check className="h-3 w-3 stroke-[2.5]" /> : <Plus className="h-3.5 w-3.5" />}
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
