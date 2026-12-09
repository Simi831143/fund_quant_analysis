import { useMemo, useState } from 'react';
import { BookOpen, Search, X } from 'lucide-react';
import type { GlossaryItem } from '../types';

interface GlossaryDrawerProps {
  open: boolean;
  onClose: () => void;
  items: GlossaryItem[];
}

export function GlossaryDrawer({ open, onClose, items }: GlossaryDrawerProps) {
  const [q, setQ] = useState('');
  const [cat, setCat] = useState('全部');

  const categories = useMemo(() => {
    const s = Array.from(new Set(items.map((x) => x.category)));
    return ['全部', ...s];
  }, [items]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return items.filter((it) => {
      if (cat !== '全部' && it.category !== cat) return false;
      if (!ql) return true;
      return (
        it.term.toLowerCase().includes(ql) ||
        it.short.toLowerCase().includes(ql) ||
        it.formula.toLowerCase().includes(ql)
      );
    });
  }, [items, q, cat]);

  if (!open) return null;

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
        aria-label="指标白话词典"
        className="flex h-full w-full max-w-[440px] flex-col border-l border-[var(--border)] bg-[var(--bg-surface)] anim-drawer"
        style={{ boxShadow: 'var(--shadow-modal)' }}
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
              <BookOpen className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-[14.5px] font-bold text-[var(--ink-primary)]">指标白话词典</h2>
              <p className="text-[11px] text-[var(--ink-muted)]">全部采用确定性公开公式 · 口径见 docs/metrics.md</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]"
            aria-label="关闭词典"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-2.5 border-b border-[var(--border)] px-5 py-3">
          <div className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-3 py-2">
            <Search className="h-3.5 w-3.5 text-[var(--ink-faint)]" />
            <input
              type="text"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索指标名称或关键词，如 夏普、回撤…"
              className="w-full bg-transparent text-[12.5px] text-[var(--ink-primary)] placeholder:text-[var(--ink-faint)] focus:outline-none"
            />
            {q && (
              <button type="button" onClick={() => setQ('')} className="text-[var(--ink-faint)] hover:text-[var(--ink-primary)]">
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {categories.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setCat(c)}
                className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  cat === c
                    ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                    : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)]'
                }`}
              >
                {c}
              </button>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-3 space-y-2.5">
          {filtered.map((it) => (
            <div
              key={it.key}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)]/60 p-3.5 transition-colors hover:border-[var(--border-strong)]"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[var(--ink-primary)]">{it.term}</span>
                <span className="rounded-md bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                  {it.category}
                </span>
              </div>
              <p className="mt-1.5 text-[12px] leading-relaxed text-[var(--ink-secondary)]">{it.short}</p>
              <div className="mt-2 rounded-lg bg-[var(--bg-subtle)] px-2.5 py-1.5 font-mono text-[10.5px] text-[var(--accent-ink)]">
                {it.formula}
              </div>
            </div>
          ))}
          {filtered.length === 0 && (
            <div className="py-12 text-center text-[12.5px] text-[var(--ink-muted)]">无匹配指标</div>
          )}
        </div>

        <div className="border-t border-[var(--border)] bg-[var(--bg-subtle)]/50 px-5 py-3 text-[11px] text-[var(--ink-muted)]">
          提示：在详情页将鼠标悬停在任意指标卡的 <span className="font-semibold">?</span> 图标上，也可随时查看白话说明。
        </div>
      </aside>
    </div>
  );
}
