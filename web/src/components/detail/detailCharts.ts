import type { EChartsCoreOption } from 'echarts';
import { baseTooltip, MONO_AXIS_FONT, type ChartPalette } from '../../lib/chartTheme';
import { escapeHtml, fmtRank, isValidNum } from '../../lib/format';
import type { FundOverviewResponse, FundSeriesResponse, ScaleManagersResponse } from '../../types';

export function buildMainChartOption(args: {
  series: FundSeriesResponse | null;
  tsCode: string;
  cp: ChartPalette;
  logScale: boolean;
  showDivs: boolean;
  showMgrChanges: boolean;
  excessMode: boolean;
  overview: FundOverviewResponse | null;
  bmkPctByDate: Map<string, number>;
  idxMap: Record<string, string>;
  navType: 'adj_nav' | 'unit_nav' | 'accum_nav';
}): EChartsCoreOption {
  const { series, tsCode, cp, logScale, showDivs, showMgrChanges, excessMode, overview, bmkPctByDate, idxMap, navType } = args;
  if (!series || series.ts_code !== tsCode) return {};

  if (series.is_money) {
    const d = series.money_7d?.d ?? [];
    const y = series.money_7d?.y7 ?? [];
    const mean = y.length ? y.reduce((a, b) => a + b, 0) / y.length : 0;
    return {
      animationDuration: 280,
      grid: { left: 48, right: 16, top: 18, bottom: d.length > 160 ? 50 : 28 },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
        formatter: (params: unknown) => {
          const arr = params as { axisValueLabel?: string; value?: number }[];
          if (!arr?.length) return '';
          const p0 = arr[0];
          return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:4px;">${escapeHtml(String(p0.axisValueLabel ?? ''))}</div>
            <div style="display:flex;align-items:center;gap:8px;justify-content:space-between;">
              <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${cp.accent};margin-right:6px;"></span>7日年化</span>
              <strong style="color:${cp.accent}">${Number(p0.value).toFixed(3)}%</strong>
            </div>`;
        },
      },
      xAxis: {
        type: 'category', data: d, boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => (d.length > 500 ? v.slice(0, 7) : v.slice(2, 10)) },
      },
      yAxis: {
        type: 'value', scale: true, splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(2)}%` },
      },
      dataZoom: d.length > 160 ? [
        { type: 'inside', filterMode: 'none' },
        { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', backgroundColor: cp.grid, fillerColor: cp.accentAreaTop, handleSize: '110%', showDetail: false },
      ] : undefined,
      series: [{
        name: '7日年化', type: 'line', data: y, showSymbol: false, smooth: false,
        lineStyle: { color: cp.accent, width: 2 },
        areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: cp.accentAreaTop }, { offset: 1, color: cp.accentAreaBottom }] } },
        markLine: y.length ? {
          silent: true, symbol: 'none', lineStyle: { color: cp.amber, type: 'dotted', width: 1.2 },
          label: { formatter: `均值 ${mean.toFixed(2)}%`, position: 'insideEndTop', color: cp.amber, fontSize: 10 },
          data: [{ yAxis: mean }],
        } : undefined,
      }],
    };
  }

  const d = series.nav.d;
  const v = series.nav.v;
  if (!d.length) return {};
  const v0 = v[0] || 1;
  const lastChg = v0 > 0 ? v[v.length - 1] / v0 - 1 : 0;
  const hasBmk = Boolean(series.benchmark && series.benchmark.d.length >= 2 && !logScale);
  const isExcess = hasBmk && excessMode;

  const dSet = new Set(d);
  const findNearestDate = (target: string): string | null => {
    if (dSet.has(target)) return target;
    if (target < d[0] || target > d[d.length - 1]) return null;
    let lo = 0, hi = d.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (d[mid] < target) lo = mid + 1;
      else hi = mid;
    }
    return d[lo] ?? null;
  };

  const divMarks = showDivs && overview?.dividends.length
    ? overview.dividends.filter((dv) => dv.ex_date && dSet.has(dv.ex_date)).slice(0, 30).map((dv) => ({ xAxis: dv.ex_date!, label: { show: false } }))
    : [];

  const mgrMarks = showMgrChanges && overview?.manager_changes?.length
    ? overview.manager_changes
        .map((mc) => ({ mapped: findNearestDate(mc.date), names: mc.names }))
        .filter((x): x is { mapped: string; names: string[] } => x.mapped !== null)
        .slice(-15)
        .map((x) => ({
          xAxis: x.mapped,
          lineStyle: { color: cp.dark ? '#A78BFA' : '#7C3AED', type: 'dashed', width: 1.2, opacity: 0.85 },
          label: { show: true, formatter: x.names[0], position: 'insideEndTop', fontSize: 9.5, color: cp.dark ? '#C4B5FD' : '#6D28D9', distance: 4 },
        }))
    : [];

  const bmkName = series.benchmark ? idxMap[series.benchmark.ts_code] || series.benchmark.ts_code : '';

  if (isExcess) {
    const relVals: (number | null)[] = d.map((dt, i) => {
      const bp = bmkPctByDate.get(dt);
      if (bp === undefined || v0 <= 0) return null;
      const rb = 1 + bp / 100;
      return rb <= 0 ? null : Number((((v[i] / v0) / rb - 1) * 100).toFixed(3));
    });
    const lastRel = [...relVals].reverse().find((x): x is number => x !== null) ?? 0;
    const relColor = lastRel >= 0 ? cp.pos : cp.neg;
    const relTop = lastRel >= 0 ? cp.posAreaTop : cp.negAreaTop;
    const relBot = lastRel >= 0 ? cp.posAreaBottom : cp.negAreaBottom;

    return {
      animationDuration: 280,
      grid: { left: 54, right: 16, top: 30, bottom: d.length > 160 ? 50 : 28 },
      legend: { top: 0, left: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 3, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
      tooltip: {
        ...baseTooltip(cp), trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
        formatter: (params: unknown) => {
          const arr = params as { dataIndex?: number; axisValueLabel?: string }[];
          if (!arr?.length) return '';
          const idx = arr[0].dataIndex ?? 0;
          const dt = String(arr[0].axisValueLabel ?? '');
          const rv = relVals[idx];
          const fp = v0 > 0 ? (v[idx] / v0 - 1) * 100 : 0;
          const bp = bmkPctByDate.get(dt);
          return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:4px;">${escapeHtml(dt)}</div>
            <div style="margin-bottom:3px;">相对 ${escapeHtml(bmkName)} 超额：<strong style="color:${(rv ?? 0) >= 0 ? cp.pos : cp.neg}">${rv !== null ? `${rv > 0 ? '+' : ''}${rv.toFixed(2)}%` : '—'}</strong></div>
            <div style="font-size:11px;color:${cp.inkSecondary}">基金 ${fp > 0 ? '+' : ''}${fp.toFixed(2)}% · 基准 ${bp !== undefined ? `${bp > 0 ? '+' : ''}${bp.toFixed(2)}%` : '—'}</div>`;
        },
      },
      xAxis: {
        type: 'category', data: d, boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: string) => (d.length > 500 ? val.slice(0, 7) : val.slice(2, 10)) },
      },
      yAxis: {
        type: 'value', scale: true, splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: number) => `${val > 0 ? '+' : ''}${val.toFixed(0)}%` },
      },
      dataZoom: d.length > 160 ? [
        { type: 'inside', filterMode: 'none', moveOnMouseMove: false, moveOnMouseWheel: false },
        { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', backgroundColor: cp.grid, fillerColor: relTop, showDetail: false },
      ] : undefined,
      series: [{
        name: `相对 ${bmkName} 净值超额 (%)`, type: 'line', data: relVals, connectNulls: true, showSymbol: false,
        lineStyle: { color: relColor, width: 2 },
        areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: relTop }, { offset: 1, color: relBot }] } },
        markLine: {
          silent: true, symbol: 'none',
          data: [{ yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1.2 }, label: { show: false } }, ...mgrMarks],
        },
      }],
    };
  }

  const lineColor = hasBmk ? cp.accent : lastChg >= 0 ? cp.pos : cp.neg;
  const areaTop = hasBmk ? cp.accentAreaTop : lastChg >= 0 ? cp.posAreaTop : cp.negAreaTop;
  const areaBot = hasBmk ? cp.accentAreaBottom : lastChg >= 0 ? cp.posAreaBottom : cp.negAreaBottom;
  const plotFund = hasBmk ? v.map((x) => Number(((x / v0 - 1) * 100).toFixed(3))) : v;
  const bmkAligned = hasBmk ? d.map((dt) => bmkPctByDate.get(dt) ?? null) : [];

  return {
    animationDuration: 280,
    grid: { left: hasBmk ? 54 : 52, right: 16, top: hasBmk ? 30 : 16, bottom: d.length > 160 ? 50 : 28 },
    legend: hasBmk ? { top: 0, left: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 3, textStyle: { color: cp.inkSecondary, fontSize: 11 } } : undefined,
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
      formatter: (params: unknown) => {
        const arr = params as { dataIndex?: number; value?: number | null; axisValueLabel?: string }[];
        if (!arr?.length) return '';
        const idx = arr[0].dataIndex ?? 0;
        const dt = String(arr[0].axisValueLabel ?? '');
        const rawV = v[idx];
        const pctV = v0 > 0 ? (rawV / v0 - 1) * 100 : 0;
        const pctColor = pctV >= 0 ? cp.pos : cp.neg;
        let html = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:5px;">${escapeHtml(dt)}</div>`;
        html += `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:2px;">
          <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${lineColor};margin-right:6px;"></span>${escapeHtml(overview?.profile.name || tsCode)}</span>
          <strong style="color:${pctColor}">${pctV > 0 ? '+' : ''}${pctV.toFixed(2)}%</strong>
        </div>`;
        html += `<div style="display:flex;justify-content:space-between;gap:16px;font-size:11px;color:${cp.inkSecondary};margin-bottom:${hasBmk ? 4 : 0}px;">
          <span style="padding-left:13px;">${navType === 'adj_nav' ? '复权净值' : navType === 'unit_nav' ? '单位净值' : '累计净值'}</span>
          <span>${rawV.toFixed(4)}</span>
        </div>`;
        if (hasBmk && arr[1] && isValidNum(arr[1].value)) {
          const bv = arr[1].value;
          const ex = pctV - bv;
          html += `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;padding-top:3px;border-top:1px solid ${cp.grid};">
            <span style="color:${cp.inkSecondary}"><span style="display:inline-block;width:7px;height:2px;background:${cp.bmk};margin-right:6px;vertical-align:middle;"></span>${escapeHtml(bmkName)}</span>
            <span style="font-weight:600;color:${cp.inkSecondary}">${bv > 0 ? '+' : ''}${bv.toFixed(2)}%</span>
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:2px;font-size:11px;">
            <span style="color:${cp.inkMuted};padding-left:13px;">超额 (基−指)</span>
            <strong style="color:${ex >= 0 ? cp.pos : cp.neg}">${ex > 0 ? '+' : ''}${ex.toFixed(2)}%</strong>
          </div>`;
        }
        return html;
      },
    },
    xAxis: {
      type: 'category', data: d, boundaryGap: false,
      axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false },
      axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: string) => (d.length > 500 ? val.slice(0, 7) : val.slice(2, 10)) },
    },
    yAxis: {
      type: logScale ? 'log' : 'value', scale: true, splitNumber: 4,
      splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
      axisLabel: {
        color: cp.axis, ...MONO_AXIS_FONT,
        formatter: (val: number) => (hasBmk ? `${val > 0 ? '+' : ''}${val.toFixed(0)}%` : val.toFixed(val >= 10 ? 1 : 2)),
      },
    },
    dataZoom: d.length > 160 ? [
      { type: 'inside', filterMode: 'none', moveOnMouseMove: false, moveOnMouseWheel: false },
      { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', backgroundColor: cp.grid, fillerColor: areaTop, handleSize: '110%', showDetail: false },
    ] : undefined,
    series: [
      {
        name: overview?.profile.name || tsCode, type: 'line', data: plotFund, showSymbol: false,
        lineStyle: { color: lineColor, width: 2 },
        areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: areaTop }, { offset: 1, color: areaBot }] } },
        markLine: {
          silent: true, symbol: 'none',
          data: [
            ...(hasBmk ? [{ yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1 }, label: { show: false } }] : []),
            ...divMarks.map((m) => ({ ...m, lineStyle: { color: cp.amber, type: 'dotted', width: 1, opacity: 0.7 } })),
            ...mgrMarks,
          ],
        },
      },
      ...(hasBmk ? [{
        name: `${bmkName} (${series.benchmark!.ts_code})`, type: 'line', data: bmkAligned,
        connectNulls: true, showSymbol: false, lineStyle: { color: cp.bmk, width: 1.4, type: 'dashed' },
      }] : []),
    ],
  };
}

