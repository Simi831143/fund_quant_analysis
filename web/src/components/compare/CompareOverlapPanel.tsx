import type { ChartPalette } from '../../lib/chartTheme';
import { isValidNum, truncateName } from '../../lib/format';
import type { CompareOverlapResponse } from '../../types';

interface CompareOverlapPanelProps {
  codesCount: number;
  overlap: CompareOverlapResponse | null;
  loading: boolean;
  fullNames: Record<string, string>;
  cp: ChartPalette;
  dark: boolean;
  onOpenStock: (symbol: string, stockName?: string | null) => void;
}

export function CompareOverlapPanel({
  codesCount,
  overlap,
  loading,
  fullNames,
  cp,
  dark,
  onOpenStock,
}: CompareOverlapPanelProps) {
  if (codesCount < 2) {
    return (
      <div className="py-12 text-center text-[12.5px] text-[var(--ink-muted)]">
        至少选择 2 只基金方可计算前十大重仓股重合度
      </div>
    );
  }
  if (loading && !overlap) {
    return <div className="skeleton h-[260px] rounded-xl" />;
  }
  if (!overlap) return null;

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)]/35 p-3.5">
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h4 className="text-[12.5px] font-bold text-[var(--ink-primary)]">
            两两前十大重仓重合矩阵（重合只数 / 重合权重 Σmin）
          </h4>
          <span className="text-[10.5px] text-[var(--ink-muted)]">
            颜色越深代表底层持股越同质化（对角线为各自前十大合计占比）
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[11.5px] tabular-nums">
            <thead>
              <tr>
                <th className="border-b border-[var(--border)] px-3 py-2 text-left text-[11px] text-[var(--ink-muted)]">
                  基金（最新报告期）
                </th>
                {overlap.codes.map((c, j) => (
                  <th
                    key={c}
                    className="border-b border-[var(--border)] px-3 py-2 text-center font-semibold text-[var(--ink-primary)] whitespace-nowrap"
                  >
                    <span
                      className="mr-1.5 inline-block h-2 w-2 rounded-full"
                      style={{ background: cp.series[j % cp.series.length] }}
                    />
                    {truncateName(fullNames[c] || c, 8)}
                    <div className="font-mono-num text-[10px] font-normal text-[var(--ink-muted)]">
                      {overlap.fund_meta[c]?.end_date || '无重仓'}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {overlap.codes.map((ci, i) => (
                <tr key={ci} className="border-b border-[var(--border-subtle)] last:border-b-0">
                  <td className="px-3 py-2.5 font-semibold text-[var(--ink-primary)] whitespace-nowrap">
                    <span
                      className="mr-1.5 inline-block h-2 w-2 rounded-full"
                      style={{ background: cp.series[i % cp.series.length] }}
                    />
                    {truncateName(fullNames[ci] || ci, 10)}{' '}
                    <span className="font-mono-num text-[10.5px] font-normal text-[var(--ink-muted)]">{ci}</span>
                  </td>
                  {overlap.codes.map((cj, j) => {
                    const cnt = overlap.count_matrix[i]?.[j] ?? 0;
                    const wt = overlap.weight_matrix[i]?.[j];
                    const isDiag = i === j;
                    const intensity = isDiag ? 0 : Math.min(1, cnt / 8);
                    const bg = isDiag
                      ? 'var(--bg-subtle)'
                      : cnt > 0
                        ? dark
                          ? `rgba(59, 130, 246, ${(0.10 + intensity * 0.34).toFixed(2)})`
                          : `rgba(29, 78, 216, ${(0.06 + intensity * 0.24).toFixed(2)})`
                        : 'transparent';
                    return (
                      <td key={cj} className="px-3 py-2 text-center" style={{ background: bg }}>
                        <div className={`font-bold ${isDiag ? 'text-[var(--ink-muted)]' : cnt >= 4 ? 'text-[var(--accent-ink)]' : 'text-[var(--ink-primary)]'}`}>
                          {cnt} 只
                        </div>
                        <div className="text-[10.5px] text-[var(--ink-muted)]">
                          {isValidNum(wt) ? `${wt.toFixed(1)}%` : '—'}
                        </div>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] p-3.5">
        <div className="mb-2 flex items-baseline justify-between gap-2">
          <h4 className="text-[12.5px] font-bold text-[var(--ink-primary)]">
            共同重仓股清单（被 ≥2 只基金同时持有：{overlap.shared_stocks.length} 只）
          </h4>
          <span className="text-[10.5px] text-[var(--ink-muted)]">按同时持有基金数与合计占比排序</span>
        </div>
        {overlap.shared_stocks.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-[12px] tabular-nums">
              <thead className="border-b border-[var(--border)] text-[11px] text-[var(--ink-muted)]">
                <tr>
                  <th className="py-2 text-left font-semibold">代码</th>
                  <th className="py-2 text-left font-semibold">股票简称</th>
                  <th className="py-2 text-center font-semibold">重叠基金数</th>
                  {overlap.codes.map((c, idx) => (
                    <th key={c} className="py-2 text-right font-semibold whitespace-nowrap">
                      <span
                        className="mr-1 inline-block h-1.5 w-1.5 rounded-full"
                        style={{ background: cp.series[idx % cp.series.length] }}
                      />
                      {truncateName(fullNames[c] || c, 7)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {overlap.shared_stocks.map((st) => (
                  <tr key={st.key} className="hover:bg-[var(--bg-hover)]">
                    <td className="py-2 font-mono-num text-[var(--ink-secondary)]">
                      <button
                        type="button"
                        onClick={() => onOpenStock(st.symbol, st.stock_name)}
                        className="hover:text-[var(--accent)] hover:underline"
                        title={`反查全市场重仓 ${st.stock_name || st.symbol} 的基金`}
                      >
                        {st.symbol}
                      </button>
                    </td>
                    <td className="py-2 font-semibold text-[var(--ink-primary)]">
                      <button
                        type="button"
                        onClick={() => onOpenStock(st.symbol, st.stock_name)}
                        className="hover:text-[var(--accent)] hover:underline"
                        title={`点击反查全市场重仓「${st.stock_name || st.symbol}」的基金`}
                      >
                        {st.stock_name || '—'}
                      </button>
                    </td>
                    <td className="py-2 text-center">
                      <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[10.5px] font-bold text-[var(--accent-ink)]">
                        {st.held_count} / {overlap.codes.length}
                      </span>
                    </td>
                    {overlap.codes.map((c) => {
                      const w = st.weights[c];
                      return (
                        <td key={c} className="py-2 text-right">
                          {isValidNum(w) ? (
                            <span className="font-semibold text-[var(--ink-primary)]">{w.toFixed(2)}%</span>
                          ) : (
                            <span className="text-[var(--ink-faint)]">—</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="py-8 text-center text-[12px] text-[var(--ink-muted)]">
            所选基金最新前十大股票持仓无重合（底层权益持仓分散度较高，或含债券/联接基金）
          </div>
        )}
      </div>
    </div>
  );
}
