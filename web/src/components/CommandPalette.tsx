import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Check, CornerDownLeft, Layers, Plus, Search, Star, UserCheck, X } from 'lucide-react';
import { api } from '../lib/api';
import { shortFundType } from '../lib/format';
import type { ManagerSearchHit, SearchHit, StockSearchHit } from '../types';

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  compareCodes: string[];
  watchlistCodes: string[];
  maxCompare: number;
  onSelectFund: (code: string) => void;
  onOpenManager: (personKey: string | null, name: string) => void;
  onOpenStock: (symbol: string, stockName?: string | null) => void;
  onToggleCompare: (code: string, name?: string) => void;
  onToggleWatchlist: (code: string, name?: string) => void;
}

export function CommandPalette({
  open,
  onClose,
  compareCodes,
  watchlistCodes,
  maxCompare,
  onSelectFund,
  onOpenManager,
  onOpenStock,
  onToggleCompare,
  onToggleWatchlist,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [mgrHits, setMgrHits] = useState<ManagerSearchHit[]>([]);
  const [stkHits, setStkHits] = useState<StockSearchHit[]>([]);
  const [stkRepDate, setStkRepDate] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setActiveIdx(0);
    const id = setTimeout(() => inputRef.current?.focus(), 10);
    return () => clearTimeout(id);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const res = await api.search(query, { limit: 14, includeDelisted: true, entities: true, signal: ctrl.signal });
        setHits(res.items);
        setMgrHits(res.managers ?? []);
        setStkHits(res.stocks ?? []);
        setStkRepDate(res.stock_report_date ?? null);
        setActiveIdx(0);
      } catch (e) {
        if ((e as Error).name !== 'AbortError') {
          setHits([]);
          setMgrHits([]);
          setStkHits([]);
        }
      } finally {
        if (!ctrl.signal.aborted) setLoading(false);
      }
    }, query ? 65 : 0);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [open, query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActiveIdx((i) => Math.min(Math.max(0, hits.length - 1), i + 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActiveIdx((i) => Math.max(0, i - 1));
      } else if (e.key === 'Enter') {
        if (hits[activeIdx]) {
          e.preventDefault();
          onSelectFund(hits[activeIdx].ts_code);
          onClose();
        } else if (mgrHits.length > 0) {
          e.preventDefault();
          onOpenManager(mgrHits[0].person_key, mgrHits[0].name);
          onClose();
        } else if (stkHits.length > 0) {
          e.preventDefault();
          onOpenStock(stkHits[0].symbol, stkHits[0].stock_name);
          onClose();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, hits, mgrHits, stkHits, activeIdx, onClose, onSelectFund, onOpenManager, onOpenStock]);

  if (!open) return null;

  const hasAny = hits.length > 0 || mgrHits.length > 0 || stkHits.length > 0;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/40 px-4 pt-[10vh] backdrop-blur-[3px] anim-fade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="全局基金、经理与重仓股搜索"
        className="w-full max-w-[620px] overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] anim-palette"
        style={{ boxShadow: 'var(--shadow-modal)' }}
      >
        <div className="flex items-center gap-3 border-b border-[var(--border)] px-4 py-3.5">
          <Search className="h-4.5 w-4.5 shrink-0 text-[var(--accent)]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜基金代码/简称、基金经理（如 张坤）或重仓股（如 贵州茅台、300308）…"
            className="w-full bg-transparent text-[13.5px] text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="rounded-md p-1 text-[var(--ink-faint)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]"
              aria-label="清除搜索"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
          <kbd className="rounded border border-[var(--border)] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ink-muted)]">
            ESC
          </kbd>
        </div>

        <div className="max-h-[460px] overflow-y-auto p-1.5 space-y-1">
          {!loading && !hasAny && (
            <div className="px-4 py-10 text-center text-[13px] text-[var(--ink-muted)]">
              未找到匹配 “{query}” 的基金、基金经理或重仓股票。
            </div>
          )}

          {/* Section 1: Matching Fund Managers (direct jump to ManagerDrawer) */}
          {mgrHits.length > 0 && (
            <div className="pb-1">
              <div className="flex items-center justify-between px-3 py-1 text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-faint)]">
                <span>基金经理 · 点击穿透在管与历任基金</span>
                {hits.length === 0 && <span className="text-[var(--accent)]">Enter 直达首位</span>}
              </div>
              {mgrHits.map((m) => (
                <button
                  key={m.person_key}
                  type="button"
                  onClick={() => {
                    onOpenManager(m.person_key, m.name);
                    onClose();
                  }}
                  className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-colors hover:bg-[var(--accent-soft)]/70"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
                      <UserCheck className="h-3.5 w-3.5" />
                    </span>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-[13px] font-bold text-[var(--ink-primary)]">{m.name}</span>
                        {m.company && (
                          <span className="truncate text-[11.5px] text-[var(--ink-muted)]">{m.company}</span>
                        )}
                      </div>
                      <div className="text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                        在管 {m.active_cnt} 只（去重主份额） · 生涯共管 {m.total_cnt} 只
                      </div>
                    </div>
                  </div>
                  <span className="inline-flex shrink-0 items-center gap-0.5 rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--accent-ink)]">
                    <span>经理档案</span>
                    <ArrowUpRight className="h-3 w-3" />
                  </span>
                </button>
              ))}
            </div>
          )}

          {/* Section 2: Matching Heavy-Held Stocks (direct jump to StockHoldersDrawer) */}
          {stkHits.length > 0 && (
            <div className={`pb-1 ${mgrHits.length > 0 ? 'border-t border-[var(--border-subtle)] pt-1.5' : ''}`}>
              <div className="flex items-center justify-between px-3 py-1 text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-faint)]">
                <span>重仓股反查基金{stkRepDate ? `（${stkRepDate} 季报）` : ''}</span>
                {hits.length === 0 && mgrHits.length === 0 && <span className="text-[var(--accent)]">Enter 直达首位</span>}
              </div>
              {stkHits.map((s) => (
                <button
                  key={s.symbol}
                  type="button"
                  onClick={() => {
                    onOpenStock(s.symbol, s.stock_name);
                    onClose();
                  }}
                  className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-colors hover:bg-[var(--accent-soft)]/70"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--bg-subtle)] text-[var(--ink-secondary)]">
                      <Layers className="h-3.5 w-3.5" />
                    </span>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-[13px] font-bold text-[var(--ink-primary)]">{s.stock_name || s.symbol}</span>
                        <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">{s.symbol}</span>
                      </div>
                      <div className="text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                        最新前十大重仓持有记录 {s.fund_cnt.toLocaleString('en-US')} 条
                      </div>
                    </div>
                  </div>
                  <span className="inline-flex shrink-0 items-center gap-0.5 rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink-secondary)]">
                    <span>反查基金</span>
                    <ArrowUpRight className="h-3 w-3" />
                  </span>
                </button>
              ))}
            </div>
          )}

          {/* Section 3: Matching Funds */}
          {(hits.length > 0 || !query) && (
            <div className={mgrHits.length > 0 || stkHits.length > 0 ? 'border-t border-[var(--border-subtle)] pt-1.5' : ''}>
              <div className="flex items-center justify-between px-3 py-1 text-[10.5px] font-medium text-[var(--ink-faint)]">
                <span>{query ? `匹配基金（含已清盘）` : '常用代表基金 · 支持代码、名称、经理姓名与重仓股三合一搜索'}</span>
                {loading && <span className="text-[var(--accent)]">搜索中…</span>}
              </div>

              {hits.map((item, i) => {
                const isActive = i === activeIdx;
                const inCmp = compareCodes.includes(item.ts_code);
                const inWatch = watchlistCodes.includes(item.ts_code);
                const full = compareCodes.length >= maxCompare && !inCmp;
                const isDelisted = item.status === 'D';
                return (
                  <div
                    key={item.ts_code}
                    onMouseEnter={() => setActiveIdx(i)}
                    onClick={() => {
                      onSelectFund(item.ts_code);
                      onClose();
                    }}
                    className={`flex cursor-pointer items-center justify-between gap-3 rounded-xl px-3 py-2 transition-colors ${
                      isActive ? 'bg-[var(--bg-active)]' : 'hover:bg-[var(--bg-hover)]'
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13px] font-semibold text-[var(--ink-primary)]">
                          {item.name || item.ts_code}
                        </span>
                        <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--ink-secondary)] shrink-0">
                          {shortFundType(item.fund_type)}
                        </span>
                        {item.market === 'E' && (
                          <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)] shrink-0">
                            场内
                          </span>
                        )}
                        {isDelisted && (
                          <span className="rounded bg-[var(--pos-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--pos)] shrink-0">
                            已清盘
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[11px] text-[var(--ink-muted)]">
                        <span className="font-mono-num">{item.ts_code}</span>
                        {item.management && (
                          <>
                            <span className="text-[var(--ink-faint)]">·</span>
                            <span className="truncate">{item.management}</span>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onToggleWatchlist(item.ts_code, item.name);
                        }}
                        title={inWatch ? '移出我的自选' : '加入我的自选'}
                        className={`flex h-7 w-7 items-center justify-center rounded-lg border transition-colors ${
                          inWatch
                            ? 'border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-faint)] hover:text-[var(--warn)]'
                        }`}
                      >
                        <Star className={`h-3.5 w-3.5 ${inWatch ? 'fill-current' : ''}`} />
                      </button>
                      <button
                        type="button"
                        disabled={full}
                        onClick={(e) => {
                          e.stopPropagation();
                          onToggleCompare(item.ts_code, item.name);
                        }}
                        className={`flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors disabled:opacity-40 ${
                          inCmp
                            ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]'
                        }`}
                      >
                        {inCmp ? <Check className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
                        <span>{inCmp ? '已加入' : '对比'}</span>
                      </button>
                      {isActive && (
                        <span className="hidden sm:inline-flex items-center gap-0.5 rounded-md bg-[var(--bg-surface)] px-1.5 py-1 text-[10px] text-[var(--ink-muted)] border border-[var(--border)]">
                          <CornerDownLeft className="h-2.5 w-2.5" />
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border)] bg-[var(--bg-subtle)]/60 px-4 py-2 text-[11px] text-[var(--ink-muted)]">
          <div className="flex items-center gap-3">
            <span><kbd className="font-mono">↑↓</kbd> 切换</span>
            <span><kbd className="font-mono">Enter</kbd> 打开</span>
            <span>支持基金 · 经理 · 重仓股三合一穿透</span>
          </div>
          <span className="tabular-nums">全市场 33,594 只</span>
        </div>
      </div>
    </div>
  );
}
