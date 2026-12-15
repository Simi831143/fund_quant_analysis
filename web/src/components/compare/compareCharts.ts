import type { EChartsCoreOption } from 'echarts';
import { baseTooltip, MONO_AXIS_FONT, type ChartPalette } from '../../lib/chartTheme';
import { escapeHtml, isValidNum, truncateName } from '../../lib/format';
import type { CompareResponse } from '../../types';

type AxisPoint = { seriesName: string; color: string; value: [string, number] };

function formatMultiSeriesTooltip(cp: ChartPalette, params: unknown, fmtVal: (v: number) => string): string {
  const arr = (params as AxisPoint[])
    .filter((p) => p?.value && isValidNum(p.value[1]))
    .sort((a, b) => b.value[1] - a.value[1]);
  if (!arr.length) return '';
  let h = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:5px;">${escapeHtml(String(arr[0].value[0]).slice(0, 10))}</div>`;
  for (const p of arr) {
    h += `<div style="display:flex;align-items:center;justify-content:space-between;gap:14px;margin:2px 0;font-size:11.5px;">
      <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${p.color};margin-right:6px;"></span>${escapeHtml(p.seriesName)}</span>
      <strong>${fmtVal(p.value[1])}</strong>
    </div>`;
  }
  return h;
}

export function buildNavOverlayOption(args: {
  data: CompareResponse | null;
  codes: string[];
  showPct: boolean;
  logScale: boolean;
  bmkKey: string | null;
  fullNames: Record<string, string>;
  wide: boolean;
  cp: ChartPalette;
  idxMap: Record<string, string>;
}): EChartsCoreOption {
  const { data, codes, showPct, logScale, bmkKey, fullNames, wide, cp, idxMap } = args;
  if (!data || data.all_money || !data.normalized || !Object.keys(data.normalized).length) return {};

  const series: Record<string, unknown>[] = [];
  codes.forEach((tc, idx) => {
    const s = data.normalized?.[tc];
    if (!s || !s.d.length) return;
    const vals = showPct ? s.pct : s.norm;
    const color = cp.series[idx % cp.series.length];
    series.push({
      name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, wide ? 10 : 7)}`,
      type: 'line',
      showSymbol: false,
      lineStyle: { color, width: 2 },
      itemStyle: { color },
      data: s.d.map((dt, i) => [dt, vals[i]]),
    });
  });

  if (bmkKey && data.normalized[bmkKey]?.d.length) {
    const bs = data.normalized[bmkKey];
    const vals = showPct ? bs.pct : bs.norm;
    series.push({
      name: `指数 · ${idxMap[data.benchmark!] || data.benchmark}`,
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
      type: 'scroll', top: 0, left: 0, right: 0, icon: 'roundRect',
      itemWidth: 12, itemHeight: 3, textStyle: { color: cp.inkSecondary, fontSize: 11 },
    },
    tooltip: {
      ...baseTooltip(cp),
      trigger: 'axis',
      confine: true,
      axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
      formatter: (params: unknown) =>
        formatMultiSeriesTooltip(cp, params, (v) => (showPct ? `${v > 0 ? '+' : ''}${v.toFixed(2)}%` : v.toFixed(4))),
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
        type: 'slider', height: 18, bottom: 4, borderColor: 'transparent',
        backgroundColor: cp.grid, fillerColor: cp.accentAreaTop, showDetail: false,
      },
    ],
    series,
  };
}

export function buildMoneyOverlayOption(
  data: CompareResponse | null,
  codes: string[],
  fullNames: Record<string, string>,
  cp: ChartPalette,
): EChartsCoreOption {
  if (!data?.all_money || !data.money_7d) return {};
  const series = codes
    .map((tc, idx) => {
      const s = data.money_7d?.[tc];
      if (!s || !s.d.length) return null;
      const color = cp.series[idx % cp.series.length];
      return {
        name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 8)}`,
        type: 'line',
        showSymbol: false,
        lineStyle: { color, width: 2 },
        itemStyle: { color },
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
      formatter: (params: unknown) => formatMultiSeriesTooltip(cp, params, (v) => `${v.toFixed(3)}%`),
    },
    xAxis: { type: 'time', axisLine: { lineStyle: { color: cp.grid } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
    yAxis: {
      type: 'value', scale: true,
      splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
      axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(2)}%` },
    },
    dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', showDetail: false }],
    series,
  };
}

export function buildDdCompareOption(
  data: CompareResponse | null,
  codes: string[],
  fullNames: Record<string, string>,
  cp: ChartPalette,
): EChartsCoreOption {
  if (!data?.drawdowns) return {};
  const series = codes
    .map((tc, idx) => {
      const s = data.drawdowns?.[tc];
      if (!s || !s.d.length) return null;
      const color = cp.series[idx % cp.series.length];
      return {
        name: `${tc.split('.')[0]} ${truncateName(fullNames[tc] || tc, 8)}`,
        type: 'line',
        showSymbol: false,
        lineStyle: { color, width: 1.75 },
        itemStyle: { color },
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
      formatter: (params: unknown) => formatMultiSeriesTooltip(cp, params, (v) => `${v.toFixed(2)}%`),
    },
    xAxis: { type: 'time', axisLine: { lineStyle: { color: cp.grid } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
    yAxis: {
      type: 'value', max: 0,
      splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
      axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(0)}%` },
    },
    series,
  };
}

