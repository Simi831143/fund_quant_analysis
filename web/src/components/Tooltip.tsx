import { useState, type ReactNode } from 'react';
import { HelpCircle } from 'lucide-react';
import { isValidNum } from '../lib/format';

interface MetricTipProps {
  title: string;
  body: string;
  formula?: string;
  children?: ReactNode;
}

export function MetricTip({ title, body, formula, children }: MetricTipProps) {
  const [open, setOpen] = useState(false);

  return (
    <span
      className="relative inline-flex items-center"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
    >
      {children ?? (
        <button
          type="button"
          className="inline-flex items-center justify-center rounded-full p-0.5 text-[var(--ink-faint)] transition-colors hover:text-[var(--ink-secondary)]"
          aria-label={`解释 ${title}`}
          tabIndex={-1}
        >
          <HelpCircle className="h-3 w-3" />
        </button>
      )}
      {open && (
        <div
          role="tooltip"
          className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 w-64 -translate-x-1/2 rounded-xl px-3 py-2.5 text-left text-[11.5px] leading-relaxed shadow-xl anim-fade"
          style={{
            background: 'var(--bg-tooltip)',
            color: '#F8FAFC',
            border: '1px solid rgba(255,255,255,0.10)',
          }}
        >
          <div className="mb-1 text-[11.5px] font-semibold text-white">{title}</div>
          <div className="text-slate-300">{body}</div>
          {formula && (
            <div className="mt-1.5 rounded-md bg-white/10 px-2 py-1 font-mono text-[10.5px] text-sky-200">
              {formula}
            </div>
          )}
        </div>
      )}
    </span>
  );
}

interface PeerTrackProps {
  percentile: number | null | undefined; // 0..1 (smaller = closer to top)
  rank?: number | null;
  count?: number | null;
}

/** Objective 4-quartile positional track bar showing peer percentile (zero scoring/recommendation). */
export function PeerTrack({ percentile, rank, count }: PeerTrackProps) {
  if (!isValidNum(percentile) || !isValidNum(rank) || !isValidNum(count) || count <= 0) {
    return null;
  }
  const pct = Math.max(0, Math.min(100, percentile * 100));
  const dotLeft = Math.max(3, Math.min(97, pct));
  const qIdx = pct <= 25 ? 0 : pct <= 50 ? 1 : pct <= 75 ? 2 : 3;
  const dotColor = qIdx === 0 ? 'var(--accent)' : qIdx === 1 ? 'var(--ink-primary)' : 'var(--ink-muted)';

  return (
    <div className="mt-2 space-y-1">
      <div className="relative flex h-[6px] w-full gap-[2px]">
        {[0, 1, 2, 3].map((q) => (
          <div
            key={q}
            className="h-full flex-1 first:rounded-l-full last:rounded-r-full transition-colors"
            style={{
              background:
                q === 0
                  ? qIdx === 0
                    ? 'var(--accent-border)'
                    : 'var(--accent-soft)'
                  : q === qIdx
                    ? 'var(--border-strong)'
                    : 'var(--bg-subtle)',
            }}
          />
        ))}
        <span
          className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-[var(--bg-surface)] transition-all duration-300"
          style={{
            left: `${dotLeft}%`,
            background: dotColor,
            boxShadow: qIdx === 0 ? '0 0 0 2px var(--accent-soft)' : undefined,
          }}
        />
      </div>
      <div className="flex items-center justify-between text-[10px] tabular-nums text-[var(--ink-muted)]">
        <span>同类 {Math.round(rank)}/{Math.round(count)}</span>
        <span className="font-semibold" style={{ color: qIdx === 0 ? 'var(--accent-ink)' : 'var(--ink-muted)' }}>
          前 {pct.toFixed(1)}%
        </span>
      </div>
    </div>
  );
}