export function buildDrawdownOption(dd: FundSeriesResponse['drawdown'] | undefined, cp: ChartPalette): EChartsCoreOption {
  if (!dd || !dd.d.length) return {};
  const sum = dd.summary;
  const marks: Record<string, unknown>[] = [];
  if (sum && sum.max_drawdown < 0) {
    marks.push({
      name: '谷底', coord: [sum.trough_date, Number((sum.max_drawdown * 100).toFixed(3))],
      symbol: 'circle', symbolSize: 8,
      itemStyle: { color: cp.pos, borderColor: cp.surface, borderWidth: 1.5 },
      label: { show: true, formatter: `${(sum.max_drawdown * 100).toFixed(2)}%`, position: 'bottom', fontSize: 10, color: cp.pos, fontWeight: 600 },
    });
    if (sum.recovery_date) {
      marks.push({
        name: '修复', coord: [sum.recovery_date, 0], symbol: 'diamond', symbolSize: 7,
        itemStyle: { color: cp.accent, borderColor: cp.surface, borderWidth: 1.2 }, label: { show: false },
      });
    }
  }
  return {
    animationDuration: 260,
    grid: { left: 48, right: 16, top: 18, bottom: 26 },
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis',
      formatter: (params: unknown) => {
        const arr = params as { axisValueLabel?: string; value?: number }[];
        if (!arr?.length) return '';
        return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:2px;">${escapeHtml(String(arr[0].axisValueLabel))}</div>
          <div>动态回撤：<strong style="color:${cp.neg}">${Number(arr[0].value).toFixed(2)}%</strong></div>`;
      },
    },
    xAxis: { type: 'category', data: dd.d, boundaryGap: false, axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) } },
    yAxis: { type: 'value', max: 0, splitNumber: 3, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(0)}%` } },
    series: [{
      type: 'line', data: dd.dd, showSymbol: false, lineStyle: { color: cp.neg, width: 1.5 },
      areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: 'rgba(14,122,86,0.03)' }, { offset: 1, color: cp.negAreaTop }] } },
      markPoint: marks.length ? { data: marks, silent: true } : undefined,
    }],
  };
}