export function buildYearlyCompareOption(
  data: CompareResponse | null,
  codes: string[],
  fullNames: Record<string, string>,
  cp: ChartPalette,
): EChartsCoreOption {
  const yr = data?.yearly ?? [];
  if (!yr.length) return {};
  const col = data?.all_money ? 'money_7d_yield_mean' : 'total_return';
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
      type: 'category', data: years.map(String),
      axisLine: { lineStyle: { color: cp.zeroLine } }, axisTick: { show: false },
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
}

export function buildCorrHeatmapOption(
  corr: CompareResponse['correlation'],
  fullNames: Record<string, string>,
  cp: ChartPalette,
): EChartsCoreOption {
  if (!corr || corr.codes.length < 2) return {};
  const labels = corr.codes.map((c) => `${c.split('.')[0]} ${truncateName(fullNames[c] || c, 5)}`);
  const cells: [number, number, number | string, number][] = [];
  for (let i = 0; i < corr.codes.length; i++) {
    for (let j = 0; j < corr.codes.length; j++) {
      const v = corr.matrix[i]?.[j];
      cells.push([j, i, isValidNum(v) ? v : '-', corr.overlap_days[i]?.[j] ?? 0]);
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
      type: 'category', data: labels, splitArea: { show: false }, axisLine: { show: false }, axisTick: { show: false },
      axisLabel: { color: cp.inkSecondary, fontSize: 10.5, interval: 0, rotate: labels.length >= 4 ? 15 : 0 },
    },
    yAxis: {
      type: 'category', data: labels, inverse: true, splitArea: { show: false }, axisLine: { show: false }, axisTick: { show: false },
      axisLabel: { color: cp.inkSecondary, fontSize: 10.5 },
    },
    visualMap: {
      min: -1, max: 1, show: false,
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
        show: true, fontSize: 11.5, fontWeight: 700,
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
        color: cp.inkPrimary,
        formatter: (p: { value: [number, number, number | string] }) =>
          typeof p.value[2] === 'number' ? p.value[2].toFixed(2) : '—',
      },
    }],
  };
}

export function buildRiskScatterOption(args: {
  metrics: CompareResponse['metrics'];
  codes: string[];
  scatterX: 'vol' | 'mdd';
  fullNames: Record<string, string>;
  cp: ChartPalette;
}): EChartsCoreOption {
  const { metrics, codes, scatterX, fullNames, cp } = args;
  const mets = metrics ?? [];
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
      nameLocation: 'middle', nameGap: 26, nameTextStyle: { color: cp.inkMuted, fontSize: 10.5 },
      splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
      axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` },
    },
    yAxis: {
      type: 'value',
      min: (v: { min: number; max: number }) => Math.floor(v.min - Math.max(2, (v.max - v.min) * 0.20)),
      max: (v: { min: number; max: number }) => Math.ceil(v.max + Math.max(3, (v.max - v.min) * 0.22)),
      name: '年化收益 (%)', nameTextStyle: { color: cp.inkMuted, fontSize: 10.5 },
      splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
      axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v}%` },
    },
    series: [{
      type: 'scatter', symbolSize: 15, data: pts,
      labelLayout: { moveOverlap: 'shiftY' },
      label: {
        show: true, position: 'top', distance: 6, fontSize: 10.5, fontWeight: 600,
        color: cp.inkPrimary, formatter: (p: { data: { name: string } }) => p.data.name,
      },
      markLine: {
        silent: true, symbol: 'none',
        data: [{ yAxis: 0, lineStyle: { color: cp.zeroLine, width: 1 }, label: { show: false } }],
      },
    }],
  };
}
