import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, GitCompareArrows, Plus, Search, Sparkles, Star, Trash2, X } from 'lucide-react';
import { api } from '../lib/api';
import { getSeriesColors, truncateName } from '../lib/format';
import type { ComparePreset, SearchHit } from '../types';

interface CompareDockProps {
  codes: string[];
  nameMap: Record<string, string>;
  watchlistCodes: string[];
  maxCompare: number;
  presets: ComparePreset[];
  isCompareMode: boolean;
  dark: boolean;
  onInspectFund: (code: string) => void;
  onRemoveCode: (code: string) => void;
  onAddCode: (code: string, name?: string) => void;
  onApplyPreset: (codes: string[]) => void;
  onCompareWatchlist: () => void;
  onClear: () => void;
  onToggleMode: () => void;
}

export function CompareDock({
  codes,
  nameMap,
  watchlistCodes,
  maxCompare,
  presets,
  isCompareMode,
  dark,
  onInspectFund,
  onRemoveCode,
  onAddCode,
  onApplyPreset,
  onCompareWatchlist,
  onClear,
  onToggleMode,
}: CompareDockProps) {
  const [popOpen, setPopOpen] = useState(false);
  const [q, setQ] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
  const popRef = useRef<HTMLDivElement | null>(null);
  const colors = getSeriesColors(dark);

  useEffect(() => {
    if (!popOpen) return;
    const onDoc = (e: MouseEvent) => {
      if (popRef.current && !popRef.current.contains(e.target as Node)) {
        setPopOpen(false);
      }
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [popOpen]);

  useEffect(() => {
    if (!popOpen) return;
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await api.search(q, { limit: 8, includeDelisted: true, signal: ctrl.signal });
        setHits(res.items);
      } catch {
        // ignore abort
      }
    }, q ? 70 : 0);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [popOpen, q]);

  return (
    <footer
      aria-label="多基对比栏"
      className="glass-dock relative z-30 shrink-0 w-full"
    >
      <div
        ref={popRef}
        className="mx-auto relative flex h-[50px] max-w-[1920px] items-center justify-between gap-3 px-4 lg:px-5"
      >
        {/* Left group: count badge + removable color-coded chips + add/clear */}
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {/* Upward Add / Presets Popover */}
          {popOpen && (
            <div
              className="absolute bottom-full left-4 mb-2 w-[364px] max-w-[92vw] overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] anim-fade-up"
              style={{ boxShadow: 'var(--shadow-modal)' }}
            >
              <div className="border-b border-[var(--border)] px-3.5 py-2.5">
                {watchlistCodes.length >= 2 && (
                  <button
                    type="button"
                    onClick={() => {
                      onCompareWatchlist();
                      setPopOpen(false);
                    }}
                    className="mb-2.5 flex w-full items-center justify-between gap-2 rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-left transition-all hover:brightness-95"
                  >
                    <span className="flex items-center gap-1.5 text-[11.5px] font-bold text-[var(--warn)]">
                      <Star className="h-3.5 w-3.5 fill-current" />
                      <span>一键对比我的自选（前 {Math.min(maxCompare, watchlistCodes.length)} 只）</span>
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 text-[var(--warn)]" />
                  </button>
                )}
                <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold text-[var(--ink-muted)]">
                  <Sparkles className="h-3 w-3 text-[var(--accent)]" />
                  <span>一键示例组合</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {presets.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => {
                        onApplyPreset(p.codes);
                        setPopOpen(false);
                      }}
                      className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)] px-2.5 py-2 text-left transition-all hover:border-[var(--accent-border)] hover:bg-[var(--accent-soft)]"
                    >
                      <div className="text-[11.5px] font-semibold text-[var(--ink-primary)]">{p.label}</div>
                      <div className="mt-0.5 truncate text-[10px] text-[var(--ink-muted)]">{p.desc}</div>
                    </button>
                  ))}
                </div>
              </div>

              <div className="p-2.5">
                <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-1.5">
                  <Search className="h-3.5 w-3.5 text-[var(--ink-faint)]" />
                  <input
                    type="text"
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder={`搜索添加基金（${codes.length}/${maxCompare}）…`}
                    className="w-full bg-transparent text-[12px] text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] focus:outline-none"
                    autoFocus
                  />
                  {q && (
                    <button type="button" onClick={() => setQ('')} className="text-[var(--ink-faint)]">
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
                <div className="mt-1.5 max-h-[210px] overflow-y-auto space-y-0.5">
                  {hits.map((h) => {
                    const inC = codes.includes(h.ts_code);
                    const full = codes.length >= maxCompare && !inC;
                    return (
                      <button
                        key={h.ts_code}
                        type="button"
                        disabled={full}
                        onClick={() => {
                          if (inC) onRemoveCode(h.ts_code);
                          else onAddCode(h.ts_code, h.name);
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-40"
                      >
                        <div className="min-w-0">
                          <div className="truncate text-[12px] font-medium text-[var(--ink-primary)]">{h.name}</div>
                          <div className="font-mono-num text-[10.5px] text-[var(--ink-muted)]">{h.ts_code} · {h.fund_type}</div>
                        </div>
                        <span
                          className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full ${
                            inC
                              ? 'bg-[var(--accent)] text-white'
                              : 'border border-[var(--border-strong)] text-[var(--ink-muted)]'
                          }`}
                        >
                          {inC ? <Check className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {/* Dock Count Badge */}
          <div className="flex items-center gap-1.5 rounded-lg bg-[var(--brand-bg)] px-2.5 py-1 text-[11.5px] font-semibold tabular-nums text-[var(--brand-ink)] shrink-0">
            <GitCompareArrows className="h-3.5 w-3.5" />
            <span>对比栏 {codes.length}/{maxCompare}</span>
          </div>

          {/* Removable Color-Coded Fund Chips */}
          <div className="no-scrollbar flex min-w-0 items-center gap-1.5 overflow-x-auto">
            {codes.length === 0 ? (
              <span className="px-1.5 text-[12px] text-[var(--ink-muted)] whitespace-nowrap">
                点击左侧任意基金 <strong className="text-[var(--ink-secondary)]">+</strong> 或“添加 / 示例”，最多 5 只同屏对比
              </span>
            ) : (
              codes.map((tc, idx) => {
                const nm = nameMap[tc] || '';
                const dot = colors[idx % colors.length];
                return (
                  <div
                    key={tc}
                    className="flex shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)] pl-2.5 pr-1 py-1 text-[11.5px] transition-colors hover:border-[var(--border-strong)]"
                    title={`${tc} ${nm}（点击名称查看详情）`}
                  >
                    <span className="h-2 w-2 rounded-full shrink-0" style={{ background: dot }} />
                    <button
                      type="button"
                      onClick={() => onInspectFund(tc)}
                      className="flex items-center gap-1 text-[var(--ink-primary)] hover:text-[var(--accent)] whitespace-nowrap"
                    >
                      <span className="font-mono-num text-[11px] font-semibold">{tc.split('.')[0]}</span>
                      {nm && <span className="hidden sm:inline text-[var(--ink-secondary)]">{truncateName(nm, 6)}</span>}
                    </button>
                    <button
                      type="button"
                      onClick={() => onRemoveCode(tc)}
                      className="ml-0.5 flex h-4 w-4 items-center justify-center rounded text-[var(--ink-faint)] transition-colors hover:bg-[var(--pos-soft)] hover:text-[var(--pos)]"
                      aria-label={`移出 ${tc}`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                );
              })
            )}
          </div>

          {/* Add / Preset button */}
          <button
            type="button"
            onClick={() => setPopOpen((v) => !v)}
            className={`flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
              popOpen
                ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
            }`}
            title="套用示例组合或搜索添加任意基金"
          >
            <Plus className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">添加 / 示例</span>
          </button>

          {codes.length > 0 && (
            <button
              type="button"
              onClick={onClear}
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[var(--ink-faint)] transition-colors hover:bg-[var(--bg-subtle)] hover:text-[var(--pos)]"
              title="清空对比栏"
              aria-label="清空对比栏"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Right group: subtle shortcut hint + Primary Mode Toggle CTA */}
        <div className="flex shrink-0 items-center gap-3">
          <span className="hidden xl:inline text-[11px] text-[var(--ink-faint)]">
            快捷键 <kbd className="font-mono">↑↓</kbd> 切换 · <kbd className="font-mono">S</kbd> 自选 · <kbd className="font-mono">C</kbd> 对比 · <kbd className="font-mono">Ctrl+K</kbd> 秒搜
          </span>
          <button
            type="button"
            onClick={onToggleMode}
            className={`flex shrink-0 items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[12px] font-semibold transition-all ${
              isCompareMode
                ? 'border border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]'
                : 'bg-[var(--accent)] text-white shadow-xs hover:bg-[var(--accent-hover)]'
            }`}
          >
            {isCompareMode ? (
              <>
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>返回详情</span>
              </>
            ) : (
              <>
                <span>同屏对比</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </>
            )}
          </button>
        </div>
      </div>
    </footer>
  );
}
