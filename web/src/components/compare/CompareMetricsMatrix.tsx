import { Fragment, useMemo, useState } from 'react';
import { Download } from 'lucide-react';
import type { ChartPalette } from '../../lib/chartTheme';
import {
  downloadCsv,
  fmtPct,
  fmtRank,
  fmtRatio,
  fmtYi,
  isValidNum,
  shortFundType,
  toneColorVar,
  truncateName,
  valueTone,
} from '../../lib/format';
import type { CompareResponse } from '../../types';

const CORE_MATRIX_LABELS = new Set([
  '基金类型', '合并规模', '区间收益', '年化收益', '货基7日年化均值', '货基最新7日年化',
  '同类排名', '最大回撤', '当前回撤', '年化波动率', '夏普比率', '卡玛比率',
  'Alpha（年化）', '综合年费率', '前十大持仓占比', '现任经理任期',
]);

interface MatrixRowSpec {
  label: string;
  texts: string[];
  nums?: (number | null | undefined)[];
  extreme?: 'max' | 'min';
  signedColor?: boolean;
}

interface CompareMetricsMatrixProps {
  data: CompareResponse | null;
  codes: string[];
  fullNames: Record<string, string>;
  idxMap: Record<string, string>;
  snapshotDate: string;
  metricWin: string;
  windowLabel: string;
  wide: boolean;
  cp: ChartPalette;
  onInspectFund: (code: string) => void;
}

function findBestIndices(row: MatrixRowSpec): Set<number> {
  const out = new Set<number>();
  if (!row.nums || !row.extreme) return out;
  const valid = row.nums
    .map((v, i) => ({ i, v }))
    .filter((x): x is { i: number; v: number } => isValidNum(x.v));
  if (valid.length < 2) return out;
  const maxV = Math.max(...valid.map((x) => x.v));
  const minV = Math.min(...valid.map((x) => x.v));
  if (Math.abs(maxV - minV) <= 1e-12) return out;
  const target = row.extreme === 'max' ? maxV : minV;
  for (const x of valid) {
    if (Math.abs(x.v - target) <= 1e-12) out.add(x.i);
  }
  return out;
}