export function buildRolling1yOption(r: FundSeriesResponse['rolling_1y'] | undefined, cp: ChartPalette): EChartsCoreOption {
  if (!r || !r.d.length) return {};
  return {
    animationDuration: 260,
    grid: { left: 48, right: 16, top: 18, bottom: 26 },
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis',
      formatter: (params: unknown) => {
        const arr = params as { dataIndex?: number; axisValueLabel?: string; value?: number }[];
        if (!arr?.length) return '';
        const i = arr[0].dataIndex ?? 0;
        const val = Number(arr[0].value);
        return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:2px;">${escapeHtml(r.start[i] || '')} → ${escapeHtml(String(arr[0].axisValueLabel))}</div>
          <div>滚动1年：<strong style="color:${val >= 0 ? cp.pos : cp.neg}">${val > 0 ? '+' : ''}${val.toFixed(2)}%</strong></div>`;
      },
    },
    xAxis: { type: 'category', data: r.d, boundaryGap: false, axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) } },
    yAxis: { type: 'value', splitNumber: 3, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(0)}%` } },
    series: [{
      type: 'line', data: r.r, showSymbol: false, lineStyle: { color: cp.accent, width: 1.6 },
      areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: cp.accentAreaTop }, { offset: 1, color: cp.accentAreaBottom }] } },
      markLine: {
        silent: true, symbol: 'none',
        data: [
          { yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1 }, label: { show: false } },
          ...(isValidNum(r.median) ? [{ yAxis: r.median, lineStyle: { color: cp.amber, type: 'dotted', width: 1.4 }, label: { show: false } }] : []),
        ],
      },
    }],
  };
}

