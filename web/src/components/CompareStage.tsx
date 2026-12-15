import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Info,
  Maximize2,
  Minimize2,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { getChartPalette } from '../lib/chartTheme';
import { COMPARE_RANGES, isValidNum, truncateName } from '../lib/format';
import type { CompareOverlapResponse, CompareResponse, MetaResponse } from '../types';
import { EChart } from './EChart';
import {
  buildCorrHeatmapOption,
  buildDdCompareOption,
  buildMoneyOverlayOption,
  buildNavOverlayOption,
  buildRiskScatterOption,
  buildYearlyCompareOption,
} from './compare/compareCharts';
import { CompareMetricsMatrix } from './compare/CompareMetricsMatrix';
import { CompareOverlapPanel } from './compare/CompareOverlapPanel';

interface CompareStageProps {
  codes: string[];
  nameMap: Record<string, string>;
  snapshotDate: string;
  defaultWindow: string;
  meta: MetaResponse;
  wide: boolean;
  dark: boolean;
  onRemoveCode: (code: string) => void;
  onInspectFund: (code: string) => void;
  onOpenStock: (symbol: string, stockName?: string | null) => void;
  onApplyPreset: (codes: string[]) => void;
  onBackDetail: () => void;
  onToggleWide: () => void;
}

const COMPARE_PRESET_TO_WIN: Record<string, string> = {
  '近1月': '1m', '近3月': '3m', '近6月': '6m', '今年以来': 'ytd',
  '近1年': '1y', '近3年': '3y', '近5年': '5y', '全部': 'inception',
};

type CmpChartTab = 'nav' | 'dd' | 'yearly' | 'corr' | 'overlap';