export function CompareMetricsMatrix({
  data,
  codes,
  fullNames,
  idxMap,
  snapshotDate,
  metricWin,
  windowLabel,
  wide,
  cp,
  onInspectFund,
}: CompareMetricsMatrixProps) {
  const [matrixCompact, setMatrixCompact] = useState(true);

  const matrixSections = useMemo<[string, MatrixRowSpec[]][]>(() => {
    if (!data?.metrics) return [];
    const byC = Object.fromEntries(data.metrics.map((m) => [m.ts_code, m]));
    const profByC = Object.fromEntries((data.profiles ?? []).map((p) => [p.ts_code, p]));
    type MRec = NonNullable<(typeof byC)[string]>;

    const spec = (
      label: string,
      fmt: (r: MRec | undefined, tc: string) => string,
      opts?: { num?: (r: MRec | undefined) => number | null | undefined; extreme?: 'max' | 'min'; signedColor?: boolean },
    ): MatrixRowSpec => ({
      label,
      texts: codes.map((c) => fmt(byC[c], c)),
      nums: opts?.num ? codes.map((c) => opts.num!(byC[c])) : undefined,
      extreme: opts?.extreme,
      signedColor: opts?.signedColor,
    });

    const isAllM = data.all_money;
    const hasM = Boolean(data.has_money);

    return [
      ['基本信息与规模', [
        spec('基金类型', (r, c) => shortFundType(r?.fund_type ?? profByC[c]?.fund_type)),
        spec('交易市场', (r, c) => ((r?.market ?? profByC[c]?.market) === 'E' ? '场内' : '场外')),
        spec('基金状态', (r, c) => {
          const st = r?.status ?? profByC[c]?.status;
          return st === 'L' ? '存续' : st === 'D' ? '已清盘' : '未知';
        }),
        spec('成立日期', (r, c) => String(r?.found_date ?? profByC[c]?.found_date ?? '—')),
        spec('管理人', (r, c) => truncateName(r?.management ?? profByC[c]?.management ?? '—', 8)),
        spec('合并规模', (r) => fmtYi(r?.latest_net_asset), { num: (r) => r?.latest_net_asset, extreme: 'max' }),
        spec('规模同比', (r) => fmtPct(r?.scale_change_yoy, 1, { signed: true }), { num: (r) => r?.scale_change_yoy, extreme: 'max', signedColor: true }),
      ]],
      ['收益表现', [
        ...(!isAllM ? [
          spec('区间收益', (r) => fmtPct(r?.total_return, 2, { signed: true }), { num: (r) => r?.total_return, extreme: 'max', signedColor: true }),
          spec('年化收益', (r) => fmtPct(r?.ann_return, 2, { signed: true }), { num: (r) => r?.ann_return, extreme: 'max', signedColor: true }),
        ] : []),
        ...(hasM ? [
          spec('货基7日年化均值', (r) => fmtPct(r?.money_7d_yield_mean, 3), { num: (r) => r?.money_7d_yield_mean, extreme: 'max' }),
          spec('货基最新7日年化', (r) => fmtPct(r?.money_7d_yield_latest, 3), { num: (r) => r?.money_7d_yield_latest, extreme: 'max' }),
        ] : []),
        spec('同类排名', (r) => fmtRank(r?.peer_rank, r?.peer_count, r?.peer_percentile), { num: (r) => r?.peer_percentile, extreme: 'min' }),
        spec('窗口完整', (r) => (r?.is_complete === true ? '完整' : r?.is_complete === false ? '未满' : '—')),
      ]],
      ...(!isAllM ? [
        ['风险与回撤', [
          spec('最大回撤', (r) => fmtPct(r?.max_drawdown, 2), { num: (r) => r?.max_drawdown, extreme: 'max', signedColor: true }),
          spec('当前回撤', (r) => fmtPct(r?.current_drawdown, 2), { num: (r) => r?.current_drawdown, extreme: 'max', signedColor: true }),
          spec('年化波动率', (r) => fmtPct(r?.volatility, 2), { num: (r) => r?.volatility, extreme: 'min' }),
          spec('下行波动率', (r) => fmtPct(r?.downside_vol, 2), { num: (r) => r?.downside_vol, extreme: 'min' }),
        ]] as [string, MatrixRowSpec[]],
        ['风险收益比（扣 Shibor 3M）', [
          spec('夏普比率', (r) => fmtRatio(r?.sharpe, 2), { num: (r) => r?.sharpe, extreme: 'max' }),
          spec('索提诺比率', (r) => fmtRatio(r?.sortino, 2), { num: (r) => r?.sortino, extreme: 'max' }),
          spec('卡玛比率', (r) => fmtRatio(r?.calmar, 2), { num: (r) => r?.calmar, extreme: 'max' }),
        ]] as [string, MatrixRowSpec[]],
        ['固定参考基准相对指标', [
          spec('参考基准', (r) => (r?.benchmark_code ? idxMap[r.benchmark_code] || r.benchmark_code : '—')),
          spec('Alpha（年化）', (r) => fmtPct(r?.alpha, 2, { signed: true }), { num: (r) => r?.alpha, extreme: 'max', signedColor: true }),
          spec('Beta', (r) => fmtRatio(r?.beta, 2)),
          spec('跟踪误差', (r) => fmtPct(r?.tracking_error, 2), { num: (r) => r?.tracking_error, extreme: 'min' }),
          spec('信息比率', (r) => fmtRatio(r?.info_ratio, 2), { num: (r) => r?.info_ratio, extreme: 'max' }),
          spec('月度胜率', (r) => fmtPct(r?.monthly_win_rate, 1), { num: (r) => r?.monthly_win_rate, extreme: 'max' }),
        ]] as [string, MatrixRowSpec[]],
      ] : []),
      ['费率、持仓与经理', [
        spec(
          '综合年费率',
          (r) => (isValidNum(r?.total_fee_rate_pct) ? `${r!.total_fee_rate_pct!.toFixed(2)}%${r?.sales_fee_known ? '' : '*'}` : '—'),
          { num: (r) => r?.total_fee_rate_pct, extreme: 'min' },
        ),
        ...(!isAllM ? [spec('前十大持仓占比', (r) => fmtPct(r?.top10_holding_ratio, 2))] : []),
        spec('现任经理任期', (r) => (isValidNum(r?.mgr_tenure_years) ? `${r!.mgr_tenure_years!.toFixed(2)} 年` : '—'), { num: (r) => r?.mgr_tenure_years, extreme: 'max' }),
      ]],
    ];
  }, [data, codes, idxMap]);

  const visibleSections = useMemo<[string, MatrixRowSpec[]][]>(() => {
    if (!matrixCompact) return matrixSections;
    return matrixSections
      .map(([sec, rows]) => [sec, rows.filter((r) => CORE_MATRIX_LABELS.has(r.label))] as [string, MatrixRowSpec[]])
      .filter(([, rows]) => rows.length > 0);
  }, [matrixSections, matrixCompact]);

  if (!matrixSections.length) return null;

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] overflow-hidden shadow-[var(--shadow-xs)]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
        <div>
          <h3 className="text-[13.5px] font-bold text-[var(--ink-primary)]">
            指标横向对照矩阵（{windowLabel}）
          </h3>
          <p className="text-[11px] text-[var(--ink-muted)]">
            浅蓝底纹 = 该行数学极值（仅供快速扫读，绝非综合评分） · 年费率带 * 表示暂未含销售服务费
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="inline-flex items-center rounded-lg bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)] text-[11px]">
            <button
              type="button"
              onClick={() => setMatrixCompact(true)}
              className={`rounded-md px-2 py-0.5 font-semibold transition-all ${
                matrixCompact ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              }`}
            >
              核心指标
            </button>
            <button
              type="button"
              onClick={() => setMatrixCompact(false)}
              className={`rounded-md px-2 py-0.5 font-semibold transition-all ${
                !matrixCompact ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              }`}
            >
              全部维度
            </button>
          </div>
          <button
            type="button"
            onClick={() => {
              const hdr = ['分组', '指标', ...codes.map((c) => `${c} ${fullNames[c] || ''}`.trim())];
              const rows: string[][] = [];
              for (const [sn, rs] of matrixSections) {
                for (const r of rs) rows.push([sn, r.label, ...r.texts]);
              }
              downloadCsv(`finbase_compare_${snapshotDate}_${metricWin}.csv`, hdr, rows);
            }}
            className="flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
          >
            <Download className="h-3.5 w-3.5" />
            <span>导出 CSV</span>
          </button>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="cmp-matrix tabular-nums">
          <thead>
            <tr>
              <th>指标维度</th>
              {codes.map((c, idx) => {
                const full = fullNames[c] || c;
                return (
                  <th key={c} title={`${full} (${c})`}>
                    <button
                      type="button"
                      onClick={() => onInspectFund(c)}
                      className="inline-flex flex-col items-end text-right hover:text-[var(--accent)]"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <span className="h-2 w-2 rounded-full shrink-0" style={{ background: cp.series[idx % cp.series.length] }} />
                        <span>{truncateName(full, wide ? 12 : 9)}</span>
                      </span>
                      <span className="font-mono-num text-[10px] font-normal text-[var(--ink-muted)]">{c}</span>
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {visibleSections.map(([secName, rows]) => (
              <Fragment key={`sec-${secName}`}>
                <tr className="sec-row">
                  <td colSpan={codes.length + 1}>{secName}</td>
                </tr>
                {rows.map((r) => {
                  const best = findBestIndices(r);
                  return (
                    <tr key={`${secName}-${r.label}`}>
                      <td>{r.label}</td>
                      {r.texts.map((txt, i) => {
                        const numV = r.nums?.[i];
                        const color = r.signedColor && isValidNum(numV)
                          ? toneColorVar(valueTone(numV))
                          : txt === '—' ? 'var(--ink-faint)' : undefined;
                        return (
                          <td
                            key={i}
                            className={`text-right ${best.has(i) ? 'is-best' : ''}`}
                            style={color ? { color } : undefined}
                          >
                            {txt}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
