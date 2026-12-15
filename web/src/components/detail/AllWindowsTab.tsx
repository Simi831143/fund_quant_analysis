import { Download } from 'lucide-react';
import { downloadCsv, fmtPct, fmtRank, fmtRatio, isValidNum, toneColorVar, valueTone } from '../../lib/format';
import type { FundOverviewResponse, MetaResponse } from '../../types';

const WINDOW_ORDER = ['1w', '1m', '3m', '6m', 'ytd', '1y', '2y', '3y', '5y', 'inception'] as const;

type WindowMetricRow = FundOverviewResponse['metrics_by_window'][string];

interface AllWindowsTabProps {
  tsCode: string;
  snapshotDate: string;
  isMoney: boolean;
  focusW: string;
  byW: Record<string, WindowMetricRow>;
  rInc: WindowMetricRow | undefined;
  idxMap: Record<string, string>;
  meta: MetaResponse;
}

export function AllWindowsTab({ tsCode, snapshotDate, isMoney, focusW, byW, rInc, idxMap, meta }: AllWindowsTabProps) {
  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)] anim-fade">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">
            全部 10 个滚动窗口指标（快照日 {snapshotDate}）
          </h3>
          <p className="text-[11px] text-[var(--ink-muted)]">
            参考基准：{rInc?.benchmark_code ? `${idxMap[rInc.benchmark_code] || ''} (${rInc.benchmark_code})` : '—'} · 无风险利率 Shibor 3M
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            const hdr = ['窗口', '完整', '起日', '止日', '区间收益%', '年化收益%', '波动率%', '最大回撤%', '夏普', '索提诺', '卡玛', 'Alpha%', 'Beta', '跟踪误差%', '信息比率', '月胜率%', '7日年化均值%', '同类排名'];
            const rs = WINDOW_ORDER.map((w) => {
              const m = byW[w];
              return [
                meta.window_labels[w] ?? w,
                m?.is_complete ? '是' : '否',
                m?.start_date,
                m?.end_date,
                isValidNum(m?.total_return) ? (m!.total_return! * 100).toFixed(2) : '',
                isValidNum(m?.ann_return) ? (m!.ann_return! * 100).toFixed(2) : '',
                isValidNum(m?.volatility) ? (m!.volatility! * 100).toFixed(2) : '',
                isValidNum(m?.max_drawdown) ? (m!.max_drawdown! * 100).toFixed(2) : '',
                isValidNum(m?.sharpe) ? m!.sharpe!.toFixed(3) : '',
                isValidNum(m?.sortino) ? m!.sortino!.toFixed(3) : '',
                isValidNum(m?.calmar) ? m!.calmar!.toFixed(3) : '',
                isValidNum(m?.alpha) ? (m!.alpha! * 100).toFixed(2) : '',
                isValidNum(m?.beta) ? m!.beta!.toFixed(3) : '',
                isValidNum(m?.tracking_error) ? (m!.tracking_error! * 100).toFixed(2) : '',
                isValidNum(m?.info_ratio) ? m!.info_ratio!.toFixed(3) : '',
                isValidNum(m?.monthly_win_rate) ? (m!.monthly_win_rate! * 100).toFixed(1) : '',
                isValidNum(m?.money_7d_yield_mean) ? (m!.money_7d_yield_mean! * 100).toFixed(3) : '',
                fmtRank(m?.peer_rank, m?.peer_count, m?.peer_percentile),
              ];
            });
            downloadCsv(`finbase_${tsCode}_windows_${snapshotDate}.csv`, hdr, rs);
          }}
          className="flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
        >
          <Download className="h-3.5 w-3.5" />
          <span>导出 CSV</span>
        </button>
      </div>

      <div className="overflow-x-auto">
        <table className="cmp-matrix tabular-nums">
          <thead>
            <tr>
              <th>窗口（*未满）</th>
              {isMoney ? (
                <>
                  <th>7日年化均值</th>
                  <th>最新7日年化</th>
                </>
              ) : (
                <>
                  <th>区间收益</th>
                  <th>年化</th>
                  <th>最大回撤</th>
                  <th>波动率</th>
                  <th>夏普</th>
                  <th>索提诺</th>
                  <th>卡玛</th>
                  <th>Alpha</th>
                  <th>Beta</th>
                  <th>跟误</th>
                  <th>月胜率</th>
                </>
              )}
              <th>同类排名</th>
            </tr>
          </thead>
          <tbody>
            {WINDOW_ORDER.map((w) => {
              const m = byW[w];
              const isCur = w === focusW;
              const rangeTip = m?.start_date ? `${m.start_date} ~ ${m.as_of_nav_date ?? m.end_date}` : '暂无数据';
              return (
                <tr key={w} className={isCur ? 'bg-[var(--bg-active)]/60' : ''} title={rangeTip}>
                  <td>
                    <div className="flex items-center gap-1 whitespace-nowrap">
                      <span className={isCur ? 'font-bold text-[var(--accent-ink)]' : ''}>
                        {meta.window_labels[w] ?? w}
                      </span>
                      {m && !m.is_complete && (
                        <span className="text-[10px] text-[var(--ink-faint)]" title="成立未满该窗口期">*</span>
                      )}
                    </div>
                    {m?.start_date && (
                      <div className="text-[9.5px] text-[var(--ink-faint)] whitespace-nowrap">
                        {m.start_date.slice(2)}~{(m.as_of_nav_date ?? m.end_date ?? '').slice(2)}
                      </div>
                    )}
                  </td>
                  {isMoney ? (
                    <>
                      <td className="text-right font-semibold text-[var(--accent-ink)]">{fmtPct(m?.money_7d_yield_mean, 3)}</td>
                      <td className="text-right">{fmtPct(m?.money_7d_yield_latest, 3)}</td>
                    </>
                  ) : (
                    <>
                      <td className="text-right font-semibold" style={{ color: toneColorVar(valueTone(m?.total_return)) }}>
                        {fmtPct(m?.total_return, 2, { signed: true })}
                      </td>
                      <td className="text-right" style={{ color: toneColorVar(valueTone(m?.ann_return)) }}>
                        {fmtPct(m?.ann_return, 2, { signed: true })}
                      </td>
                      <td className="text-right text-[var(--neg)]">{fmtPct(m?.max_drawdown, 2)}</td>
                      <td className="text-right">{fmtPct(m?.volatility, 1)}</td>
                      <td className="text-right font-medium">{fmtRatio(m?.sharpe, 2)}</td>
                      <td className="text-right">{fmtRatio(m?.sortino, 2)}</td>
                      <td className="text-right">{fmtRatio(m?.calmar, 2)}</td>
                      <td className="text-right" style={{ color: toneColorVar(valueTone(m?.alpha)) }}>
                        {fmtPct(m?.alpha, 1, { signed: true })}
                      </td>
                      <td className="text-right">{fmtRatio(m?.beta, 2)}</td>
                      <td className="text-right">{fmtPct(m?.tracking_error, 1)}</td>
                      <td className="text-right">{fmtPct(m?.monthly_win_rate, 0)}</td>
                    </>
                  )}
                  <td className="text-right text-[var(--ink-secondary)]">{fmtRank(m?.peer_rank, m?.peer_count, m?.peer_percentile)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