export function CompareStage({
  codes,
  nameMap,
  snapshotDate,
  defaultWindow,
  meta,
  wide,
  dark,
  onRemoveCode,
  onInspectFund,
  onOpenStock,
  onApplyPreset,
  onBackDetail,
  onToggleWide,
}: CompareStageProps) {
  const [metricWin, setMetricWin] = useState(defaultWindow || '3y');
  const [navType, setNavType] = useState<'adj_nav' | 'unit_nav' | 'accum_nav'>('adj_nav');
  const [bmk, setBmk] = useState('000300.SH');
  const [preset, setPreset] = useState('近3年');
  const [yMode, setYMode] = useState<'pct' | 'norm'>('pct');
  const [commonStart, setCommonStart] = useState(true);
  const [logScale, setLogScale] = useState(false);
  const [startDate, setStartDate] = useState('2023-12-01');
  const [endDate, setEndDate] = useState(snapshotDate || '2026-12-02');
  const [chartTab, setChartTab] = useState<CmpChartTab>('nav');
  const [scatterX, setScatterX] = useState<'vol' | 'mdd'>('vol');

  const [data, setData] = useState<CompareResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [overlap, setOverlap] = useState<CompareOverlapResponse | null>(null);
  const [ovpLoading, setOvpLoading] = useState(false);

  const cp = useMemo(() => getChartPalette(dark), [dark]);
  const idxMap = useMemo(() => Object.fromEntries(meta.indices.map((x) => [x.ts_code, x.name])), [meta.indices]);

  useEffect(() => {
    if (!codes.length) {
      setData(null);
      setErr(null);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    setErr(null);
    api
      .compare(
        {
          codes, snapshotDate: snapshotDate || undefined, window: metricWin, navType, benchmark: bmk,
          preset, commonStart,
          startDate: preset === '自定义' ? startDate : undefined,
          endDate: preset === '自定义' ? endDate : undefined,
        },
        ctrl.signal,
      )
      .then((res) => setData(res))
      .catch((e) => { if ((e as Error).name !== 'AbortError') setErr((e as Error).message); })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => ctrl.abort();
  }, [codes, snapshotDate, metricWin, navType, bmk, preset, commonStart, startDate, endDate]);

  const codesKey = codes.join(',');
  useEffect(() => { setOverlap(null); }, [codesKey]);

  useEffect(() => {
    if (chartTab !== 'overlap' || codes.length < 2) return;
    if (overlap && overlap.codes.join(',') === codesKey) return;
    const ctrl = new AbortController();
    setOvpLoading(true);
    api
      .compareOverlap(codes, ctrl.signal)
      .then((res) => setOverlap(res))
      .catch(() => {})
      .finally(() => { if (!ctrl.signal.aborted) setOvpLoading(false); });
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chartTab, codesKey]);

  const fullNames = useMemo(() => {
    const m: Record<string, string> = { ...nameMap };
    for (const p of data?.profiles ?? []) {
      if (p.name) m[p.ts_code] = p.name;
    }
    return m;
  }, [nameMap, data?.profiles]);

  const bmkKey = data?.benchmark ? `BMK::${data.benchmark}` : null;
  const showPct = yMode === 'pct';

  const navOverlayOption = useMemo(
    () => buildNavOverlayOption({ data, codes, showPct, logScale, bmkKey, fullNames, wide, cp, idxMap }),
    [data, codes, showPct, logScale, bmkKey, fullNames, wide, cp, idxMap],
  );
  const moneyOverlayOption = useMemo(() => buildMoneyOverlayOption(data, codes, fullNames, cp), [data, codes, fullNames, cp]);
  const ddCompareOption = useMemo(() => buildDdCompareOption(data, codes, fullNames, cp), [data, codes, fullNames, cp]);
  const yearlyCompareOption = useMemo(() => buildYearlyCompareOption(data, codes, fullNames, cp), [data, codes, fullNames, cp]);
  const corrHeatmapOption = useMemo(() => buildCorrHeatmapOption(data?.correlation, fullNames, cp), [data?.correlation, fullNames, cp]);
  const riskScatterOption = useMemo(
    () => buildRiskScatterOption({ metrics: data?.metrics, codes, scatterX, fullNames, cp }),
    [data?.metrics, codes, scatterX, fullNames, cp],
  );

  return (
    <div className="h-full overflow-y-auto px-5 pt-5 pb-8 lg:px-7">
      <div className="mx-auto max-w-[1280px] space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onBackDetail}
              className="flex h-8.5 w-8.5 items-center justify-center rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              title="返回单基详情"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-[20px] font-bold tracking-[-0.02em] text-[var(--ink-primary)]">多基同屏对比</h1>
                <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-bold tabular-nums text-[var(--accent-ink)]">
                  {codes.length} / {meta.max_compare_funds}
                </span>
              </div>
              <p className="text-[11.5px] text-[var(--ink-muted)]">
                {wide ? '可通过底部对比坞随时增删基金或切换示例组合' : '直接点击左侧列表任意基金的 + 号，曲线与对照列实时叠加'}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onToggleWide}
            className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
          >
            {wide ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            <span>{wide ? '分栏' : '全宽'}</span>
          </button>
        </header>

        {codes.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-surface)] p-10 text-center space-y-5">
            <div>
              <Sparkles className="mx-auto h-7 w-7 text-[var(--accent)] opacity-80" />
              <h2 className="mt-2.5 text-[15px] font-bold text-[var(--ink-primary)]">对比栏为空</h2>
              <p className="mt-1 text-[12.5px] text-[var(--ink-muted)]">
                在左侧列表点击任意基金的 <strong>+</strong> 号加入对比，或直接选择一组经典示例：
              </p>
            </div>
            <div className="mx-auto grid max-w-[600px] grid-cols-1 sm:grid-cols-2 gap-2.5">
              {meta.compare_presets.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onApplyPreset(p.codes)}
                  className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)] p-3.5 text-left transition-all hover:border-[var(--accent-border)] hover:bg-[var(--accent-soft)]"
                >
                  <div className="text-[13px] font-semibold text-[var(--ink-primary)]">{p.label}</div>
                  <div className="mt-0.5 text-[11px] text-[var(--ink-muted)]">{p.desc}</div>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-3.5 shadow-[var(--shadow-xs)] space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-1.5 text-[11.5px] text-[var(--ink-muted)]">
                    <span>指标窗口</span>
                    <select
                      value={metricWin}
                      onChange={(e) => setMetricWin(e.target.value)}
                      className="rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2 py-1 text-[12px] font-medium text-[var(--ink-primary)] focus:outline-none"
                    >
                      {Object.entries(meta.window_labels).map(([k, lbl]) => (
                        <option key={k} value={k}>{lbl} ({k})</option>
                      ))}
                    </select>
                  </label>
                  {!data?.all_money && (
                    <div className="flex items-center rounded-xl bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)]">
                      {([['adj_nav', '复权 v2'], ['unit_nav', '单位'], ['accum_nav', '累计']] as const).map(([k, lbl]) => (
                        <button
                          key={k}
                          type="button"
                          onClick={() => setNavType(k)}
                          className={`rounded-[8px] px-2.5 py-1 text-[11px] font-medium transition-all ${
                            navType === k ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                          }`}
                        >
                          {lbl}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                {!data?.all_money && (
                  <select
                    value={bmk}
                    onChange={(e) => setBmk(e.target.value)}
                    aria-label="叠加参考指数"
                    className="rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] focus:outline-none"
                  >
                    <option value="none">不叠加参考指数</option>
                    {meta.indices.map((ix) => (
                      <option key={ix.ts_code} value={ix.ts_code}>+ {ix.name} ({ix.ts_code})</option>
                    ))}
                  </select>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2.5">
                <div className="flex flex-wrap items-center rounded-xl bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)]">
                  {COMPARE_RANGES.map((r) => (
                    <button
                      key={r.key}
                      type="button"
                      onClick={() => {
                        setPreset(r.key);
                        const synced = COMPARE_PRESET_TO_WIN[r.key];
                        if (synced) setMetricWin(synced);
                      }}
                      className={`rounded-[8px] px-2.5 py-1 text-[11px] font-semibold transition-all ${
                        preset === r.key ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                      }`}
                    >
                      {r.label}
                    </button>
                  ))}
                </div>
                {!data?.all_money && (
                  <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-[var(--ink-secondary)]">
                    <div className="flex items-center rounded-lg bg-[var(--bg-subtle)] p-0.5">
                      <button
                        type="button"
                        onClick={() => setYMode('pct')}
                        className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${showPct ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs' : 'text-[var(--ink-muted)]'}`}
                      >
                        收益(%)
                      </button>
                      <button
                        type="button"
                        onClick={() => setYMode('norm')}
                        className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${!showPct ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs' : 'text-[var(--ink-muted)]'}`}
                      >
                        净值=1.0
                      </button>
                    </div>
                    <label className="flex cursor-pointer items-center gap-1.5">
                      <input type="checkbox" checked={commonStart} onChange={(e) => setCommonStart(e.target.checked)} className="h-3.5 w-3.5 rounded accent-[var(--accent)]" />
                      <span>共同起点</span>
                    </label>
                    <label className={`flex cursor-pointer items-center gap-1.5 ${showPct ? 'opacity-40' : ''}`}>
                      <input type="checkbox" checked={logScale} disabled={showPct} onChange={(e) => setLogScale(e.target.checked)} className="h-3.5 w-3.5 rounded accent-[var(--accent)]" />
                      <span>对数</span>
                    </label>
                  </div>
                )}
              </div>

              {preset === '自定义' && (
                <div className="flex flex-wrap items-center gap-3 border-t border-[var(--border-subtle)] pt-2.5 text-[12px]">
                  <label className="flex items-center gap-1.5">
                    <span className="text-[var(--ink-muted)]">起始日</span>
                    <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] tabular-nums" />
                  </label>
                  <label className="flex items-center gap-1.5">
                    <span className="text-[var(--ink-muted)]">截止日</span>
                    <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] tabular-nums" />
                  </label>
                </div>
              )}
            </div>

            {err && (
              <div className="rounded-xl border border-[var(--pos-border)] bg-[var(--pos-soft)] px-3.5 py-2 text-[12px] text-[var(--pos)]">
                加载对比数据失败：{err}
              </div>
            )}
            {data?.date_order_error && (
              <div className="flex items-center gap-2 rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3.5 py-2 text-[12px] text-[var(--warn)]">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>起始日（{startDate}）不能晚于截止日（{endDate}），请重新选择日期区间。</span>
              </div>
            )}
            {data?.all_money && (
              <div className="flex items-center gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3.5 py-2 text-[12px] text-[var(--accent-ink)]">
                <Info className="h-4 w-4 shrink-0" />
                <span>所选均为货币类/短期理财债基金，已自动切换为 <strong>7 日年化收益率</strong> 叠加对比（口径见 docs/metrics.md §5）。</span>
              </div>
            )}
            {!data?.all_money && (data?.unreliable_codes?.length ?? 0) > 0 && navType === 'adj_nav' && (
              <div className="flex items-center gap-2 rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3.5 py-2 text-[12px] text-[var(--warn)]">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>以下基金为 adj_unreliable（v2 复权净值已隔离）：{data!.unreliable_codes!.join(', ')}，可切换“单位”查看原始净值。</span>
              </div>
            )}

            {data && !data.date_order_error && (
              <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(118px, 1fr))' }}>
                {codes.map((tc, idx) => {
                  const col = cp.series[idx % cp.series.length];
                  const nm = fullNames[tc] || tc;
                  const ms = data.all_money ? data.money_7d?.[tc] : null;
                  const ns = !data.all_money ? data.normalized?.[tc] : null;
                  const valText = data.all_money
                    ? ms ? `${ms.mean.toFixed(3)}%` : '—'
                    : ns ? `${ns.last_pct > 0 ? '+' : ''}${ns.last_pct.toFixed(2)}%` : '—';
                  const valColor = data.all_money
                    ? 'var(--accent-ink)'
                    : ns ? (ns.last_pct > 0 ? 'var(--pos)' : ns.last_pct < 0 ? 'var(--neg)' : 'var(--ink-primary)') : 'var(--ink-faint)';
                  return (
                    <div
                      key={tc}
                      className="group relative rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2.5 shadow-[var(--shadow-xs)] transition-colors hover:border-[var(--border-strong)]"
                      style={{ borderTopWidth: 3, borderTopColor: col }}
                      title={`${nm} (${tc})`}
                    >
                      <button
                        type="button"
                        onClick={() => onRemoveCode(tc)}
                        className="absolute top-1.5 right-1.5 rounded-md p-0.5 text-[var(--ink-faint)] opacity-0 transition-opacity group-hover:opacity-100 hover:bg-[var(--pos-soft)] hover:text-[var(--pos)]"
                        aria-label={`移出 ${tc}`}
                      >
                        <X className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onInspectFund(tc)}
                        className="block w-full pr-4 text-left truncate text-[12px] font-semibold text-[var(--ink-primary)] hover:text-[var(--accent)]"
                      >
                        {truncateName(nm, 11)}
                      </button>
                      <div className="font-mono-num text-[10.5px] text-[var(--ink-muted)]">{tc}</div>
                      <div className="mt-1 flex items-baseline justify-between gap-1">
                        <span className="text-[18px] font-bold tabular-nums leading-tight" style={{ color: valColor }}>{valText}</span>
                        {!data.all_money && isValidNum(data.drawdowns?.[tc]?.mdd) ? (
                          <span className="text-[10.5px] font-semibold tabular-nums text-[var(--neg)]" title="对齐区间内最大回撤">
                            撤 {data.drawdowns![tc].mdd!.toFixed(1)}%
                          </span>
                        ) : (
                          <span className="text-[10px] text-[var(--ink-faint)]">{data.all_money ? '区间均值' : '区间累计'}</span>
                        )}
                      </div>
                    </div>
                  );
                })}

                {!data.all_money && bmkKey && data.normalized?.[bmkKey] && (
                  <div
                    className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-subtle)]/40 px-3 py-2.5"
                    style={{ borderTopWidth: 3, borderTopStyle: 'solid', borderTopColor: cp.bmk }}
                  >
                    <div className="truncate text-[12px] font-semibold text-[var(--ink-secondary)]">
                      {idxMap[data.benchmark!] || data.benchmark}
                    </div>
                    <div className="text-[10.5px] text-[var(--ink-muted)]">参考指数 · {data.benchmark}</div>
                    <div className="mt-1 text-[18px] font-bold tabular-nums leading-tight text-[var(--ink-secondary)]">
                      {data.normalized[bmkKey].last_pct > 0 ? '+' : ''}
                      {data.normalized[bmkKey].last_pct.toFixed(2)}%
                    </div>
                  </div>
                )}
              </div>
            )}

            {data && !data.date_order_error && (
              <div className="surface-card rounded-2xl p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
                  <div className="flex flex-wrap items-center gap-1">
                    {(data.all_money
                      ? ([['nav', '7日年化叠加'], ['yearly', '逐年7日年化']] as const)
                      : ([['nav', '归一化走势'], ['dd', '动态回撤对比'], ['yearly', '逐年收益对比'], ['corr', '相关性与风险分布'], ['overlap', '重仓重合度']] as const)
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setChartTab(k)}
                        className={`rounded-lg px-3 py-1 text-[12px] font-semibold transition-colors ${
                          (data.all_money && (chartTab === 'dd' || chartTab === 'corr' || chartTab === 'overlap') ? 'nav' : chartTab) === k
                            ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                            : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                  {chartTab === 'overlap' ? (
                    <span className="text-[11px] text-[var(--ink-muted)]">
                      基于各基金最新前十大重仓股 · 重合权重 = Σ min(wᵢ, wⱼ)
                    </span>
                  ) : (
                    data.eff_start && data.eff_end && (
                      <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                        对齐区间 {data.eff_start} ~ {data.eff_end}（真实净值日，不前向填充）
                      </span>
                    )
                  )}
                </div>

                <div className={loading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
                  {data.all_money ? (
                    chartTab === 'yearly'
                      ? <EChart option={yearlyCompareOption} height={wide ? 370 : 320} />
                      : <EChart option={moneyOverlayOption} height={wide ? 395 : 340} />
                  ) : chartTab === 'nav' ? (
                    <EChart option={navOverlayOption} height={wide ? 410 : 350} />
                  ) : chartTab === 'dd' ? (
                    <EChart option={ddCompareOption} height={wide ? 360 : 310} />
                  ) : chartTab === 'overlap' ? (
                    <CompareOverlapPanel
                      codesCount={codes.length}
                      overlap={overlap}
                      loading={ovpLoading}
                      fullNames={fullNames}
                      cp={cp}
                      dark={dark}
                      onOpenStock={onOpenStock}
                    />
                  ) : chartTab === 'corr' ? (
                    <div className={`grid gap-4 ${wide ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
                      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)]/40 p-3.5">
                        <div className="mb-1.5 flex items-baseline justify-between gap-2">
                          <h4 className="text-[12.5px] font-bold text-[var(--ink-primary)]">日收益相关系数矩阵 (Pearson)</h4>
                          <span className="text-[10.5px] text-[var(--ink-muted)]">越接近 1 同涨同跌 · 越接近 0 越分散</span>
                        </div>
                        {data.correlation && data.correlation.codes.length >= 2 ? (
                          <EChart option={corrHeatmapOption} height={290} />
                        ) : (
                          <div className="flex h-[240px] items-center justify-center text-[12px] text-[var(--ink-muted)]">
                            需至少 2 只具备有效净值序列的基金方可计算相关性
                          </div>
                        )}
                      </div>
                      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-hover)]/40 p-3.5">
                        <div className="mb-1.5 flex items-center justify-between gap-2">
                          <h4 className="text-[12.5px] font-bold text-[var(--ink-primary)]">
                            风险-收益分布（{meta.window_labels[metricWin] ?? metricWin}）
                          </h4>
                          <div className="flex items-center rounded-lg bg-[var(--bg-subtle)] p-0.5 text-[10.5px]">
                            <button
                              type="button"
                              onClick={() => setScatterX('vol')}
                              className={`rounded-md px-2 py-0.5 font-medium ${scatterX === 'vol' ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs' : 'text-[var(--ink-muted)]'}`}
                            >
                              波动率
                            </button>
                            <button
                              type="button"
                              onClick={() => setScatterX('mdd')}
                              className={`rounded-md px-2 py-0.5 font-medium ${scatterX === 'mdd' ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs' : 'text-[var(--ink-muted)]'}`}
                            >
                              最大回撤
                            </button>
                          </div>
                        </div>
                        {(data.metrics ?? []).some((m) => isValidNum(m.ann_return) && isValidNum(m.volatility)) ? (
                          <EChart option={riskScatterOption} height={290} />
                        ) : (
                          <div className="flex h-[240px] items-center justify-center text-[12px] text-[var(--ink-muted)]">
                            当前窗口不足 1 年（无年化收益），请切至 1 年以上窗口查看散点分布
                          </div>
                        )}
                      </div>
                    </div>
                  ) : (
                    <EChart option={yearlyCompareOption} height={wide ? 360 : 310} />
                  )}
                </div>
              </div>
            )}

            <CompareMetricsMatrix
              data={data}
              codes={codes}
              fullNames={fullNames}
              idxMap={idxMap}
              snapshotDate={snapshotDate}
              metricWin={metricWin}
              windowLabel={meta.window_labels[metricWin] ?? metricWin}
              wide={wide}
              cp={cp}
              onInspectFund={onInspectFund}
            />
          </>
        )}
      </div>
    </div>
  );
}
