import { useEffect, useRef, useState } from 'react';
import { Check, CornerDownLeft, Plus, Search, Star, X } from 'lucide-react';
import { api } from '../lib/api';
import { shortFundType } from '../lib/format';
import type { SearchHit } from '../types';

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  compareCodes: string[];
  watchlistCodes: string[];
  maxCompare: number;
  onSelectFund: (code: string) => void;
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
  onToggleCompare,
  onToggleWatchlist,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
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
        const res = await api.search(query, { limit: 16, includeDelisted: true, signal: ctrl.signal });
        setHits(res.items);
        setActiveIdx(0);
      } catch (e) {
        if ((e as Error).name !== 'AbortError') setHits([]);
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
      } else if (e.key === 'Enter' && hits[activeIdx]) {
        e.preventDefault();
        onSelectFund(hits[activeIdx].ts_code);
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, hits, activeIdx, onClose, onSelectFund]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/40 px-4 pt-[11vh] backdrop-blur-[3px] anim-fade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="全局基金搜索"
        className="w-full max-w-[600px] overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] anim-palette"
        style={{ boxShadow: 'var(--shadow-modal)' }}
      >
        <div className="flex items-center gap-3 border-b border-[var(--border)] px-4 py-3.5">
          <Search className="h-4.5 w-4.5 shrink-0 text-[var(--accent)]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入基金代码、简称或基金公司（如 510300、易方达、华夏成长）…"
            className="w-full bg-transparent text-[14px] text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] focus:outline-none"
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

        <div className="max-h-[420px] overflow-y-auto p-1.5">
          <div className="flex items-center justify-between px-3 py-1.5 text-[11px] font-medium text-[var(--ink-faint)]">
            <span>{query ? `匹配结果（含已清盘）` : '常用代表基金 · 输入任意关键词秒搜全市场 33,594 只'}</span>
            {loading && <span className="text-[var(--accent)]">搜索中…</span>}
          </div>

          {!loading && hits.length === 0 && (
            <div className="px-4 py-10 text-center text-[13px] text-[var(--ink-muted)]">
              未找到匹配 “{query}” 的基金，请尝试 6 位数字代码或简称关键字。
            </div>
          )}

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
                className={`flex cursor-pointer items-center justify-between gap-3 rounded-xl px-3 py-2.5 transition-colors ${
                  isActive ? 'bg-[var(--bg-active)]' : 'hover:bg-[var(--bg-hover)]'
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-[13.5px] font-semibold text-[var(--ink-primary)]">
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
                  <div className="mt-0.5 flex items-center gap-2 text-[11.5px] text-[var(--ink-muted)]">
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

        <div className="flex items-center justify-between border-t border-[var(--border)] bg-[var(--bg-subtle)]/60 px-4 py-2 text-[11px] text-[var(--ink-muted)]">
          <div className="flex items-center gap-3">
            <span><kbd className="font-mono">↑↓</kbd> 切换</span>
            <span><kbd className="font-mono">Enter</kbd> 查看详情</span>
            <span>点击 <span className="font-medium">+ 对比</span> 实时加入底部对比坞</span>
          </div>
          <span className="tabular-nums">全市场 33,594 只</span>
        </div>
      </div>
    </div>
  );
}