export function buildYearlyOption(overview: FundOverviewResponse | null, cp: ChartPalette): EChartsCoreOption {
  if (!overview?.yearly_returns.length) return {};
  const isM = overview.profile.is_money;
  const rows = overview.yearly_returns.filter((r) => isValidNum(isM ? r.money_7d_yield_mean : r.total_return)).sort((a, b) => a.year - b.year);
  if (!rows.length) return {};
  const labels = rows.map((r) => (r.is_full_year ? `${r.year}` : `${r.year}*`));
  const showLbl = rows.length <= 18;
  const data = rows.map((r) => {
    const val = Number((((isM ? r.money_7d_yield_mean : r.total_return) ?? 0) * 100).toFixed(2));
    return {
      value: val,
      itemStyle: { color: isM ? cp.accent : val >= 0 ? cp.pos : cp.neg, opacity: r.is_full_year ? 0.88 : 0.45, borderRadius: val >= 0 ? [4, 4, 0, 0] : [0, 0, 4, 4] },
      row: r,
    };
  });
  return {
    animationDuration: 280,
    grid: { left: 46, right: 14, top: 24, bottom: rows.length > 14 ? 42 : 26 },
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: cp.grid } },
      formatter: (params: unknown) => {
        const arr = params as { data?: { value: number; row: (typeof rows)[number] } }[];
        const item = arr?.[0]?.data;
        if (!item) return '';
        const r = item.row;
        return `<div style="font-weight:600;margin-bottom:3px;">${r.year} 年${r.is_full_year ? '' : '（非完整年）'}</div>
          <div>${isM ? '7日年化均值' : '区间收益'}：<strong style="color:${isM ? cp.accent : item.value >= 0 ? cp.pos : cp.neg}">${isM ? item.value.toFixed(3) : (item.value > 0 ? '+' : '') + item.value.toFixed(2)}%</strong></div>
          ${!isM && isValidNum(r.max_drawdown) ? `<div style="font-size:11px;color:${cp.inkSecondary}">最大回撤：${(r.max_drawdown * 100).toFixed(2)}%</div>` : ''}
          <div style="font-size:11px;color:${cp.inkSecondary}">同类排名：${fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</div>`;
      },
    },
    xAxis: { type: 'category', data: labels, axisLine: { lineStyle: { color: cp.zeroLine } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, rotate: rows.length > 14 ? 35 : 0 } },
    yAxis: { type: 'value', splitNumber: 4, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` } },
    series: [{
      type: 'bar', barMaxWidth: 28, data,
      label: showLbl ? { show: true, position: 'top', fontSize: 9.5, color: cp.inkSecondary, formatter: (p: { value: number }) => (isM ? `${p.value.toFixed(2)}%` : `${p.value > 0 ? '+' : ''}${p.value.toFixed(0)}%`) } : undefined,
    }],
  };
}

export function buildEtfPremOption(ep: FundSeriesResponse['etf_premium'] | undefined, cp: ChartPalette): EChartsCoreOption {
  if (!ep || !ep.d.length) return {};
  return {
    animationDuration: 240,
    grid: { left: 48, right: 16, top: 14, bottom: 26 },
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis',
      formatter: (params: unknown) => {
        const arr = params as { dataIndex?: number }[];
        const i = arr?.[0]?.dataIndex ?? 0;
        const pv = ep.prem_pct[i];
        return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:3px;">${escapeHtml(ep.d[i])}</div>
          <div>折溢价率：<strong style="color:${pv >= 0 ? cp.pos : cp.neg}">${pv > 0 ? '+' : ''}${pv.toFixed(2)}%</strong></div>
          <div style="font-size:11px;color:${cp.inkSecondary}">收盘 ${ep.close[i].toFixed(4)} / 净值 ${ep.unit_nav[i].toFixed(4)}</div>`;
      },
    },
    xAxis: { type: 'category', data: ep.d, axisLine: { lineStyle: { color: cp.zeroLine } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 10) } },
    yAxis: { type: 'value', splitNumber: 3, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%` } },
    series: [{ type: 'bar', data: ep.prem_pct.map((v) => ({ value: v, itemStyle: { color: v >= 0 ? cp.pos : cp.neg, opacity: 0.78 } })) }],
  };
}

export function buildStackedAllocOption(
  dates: string[],
  serList: { name: string; values: number[] }[],
  cp: ChartPalette,
): EChartsCoreOption {
  if (!dates.length || !serList.length) return {};
  return {
    animationDuration: 260,
    color: [...cp.stack],
    grid: { left: 46, right: 14, top: 14, bottom: 54 },
    legend: {
      type: 'scroll', bottom: 2, left: 4, right: 4, icon: 'roundRect', itemWidth: 10, itemHeight: 8,
      textStyle: { color: cp.inkSecondary, fontSize: 10.5 }, pageIconColor: cp.inkSecondary, pageTextStyle: { color: cp.inkMuted, fontSize: 10 },
    },
    tooltip: {
      ...baseTooltip(cp), trigger: 'axis', confine: true,
      formatter: (params: unknown) => {
        const arr = (params as { seriesName: string; value: number; color: string; axisValueLabel: string }[])
          .filter((p) => p.value > 0.05)
          .sort((a, b) => b.value - a.value);
        if (!arr.length) return '';
        let h = `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:4px;">${escapeHtml(arr[0].axisValueLabel)}</div>`;
        for (const p of arr.slice(0, 10)) {
          h += `<div style="display:flex;justify-content:space-between;gap:14px;font-size:11.5px;">
            <span><span style="display:inline-block;width:7px;height:7px;border-radius:2px;background:${p.color};margin-right:6px;"></span>${escapeHtml(p.seriesName)}</span>
            <strong>${p.value.toFixed(1)}%</strong>
          </div>`;
        }
        return h;
      },
    },
    xAxis: { type: 'category', data: dates, boundaryGap: false, axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) } },
    yAxis: { type: 'value', splitNumber: 4, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` } },
    series: serList.map((s) => ({
      name: s.name, type: 'line', stack: 'alloc', showSymbol: dates.length <= 12, symbolSize: 4,
      lineStyle: { width: 0.8 }, areaStyle: { opacity: 0.82 }, emphasis: { focus: 'series' }, data: s.values,
    })),
  };
}

export function buildScaleOption(scaleMgr: ScaleManagersResponse | null, cp: ChartPalette): EChartsCoreOption {
  const sc = scaleMgr?.scale ?? [];
  if (!sc.length) return {};
  const dates = sc.map((r) => r.end_date);
  const hasNav = sc.some((r) => isValidNum(r.merged_net_asset_yi));
  const hasSh = sc.some((r) => isValidNum(r.self_share_yi));
  return {
    animationDuration: 260,
    grid: { left: 56, right: hasNav && hasSh ? 56 : 18, top: 48, bottom: 28 },
    legend: { top: 0, right: 8, itemWidth: 12, itemHeight: 8, itemGap: 18, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
    tooltip: { ...baseTooltip(cp), trigger: 'axis' },
    xAxis: { type: 'category', data: dates, axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) } },
    yAxis: [
      { type: 'value', name: hasNav ? '净资产(亿)' : '份额(亿份)', nameTextStyle: { color: cp.inkMuted, fontSize: 10 }, splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
      ...(hasNav && hasSh ? [{ type: 'value', name: '份额(亿份)', nameTextStyle: { color: cp.inkMuted, fontSize: 10 }, splitLine: { show: false }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } }] : []),
    ],
    series: [
      ...(hasNav ? [{ name: '全基金合并净资产 (亿)', type: 'bar', barMaxWidth: 22, itemStyle: { color: cp.accent, opacity: 0.78, borderRadius: [3, 3, 0, 0] }, data: sc.map((r) => (isValidNum(r.merged_net_asset_yi) ? Number(r.merged_net_asset_yi.toFixed(2)) : null)) }] : []),
      ...(hasSh ? [{ name: '本份额总份额 (亿份)', type: 'line', yAxisIndex: hasNav ? 1 : 0, showSymbol: sc.length <= 24, symbolSize: 4, lineStyle: { color: cp.amber, width: 2 }, itemStyle: { color: cp.amber }, data: sc.map((r) => (isValidNum(r.self_share_yi) ? Number(r.self_share_yi.toFixed(2)) : null)) }] : []),
    ],
  };
}

export function buildManagerGanttOption(scaleMgr: ScaleManagersResponse | null, cp: ChartPalette): EChartsCoreOption {
  const tl = scaleMgr?.manager_timeline ?? [];
  if (!tl.length) return {};
  const rev = [...tl].reverse();
  const cats = rev.map((r, i) => `${r.name}${rev.filter((x) => x.name === r.name).length > 1 ? ` #${i + 1}` : ''}`);
  const data = rev.map((r, i) => [
    i, new Date(r.begin_date).getTime(), new Date(r.plot_end).getTime(),
    r.is_current ? 1 : 0, r.tenure_years, r.begin_date, r.plot_end, r.name,
    r.tenure_return ?? null, r.tenure_mdd ?? null, r.tenure_y7d_mean ?? null,
  ]);
  return {
    animationDuration: 260,
    grid: { left: 82, right: 24, top: 14, bottom: 28 },
    tooltip: {
      ...baseTooltip(cp),
      formatter: (p: unknown) => {
        const val = (p as { value?: (string | number | null)[] })?.value;
        if (!val) return '';
        const cur = val[3] === 1;
        const tRet = typeof val[8] === 'number' && Number.isFinite(val[8]) ? val[8] : null;
        const tMdd = typeof val[9] === 'number' && Number.isFinite(val[9]) ? val[9] : null;
        const tY7d = typeof val[10] === 'number' && Number.isFinite(val[10]) ? val[10] : null;
        const perfHtml =
          tY7d !== null
            ? `<div style="font-size:11px;">任期7日年化均值：<strong style="color:${cp.accent}">${(tY7d * 100).toFixed(3)}%</strong></div>`
            : tRet !== null
              ? `<div style="font-size:11px;">本基金任期回报：<strong style="color:${tRet >= 0 ? cp.pos : cp.neg}">${tRet > 0 ? '+' : ''}${(tRet * 100).toFixed(2)}%</strong>${tMdd !== null ? ` · 回撤 <span style="color:${cp.neg}">${(tMdd * 100).toFixed(2)}%</span>` : ''}</div>`
              : '';
        return `<div style="font-weight:600;margin-bottom:2px;">${escapeHtml(String(val[7]))} ${cur ? '<span style="font-size:10px;color:' + cp.accent + '">· 现任</span>' : ''}</div>
          <div style="font-size:11px;color:${cp.inkSecondary}">${val[5]} → ${cur ? '至今 (' + val[6] + ')' : val[6]}</div>
          <div style="font-size:11px;">任期：<strong>${Number(val[4]).toFixed(2)} 年</strong></div>${perfHtml}`;
      },
    },
    xAxis: { type: 'time', splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
    yAxis: { type: 'category', data: cats, axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.inkSecondary, fontSize: 11 } },
    series: [{
      type: 'custom',
      renderItem: (_params: unknown, apiObj: { value: (i: number) => number; coord: (p: number[]) => number[] }) => {
        const yIdx = apiObj.value(0);
        const start = apiObj.coord([apiObj.value(1), yIdx]);
        const end = apiObj.coord([apiObj.value(2), yIdx]);
        const isCur = apiObj.value(3) === 1;
        const h = 14;
        return {
          type: 'rect',
          shape: { x: start[0], y: start[1] - h / 2, width: Math.max(4, end[0] - start[0]), height: h, r: 4 },
          style: { fill: isCur ? cp.accent : cp.inkMuted, opacity: isCur ? 0.92 : 0.45 },
        };
      },
      encode: { x: [1, 2], y: 0 },
      data,
    }],
  };
}
