import { Fragment, useEffect, useMemo, useState } from 'react';
import type { EChartsCoreOption } from 'echarts';
import {
  AlertTriangle,
  ArrowLeft,
  Download,
  Info,
  Maximize2,
  Minimize2,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { baseTooltip, getChartPalette, MONO_AXIS_FONT } from '../lib/chartTheme';
import {
  COMPARE_RANGES,
  downloadCsv,
  escapeHtml,
  fmtPct,
  fmtRank,
  fmtRatio,
  fmtYi,
  isValidNum,
  shortFundType,
  toneColorVar,
  truncateName,
  valueTone,
} from '../lib/format';
import type { CompareResponse, MetaResponse } from '../types';
import { EChart } from './EChart';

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
  onApplyPreset: (codes: string[]) => void;
  onBackDetail: () => void;
  onToggleWide: () => void;
}

type CmpChartTab = 'nav' | 'dd' | 'yearly' | 'corr';

interface MatrixRowSpec {
  label: string;
  texts: string[];
  nums?: (number | null | undefined)[];
  extreme?: 'max' | 'min';
  signedColor?: boolean;
}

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
          codes,
          snapshotDate: snapshotDate || undefined,
          window: metricWin,
          navType,
          benchmark: bmk,
          preset,
          commonStart,
          startDate: preset === '自定义' ? startDate : undefined,
          endDate: preset === '自定义' ? endDate : undefined,
        },
        ctrl.signal,
      )
      .then((res) => setData(res))
      .catch((e) => {
        if ((e as Error).name !== 'AbortError') setErr((e as Error).message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [codes, snapshotDate, metricWin, navType, bmk, preset, commonStart, startDate, endDate]);

  const fullNames = useMemo(() => {
    const m: Record<string, string> = { ...nameMap };
    for (const p of data?.profiles ?? []) {
      if (p.name) m[p.ts_code] = p.name;
    }
    return m;
  }, [nameMap, data?.profiles]);

  const bmkKey = data?.benchmark ? `BMK::${data.benchmark}` : null;
  const showPct = yMode === 'pct';

  // Time-axis ECharts overlay (strictly plots on each fund's own real NAV dates — ZERO forward-filling!)
  const navOverlayOption = useMemo<EChartsCoreOption>(() => {
    if (!data || data.all_money || !data.normalized) return {};
    const keys = Object.keys(data.normalized);
    if (!keys.length) return {};

    const series: Record<string, unknown>[] = [];
    codes.forEach((tc, idx) => {
      const s = data.normalized?.[tc];
      if (!s || !s.d.length) return;
      const vals = showPct ? s.pct : s.norm;
      const label = `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, wide ? 10 : 7)}`;
      series.push({
        name: label,
        type: 'line',
        showSymbol: false,
        lineStyle: { color: cp.series[idx % cp.series.length], width: 2 },
        itemStyle: { color: cp.series[idx % cp.series.length] },
        data: s.d.map((dt, i) => [dt, vals[i]]),
      });
    });

    if (bmkKey && data.normalized[bmkKey]?.d.length) {
      const bs = data.normalized[bmkKey];
      const vals = showPct ? bs.pct : bs.norm;
      const bLbl = `指数 · ${idxMap[data.benchmark!] || data.benchmark}`;
      series.push({
        name: bLbl,
        type: 'line',
        showSymbol: false,
        lineStyle: { color: cp.bmk, width: 1.4, type: 'dashed' },
        itemStyle: { color: cp.bmk },
        data: bs.d.map((dt, i) => [dt, vals[i]]),
      });
    }

    return {
      animationDuration: 320,
      grid: { left: 54, right: 18, top: 38, bottom: 48 },
      legend: {
        type: 'scroll',
        top: 0,
        left: 0,
        right: 0,
        icon: 'roundRect',
        itemWidth: 12,
        itemHeight: 3,
        textStyle: { color: cp.inkSecondary, fontSize: 11 },
      },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        confine: true,
        axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
        formatter: (params: unknown) => {
          const arr = (params as { seriesName: string; color: string; value: [string, number] }[])
            .filter((p) => p?.value && isValidNum(p.value[1]))
            .sort((a, b) => b.value[1] - a.value[1]);
          if (!arr.length) return '';
          let h = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:5px;">${escapeHtml(String(arr[0].value[0]).slice(0, 10))}</div>`;
          for (const p of arr) {
            const v = p.value[1];
            const txt = showPct ? `${v > 0 ? '+' : ''}${v.toFixed(2)}%` : v.toFixed(4);
            h += `<div style="display:flex;align-items:center;justify-content:space-between;gap:14px;margin:2px 0;font-size:11.5px;">
              <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${p.color};margin-right:6px;"></span>${escapeHtml(p.seriesName)}</span>
              <strong>${txt}</strong>
            </div>`;
          }
          return h;
        },
      },
      xAxis: {
        type: 'time',
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT },
      },
      yAxis: {
        type: !showPct && logScale ? 'log' : 'value',
        scale: true,
        splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: {
          color: cp.axis,
          ...MONO_AXIS_FONT,
          formatter: (v: number) => (showPct ? `${v > 0 ? '+' : ''}${v.toFixed(0)}%` : v.toFixed(2)),
        },
      },
      dataZoom: [
        { type: 'inside', filterMode: 'none' },
        {
          type: 'slider',
          height: 18,
          bottom: 4,
          borderColor: 'transparent',
          backgroundColor: cp.grid,
          fillerColor: cp.accentAreaTop,
          showDetail: false,
        },
      ],
      series,
    };
  }, [data, codes, showPct, logScale, bmkKey, fullNames, wide, cp, idxMap]);

  // All-money 7d yield overlay option
  const moneyOverlayOption = useMemo<EChartsCoreOption>(() => {
    if (!data?.all_money || !data.money_7d) return {};
    const series = codes
      .map((tc, idx) => {
        const s = data.money_7d?.[tc];
        if (!s || !s.d.length) return null;
        return {
          name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 8)}`,
          type: 'line',
          showSymbol: false,
          lineStyle: { color: cp.series[idx % cp.series.length], width: 2 },
          itemStyle: { color: cp.series[idx % cp.series.length] },
          data: s.d.map((dt, i) => [dt, s.y7[i]]),
        };
      })
      .filter(Boolean);
    return {
      animationDuration: 300,
      grid: { left: 52, right: 18, top: 38, bottom: 44 },
      legend: { type: 'scroll', top: 0, left: 0, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        confine: true,
        formatter: (params: unknown) => {
          const arr = (params as { seriesName: string; color: string; value: [string, number] }[])
            .filter((p) => p?.value && isValidNum(p.value[1]))
            .sort((a, b) => b.value[1] - a.value[1]);
          if (!arr.length) return '';
          let h = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:4px;">${escapeHtml(String(arr[0].value[0]).slice(0, 10))}</div>`;
          for (const p of arr) {
            h += `<div style="display:flex;justify-content:space-between;gap:14px;font-size:11.5px;">
              <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${p.color};margin-right:6px;"></span>${escapeHtml(p.seriesName)}</span>
              <strong>${p.value[1].toFixed(3)}%</strong>
            </div>`;
          }
          return h;
        },
      },
      xAxis: { type: 'time', axisLine: { lineStyle: { color: cp.grid } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
      yAxis: {
        type: 'value',
        scale: true,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(2)}%` },
      },
      dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', showDetail: false }],
      series,
    };
  }, [data, codes, fullNames, cp]);

  // Multi-fund drawdown overlay option
  const ddCompareOption = useMemo<EChartsCoreOption>(() => {
    if (!data?.drawdowns) return {};
    const series = codes
      .map((tc, idx) => {
        const s = data.drawdowns?.[tc];
        if (!s || !s.d.length) return null;
        return {
          name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 8)}`,
          type: 'line',
          showSymbol: false,
          lineStyle: { color: cp.series[idx % cp.series.length], width: 1.75 },
          itemStyle: { color: cp.series[idx % cp.series.length] },
          data: s.d.map((dt, i) => [dt, s.dd[i]]),
        };
      })
      .filter(Boolean);
    return {
      animationDuration: 280,
      grid: { left: 52, right: 18, top: 38, bottom: 30 },
      legend: { type: 'scroll', top: 0, left: 0, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        confine: true,
        formatter: (params: unknown) => {
          const arr = (params as { seriesName: string; color: string; value: [string, number] }[])
            .filter((p) => p?.value && isValidNum(p.value[1]))
            .sort((a, b) => b.value[1] - a.value[1]);
          if (!arr.length) return '';
          let h = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:4px;">${escapeHtml(String(arr[0].value[0]).slice(0, 10))}</div>`;
          for (const p of arr) {
            h += `<div style="display:flex;justify-content:space-between;gap:14px;font-size:11.5px;">
              <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${p.color};margin-right:6px;"></span>${escapeHtml(p.seriesName)}</span>
              <strong>${p.value[1].toFixed(2)}%</strong>
            </div>`;
          }
          return h;
        },
      },
      xAxis: { type: 'time', axisLine: { lineStyle: { color: cp.grid } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
      yAxis: {
        type: 'value',
        max: 0,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(0)}%` },
      },
      series,
    };
  }, [data, codes, fullNames, cp]);

  // Multi-fund grouped yearly bar option (recent 10 years)
  const yearlyCompareOption = useMemo<EChartsCoreOption>(() => {
    const yr = data?.yearly ?? [];
    if (!yr.length) return {};
    const isM = Boolean(data?.all_money);
    const col = isM ? 'money_7d_yield_mean' : 'total_return';
    const valid = yr.filter((r) => isValidNum(r[col]));
    const years = Array.from(new Set(valid.map((r) => r.year))).sort((a, b) => a - b).slice(-10);
    if (!years.length) return {};

    const lookup = new Map<string, number>();
    for (const r of valid) {
      if (r.ts_code) lookup.set(`${r.ts_code}|${r.year}`, Number(((r[col] as number) * 100).toFixed(2)));
    }

    return {
      animationDuration: 280,
      grid: { left: 48, right: 16, top: 38, bottom: 28 },
      legend: { type: 'scroll', top: 0, left: 0, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
      tooltip: { ...baseTooltip(cp), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: {
        type: 'category',
        data: years.map(String),
        axisLine: { lineStyle: { color: cp.zeroLine } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` },
      },
      series: codes.map((tc, idx) => ({
        name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 7)}`,
        type: 'bar',
        barMaxWidth: 20,
        itemStyle: { color: cp.series[idx % cp.series.length], borderRadius: [3, 3, 0, 0], opacity: 0.88 },
        data: years.map((y) => lookup.get(`${tc}|${y}`) ?? null),
      })),
    };
  }, [data, codes, fullNames, cp]);

  // Pairwise daily-return Pearson correlation heatmap option
  const corrHeatmapOption = useMemo<EChartsCoreOption>(() => {
    const corr = data?.correlation;
    if (!corr || corr.codes.length < 2) return {};
    const labels = corr.codes.map((c) => `${c.split('.')[0]} ${truncateName(fullNames[c] || c, 5)}`);
    const cells: [number, number, number | string, number][] = [];
    for (let i = 0; i < corr.codes.length; i++) {
      for (let j = 0; j < corr.codes.length; j++) {
        const v = corr.matrix[i]?.[j];
        const ov = corr.overlap_days[i]?.[j] ?? 0;
        cells.push([j, i, isValidNum(v) ? v : '-', ov]);
      }
    }
    return {
      animationDuration: 260,
      grid: { left: 12, right: 16, top: 14, bottom: 30, containLabel: true },
      tooltip: {
        ...baseTooltip(cp),
        formatter: (p: unknown) => {
          const val = (p as { value?: [number, number, number | string, number] })?.value;
          if (!val) return '';
          const ci = corr.codes[val[1]];
          const cj = corr.codes[val[0]];
          const r = val[2];
          return `<div style="font-weight:600;margin-bottom:3px;">${escapeHtml(truncateName(fullNames[ci] || ci, 10))} × ${escapeHtml(truncateName(fullNames[cj] || cj, 10))}</div>
            <div>日收益相关系数：<strong>${typeof r === 'number' ? r.toFixed(3) : '样本不足'}</strong></div>
            <div style="font-size:11px;color:${cp.inkMuted}">共同交易日：${val[3]} 天（不前向填充）</div>`;
        },
      },
      xAxis: {
        type: 'category',
        data: labels,
        splitArea: { show: false },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: cp.inkSecondary, fontSize: 10.5, interval: 0, rotate: labels.length >= 4 ? 15 : 0 },
      },
      yAxis: {
        type: 'category',
        data: labels,
        inverse: true,
        splitArea: { show: false },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: cp.inkSecondary, fontSize: 10.5 },
      },
      visualMap: {
        min: -1,
        max: 1,
        show: false,
        inRange: {
          color: cp.dark
            ? ['#065F46', '#0F766E', '#1E293B', '#1E3A5F', '#2563EB', '#991B1B']
            : ['#A7F3D0', '#ECFDF5', '#F8FAFC', '#EFF6FF', '#BFDBFE', '#FCA5A5'],
        },
      },
      series: [{
        type: 'heatmap',
        data: cells,
        itemStyle: { borderColor: cp.surface, borderWidth: 3, borderRadius: 6 },
        label: {
          show: true,
          fontSize: 11.5,
          fontWeight: 700,
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          color: cp.inkPrimary,
          formatter: (p: { value: [number, number, number | string] }) =>
            typeof p.value[2] === 'number' ? p.value[2].toFixed(2) : '—',
        },
      }],
    };
  }, [data?.correlation, fullNames, cp]);

  // Risk-Return 2D Scatter option (X = Annualized Vol or Max Drawdown magnitude, Y = Annualized Return)
  const riskScatterOption = useMemo<EChartsCoreOption>(() => {
    const mets = data?.metrics ?? [];
    if (!mets.length) return {};
    const byC = Object.fromEntries(mets.map((m) => [m.ts_code, m]));
    const pts = codes
      .map((tc, idx) => {
        const m = byC[tc];
        const y = m?.ann_return;
        const x = scatterX === 'vol' ? m?.volatility : isValidNum(m?.max_drawdown) ? Math.abs(m!.max_drawdown!) : null;
        if (!isValidNum(x) || !isValidNum(y)) return null;
        return {
          name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 6)}`,
          ts_code: tc,
          fullName: fullNames[tc] || tc,
          sharpe: m?.sharpe,
          value: [Number((x * 100).toFixed(2)), Number((y * 100).toFixed(2))],
          itemStyle: { color: cp.series[idx % cp.series.length], borderColor: cp.surface, borderWidth: 2 },
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
    if (!pts.length) return {};
    return {
      animationDuration: 280,
      grid: { left: 64, right: 44, top: 30, bottom: 46 },
      tooltip: {
        ...baseTooltip(cp),
        formatter: (p: unknown) => {
          const d0 = (p as { data?: (typeof pts)[number] })?.data;
          if (!d0) return '';
          return `<div style="font-weight:600;margin-bottom:3px;">${escapeHtml(d0.fullName)} (${d0.ts_code})</div>
            <div>年化收益：<strong style="color:${d0.value[1] >= 0 ? cp.pos : cp.neg}">${d0.value[1] > 0 ? '+' : ''}${d0.value[1].toFixed(2)}%</strong></div>
            <div>${scatterX === 'vol' ? '年化波动率' : '最大回撤幅度'}：<strong>${d0.value[0].toFixed(2)}%</strong></div>
            ${isValidNum(d0.sharpe) ? `<div style="font-size:11px;color:${cp.inkSecondary}">夏普比率：${d0.sharpe.toFixed(2)}</div>` : ''}`;
        },
      },
      xAxis: {
        type: 'value',
        min: (v: { min: number; max: number }) => Math.max(0, Math.floor(v.min - Math.max(2, (v.max - v.min) * 0.22))),
        max: (v: { min: number; max: number }) => Math.ceil(v.max + Math.max(2, (v.max - v.min) * 0.22)),
        name: scatterX === 'vol' ? '年化波动率 (%)' : '最大回撤幅度 (%)',
        nameLocation: 'middle',
        nameGap: 26,
        nameTextStyle: { color: cp.inkMuted, fontSize: 10.5 },
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` },
      },
      yAxis: {
        type: 'value',
        min: (v: { min: number; max: number }) => Math.floor(v.min - Math.max(2, (v.max - v.min) * 0.20)),
        max: (v: { min: number; max: number }) => Math.ceil(v.max + Math.max(3, (v.max - v.min) * 0.22)),
        name: '年化收益 (%)',
        nameTextStyle: { color: cp.inkMuted, fontSize: 10.5 },
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v}%` },
      },
      series: [{
        type: 'scatter',
        symbolSize: 15,
        data: pts,
        labelLayout: { moveOverlap: 'shiftY' },
        label: {
          show: true,
          position: 'top',
          distance: 6,
          fontSize: 10.5,
          fontWeight: 600,
          color: cp.inkPrimary,
          formatter: (p: { data: { name: string } }) => p.data.name,
        },
        markLine: {
          silent: true,
          symbol: 'none',
          data: [{ yAxis: 0, lineStyle: { color: cp.zeroLine, width: 1 }, label: { show: false } }],
        },
      }],
    };
  }, [data?.metrics, codes, scatterX, fullNames, cp]);

  // Grouped comparison matrix sections (objective single-row min/max extreme ONLY — zero scoring!)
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

    const raw: [string, MatrixRowSpec[]][] = [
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
    return raw;
  }, [data, codes, idxMap]);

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

  return (
    <div className="h-full overflow-y-auto px-5 pt-5 pb-8 lg:px-7">
      <div className="mx-auto max-w-[1280px] space-y-5">
        {/* Header */}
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
                <h1 className="text-[20px] font-bold tracking-[-0.02em] text-[var(--ink-primary)]">
                  多基同屏对比
                </h1>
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

        {/* Empty State with 1-click presets */}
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
            {/* Clean 2-row control ribbon — NEVER squashed! */}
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
                            navType === k
                              ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                              : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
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
                      onClick={() => setPreset(r.key)}
                      className={`rounded-[8px] px-2.5 py-1 text-[11px] font-semibold transition-all ${
                        preset === r.key
                          ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                          : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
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
                    <input
                      type="date"
                      value={startDate}
                      onChange={(e) => setStartDate(e.target.value)}
                      className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] tabular-nums"
                    />
                  </label>
                  <label className="flex items-center gap-1.5">
                    <span className="text-[var(--ink-muted)]">截止日</span>
                    <input
                      type="date"
                      value={endDate}
                      onChange={(e) => setEndDate(e.target.value)}
                      className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-[12px] tabular-nums"
                    />
                  </label>
                </div>
              )}
            </div>

            {/* Warnings / Notices */}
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

            {/* Color-coded Aligned Period Return Mini Cards */}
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
                    : ns
                      ? ns.last_pct > 0 ? 'var(--pos)' : ns.last_pct < 0 ? 'var(--neg)' : 'var(--ink-primary)'
                      : 'var(--ink-faint)';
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
                        <span className="text-[18px] font-bold tabular-nums leading-tight" style={{ color: valColor }}>
                          {valText}
                        </span>
                        <span className="text-[10px] text-[var(--ink-faint)]">
                          {data.all_money ? '区间均值' : '区间累计'}
                        </span>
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

            {/* Chart Card with tabs */}
            {data && !data.date_order_error && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
                  <div className="flex items-center gap-1">
                    {(data.all_money
                      ? ([['nav', '7日年化叠加'], ['yearly', '逐年7日年化']] as const)
                      : ([['nav', '归一化走势'], ['dd', '动态回撤对比'], ['yearly', '逐年收益对比'], ['corr', '相关性与风险分布']] as const)
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setChartTab(k)}
                        className={`rounded-lg px-3 py-1 text-[12px] font-semibold transition-colors ${
                          (data.all_money && (chartTab === 'dd' || chartTab === 'corr') ? 'nav' : chartTab) === k
                            ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                            : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                  {data.eff_start && data.eff_end && (
                    <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                      对齐区间 {data.eff_start} ~ {data.eff_end}（真实净值日，不前向填充）
                    </span>
                  )}
                </div>

                <div className={loading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
                  {data.all_money ? (
                    chartTab === 'yearly' ? (
                      <EChart option={yearlyCompareOption} height={wide ? 370 : 320} />
                    ) : (
                      <EChart option={moneyOverlayOption} height={wide ? 395 : 340} />
                    )
                  ) : chartTab === 'nav' ? (
                    <EChart option={navOverlayOption} height={wide ? 410 : 350} />
                  ) : chartTab === 'dd' ? (
                    <EChart option={ddCompareOption} height={wide ? 360 : 310} />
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

            {/* Swiss-Grid Grouped Comparison Matrix */}
            {matrixSections.length > 0 && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] overflow-hidden shadow-[var(--shadow-xs)]">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
                  <div>
                    <h3 className="text-[13.5px] font-bold text-[var(--ink-primary)]">
                      指标横向对照矩阵（{meta.window_labels[metricWin] ?? metricWin}）
                    </h3>
                    <p className="text-[11px] text-[var(--ink-muted)]">
                      浅蓝底纹 = 该行数学极值（仅供快速扫读，绝非综合评分） · 年费率带 * 表示暂未含销售服务费
                    </p>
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
                                  <span
                                    className="h-2 w-2 rounded-full shrink-0"
                                    style={{ background: cp.series[idx % cp.series.length] }}
                                  />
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
                      {matrixSections.map(([secName, rows]) => (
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
                                    : txt === '—'
                                      ? 'var(--ink-faint)'
                                      : undefined;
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
            )}
          </>
        )}
      </div>
    </div>
  );
}
