import { useEffect, useMemo, useState } from 'react';
import type { EChartsCoreOption } from 'echarts';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  Info,
  Maximize2,
  Minimize2,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Star,
  UserCheck,
} from 'lucide-react';
import { api } from '../lib/api';
import { baseTooltip, getChartPalette, MONO_AXIS_FONT } from '../lib/chartTheme';
import {
  CHART_RANGES,
  downloadCsv,
  escapeHtml,
  fmtInt,
  fmtPct,
  fmtRank,
  fmtRatio,
  fmtYi,
  isValidNum,
  shareSuffix,
  toneColorVar,
  valueTone,
} from '../lib/format';
import type {
  FeesDqResponse,
  FundOverviewResponse,
  FundSeriesResponse,
  GlossaryItem,
  HoldingsResponse,
  MetaResponse,
  ScaleManagersResponse,
} from '../types';
import { EChart } from './EChart';
import { MetricTip, PeerTrack } from './Tooltip';

type DetailTab = 'perf' | 'holdings' | 'scale' | 'fees' | 'windows';

interface DetailStageProps {
  tsCode: string;
  snapshotDate: string;
  activeWindow: string;
  meta: MetaResponse;
  wide: boolean;
  dark: boolean;
  inCompare: boolean;
  inWatchlist: boolean;
  compareFull: boolean;
  onToggleCompare: (code: string, name?: string) => void;
  onToggleWatchlist: (code: string, name?: string) => void;
  onSwitchFund: (code: string) => void;
  onToggleWide: () => void;
  onFundLoaded?: (code: string, name: string) => void;
}

const NAV_TYPE_OPTS = [
  { key: 'adj_nav', label: '复权 v2' },
  { key: 'unit_nav', label: '单位' },
  { key: 'accum_nav', label: '累计' },
] as const;

const WINDOW_ORDER = ['1w', '1m', '3m', '6m', 'ytd', '1y', '2y', '3y', '5y', 'inception'] as const;

function Notice({
  kind,
  children,
  action,
}: {
  kind: 'info' | 'warn' | 'danger';
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  const styles =
    kind === 'danger'
      ? { bg: 'var(--pos-soft)', border: 'var(--pos-border)', color: 'var(--pos)', Icon: ShieldAlert }
      : kind === 'warn'
        ? { bg: 'var(--warn-soft)', border: 'var(--warn-border)', color: 'var(--warn)', Icon: AlertTriangle }
        : { bg: 'var(--accent-soft)', border: 'var(--accent-border)', color: 'var(--accent-ink)', Icon: Info };
  const { Icon } = styles;
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-[12px] leading-relaxed"
      style={{ background: styles.bg, borderColor: styles.border, color: styles.color }}
    >
      <div className="flex items-start gap-2 min-w-0 flex-1">
        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <span>{children}</span>
      </div>
      {action}
    </div>
  );
}

export function DetailStage({
  tsCode,
  snapshotDate,
  activeWindow,
  meta,
  wide,
  dark,
  inCompare,
  inWatchlist,
  compareFull,
  onToggleCompare,
  onToggleWatchlist,
  onSwitchFund,
  onToggleWide,
  onFundLoaded,
}: DetailStageProps) {
  const [tab, setTab] = useState<DetailTab>('perf');
  const [overview, setOverview] = useState<FundOverviewResponse | null>(null);
  const [ovLoading, setOvLoading] = useState(true);
  const [ovErr, setOvErr] = useState<string | null>(null);

  // Chart controls (auto-reset on fund switch!)
  const [navType, setNavType] = useState<'adj_nav' | 'unit_nav' | 'accum_nav'>('adj_nav');
  const [preset, setPreset] = useState<string>('3y');
  const [bmk, setBmk] = useState<string>('none');
  const [logScale, setLogScale] = useState(false);
  const [showDivs, setShowDivs] = useState(false);
  const [showMgrChanges, setShowMgrChanges] = useState(false);
  const [excessMode, setExcessMode] = useState(false);

  const [series, setSeries] = useState<FundSeriesResponse | null>(null);
  const [serLoading, setSerLoading] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [showYearlyTbl, setShowYearlyTbl] = useState(false);

  // Lazy tab states
  const [holdings, setHoldings] = useState<HoldingsResponse | null>(null);
  const [holdLoading, setHoldLoading] = useState(false);
  const [indTopN, setIndTopN] = useState(8);
  const [holdPeriodKey, setHoldPeriodKey] = useState<string>('');
  const [showAssetTbl, setShowAssetTbl] = useState(false);
  const [showIndTbl, setShowIndTbl] = useState(false);

  const [scaleMgr, setScaleMgr] = useState<ScaleManagersResponse | null>(null);
  const [smLoading, setSmLoading] = useState(false);
  const [expandedMgr, setExpandedMgr] = useState<number | null>(null);

  const [feesDq, setFeesDq] = useState<FeesDqResponse | null>(null);
  const [fdLoading, setFdLoading] = useState(false);
  const [dqRuleFilter, setDqRuleFilter] = useState<string>('');

  const cp = useMemo(() => getChartPalette(dark), [dark]);
  const idxMap = useMemo(() => Object.fromEntries(meta.indices.map((x) => [x.ts_code, x.name])), [meta.indices]);
  const glossMap = useMemo(() => {
    const m: Record<string, GlossaryItem> = {};
    for (const g of meta.glossary) m[g.key] = g;
    return m;
  }, [meta.glossary]);

  // 1. Load overview + reset fund-specific controls on tsCode change
  useEffect(() => {
    const ctrl = new AbortController();
    setOvLoading(true);
    setOvErr(null);
    setHoverIdx(null);
    setHoldings(null);
    setHoldPeriodKey('');
    setScaleMgr(null);
    setFeesDq(null);
    setDqRuleFilter('');
    setExpandedMgr(null);
    setShowDivs(false);
    setShowMgrChanges(false);
    setExcessMode(false);
    setLogScale(false);

    api
      .fundOverview(tsCode, snapshotDate || undefined, ctrl.signal)
      .then((res) => {
        setOverview(res);
        const p = res.profile;
        onFundLoaded?.(p.ts_code, p.name || p.ts_code);
        // Reset navType & benchmark deterministically per fund (fixes sticky benchmark bug!)
        setNavType(p.is_adj_unreliable ? 'unit_nav' : 'adj_nav');
        setBmk(p.is_money || p.is_adj_unreliable ? 'none' : p.default_benchmark || '000300.SH');
      })
      .catch((e) => {
        if ((e as Error).name !== 'AbortError') setOvErr((e as Error).message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setOvLoading(false);
      });

    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tsCode, snapshotDate]);

  // 2. Load primary series whenever fund / navType / preset / bmk changes
  const overviewReadyForCode = overview?.profile.ts_code === tsCode;
  useEffect(() => {
    if (!overviewReadyForCode) return;
    const ctrl = new AbortController();
    setSerLoading(true);
    setHoverIdx(null);
    api
      .fundSeries(tsCode, { navType, benchmark: bmk, preset }, ctrl.signal)
      .then((res) => setSeries(res))
      .catch(() => {
        // ignore abort
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setSerLoading(false);
      });
    return () => ctrl.abort();
  }, [tsCode, overviewReadyForCode, navType, bmk, preset]);

  // 3. Lazy load Holdings tab
  useEffect(() => {
    if (tab !== 'holdings' || !overviewReadyForCode) return;
    const ctrl = new AbortController();
    setHoldLoading(true);
    const [rd, src, ad] = holdPeriodKey ? holdPeriodKey.split('|') : ['', '', ''];
    api
      .fundHoldings(
        tsCode,
        { topN: indTopN, reportDate: rd || undefined, source: src || undefined, annDate: ad || undefined },
        ctrl.signal,
      )
      .then((res) => setHoldings(res))
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setHoldLoading(false);
      });
    return () => ctrl.abort();
  }, [tab, tsCode, overviewReadyForCode, indTopN, holdPeriodKey]);

  // 4. Lazy load Scale & Managers tab
  useEffect(() => {
    if (tab !== 'scale' || !overviewReadyForCode || scaleMgr?.ts_code === tsCode) return;
    const ctrl = new AbortController();
    setSmLoading(true);
    api
      .fundScaleManagers(tsCode, ctrl.signal)
      .then((res) => setScaleMgr(res))
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setSmLoading(false);
      });
    return () => ctrl.abort();
  }, [tab, tsCode, overviewReadyForCode, scaleMgr?.ts_code]);

  // 5. Lazy load Fees & DQ tab
  useEffect(() => {
    if (tab !== 'fees' || !overviewReadyForCode || feesDq?.ts_code === tsCode) return;
    const ctrl = new AbortController();
    setFdLoading(true);
    api
      .fundFeesDq(tsCode, ctrl.signal)
      .then((res) => setFeesDq(res))
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setFdLoading(false);
      });
    return () => ctrl.abort();
  }, [tab, tsCode, overviewReadyForCode, feesDq?.ts_code]);

  // Benchmark lookup map by date for aligned hover readout
  const bmkPctByDate = useMemo(() => {
    const m = new Map<string, number>();
    if (series?.benchmark) {
      const { d, pct } = series.benchmark;
      for (let i = 0; i < d.length; i++) m.set(d[i], pct[i]);
    }
    return m;
  }, [series?.benchmark]);

  // Google Finance / Apple Stocks live scrubbing headline calculation!
  const scrub = useMemo(() => {
    if (!series || series.ts_code !== tsCode) return null;
    if (series.is_money) {
      const d = series.money_7d?.d ?? [];
      const y = series.money_7d?.y7 ?? [];
      if (!d.length) return null;
      const idx = hoverIdx !== null && hoverIdx >= 0 && hoverIdx < d.length ? hoverIdx : d.length - 1;
      const mean = y.reduce((a, b) => a + b, 0) / y.length;
      return {
        isMoney: true as const,
        scrubbing: hoverIdx !== null && hoverIdx >= 0 && hoverIdx < d.length,
        primaryText: `${y[idx].toFixed(3)}%`,
        tone: 'accent' as const,
        dateText: hoverIdx !== null ? `${d[idx]} 7日年化` : `${d[0]} ~ ${d[d.length - 1]}`,
        subText: hoverIdx !== null ? `区间均值 ${mean.toFixed(3)}%` : `区间均值 ${mean.toFixed(3)}% · 最新 ${d[d.length - 1]}`,
        bmkText: null,
      };
    }

    const d = series.nav.d;
    const v = series.nav.v;
    if (!d.length || !v.length) return null;
    const i = hoverIdx !== null && hoverIdx >= 0 && hoverIdx < d.length ? hoverIdx : d.length - 1;
    const v0 = v[0];
    const vi = v[i];
    const chgPct = v0 > 0 ? (vi / v0 - 1) * 100 : null;
    const unitI = series.nav.unit[i];
    const navLbl = navType === 'adj_nav' ? '复权净值' : navType === 'unit_nav' ? '单位净值' : '累计净值';
    const bPct = bmkPctByDate.get(d[i]);
    const bName = series.benchmark ? idxMap[series.benchmark.ts_code] || series.benchmark.ts_code : null;
    const lastBPct = series.benchmark?.pct.length ? series.benchmark.pct[series.benchmark.pct.length - 1] : undefined;
    const effB = hoverIdx !== null ? bPct : lastBPct;
    const excessVal = chgPct !== null && effB !== undefined ? chgPct - effB : null;
    const rangeMeta = CHART_RANGES.find((r) => r.key === preset);
    const horizonTag = rangeMeta ? `${rangeMeta.title}${excessMode && bName ? '相对超额' : '累计'}` : '区间累计';

    return {
      isMoney: false as const,
      scrubbing: hoverIdx !== null && hoverIdx >= 0 && hoverIdx < d.length,
      horizonTag,
      primaryText: chgPct !== null ? `${chgPct > 0 ? '+' : ''}${chgPct.toFixed(2)}%` : '—',
      tone: chgPct === null ? ('muted' as const) : chgPct > 1e-6 ? ('pos' as const) : chgPct < -1e-6 ? ('neg' as const) : ('zero' as const),
      dateText: hoverIdx !== null ? `${d[0]} → ${d[i]}` : `${d[0]} → ${d[d.length - 1]}`,
      subText: `${navLbl} ${vi.toFixed(4)}${navType !== 'unit_nav' && isValidNum(unitI) ? ` · 单位 ${unitI.toFixed(4)}` : ''}`,
      bmkText:
        bName && effB !== undefined
          ? `${bName} ${effB > 0 ? '+' : ''}${effB.toFixed(2)}%`
          : null,
      excessVal,
    };
  }, [series, tsCode, hoverIdx, navType, bmkPctByDate, idxMap, preset, excessMode]);

  // Primary NAV / 7d Yield ECharts option
  const mainChartOption = useMemo<EChartsCoreOption>(() => {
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
          type: 'category',
          data: d,
          boundaryGap: false,
          axisLine: { lineStyle: { color: cp.grid } },
          axisTick: { show: false },
          axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => (d.length > 500 ? v.slice(0, 7) : v.slice(2, 10)) },
        },
        yAxis: {
          type: 'value',
          scale: true,
          splitNumber: 4,
          splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
          axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(2)}%` },
        },
        dataZoom: d.length > 160 ? [
          { type: 'inside', filterMode: 'none' },
          {
            type: 'slider',
            height: 18,
            bottom: 4,
            borderColor: 'transparent',
            backgroundColor: cp.grid,
            fillerColor: cp.accentAreaTop,
            handleSize: '110%',
            showDetail: false,
          },
        ] : undefined,
        series: [
          {
            name: '7日年化',
            type: 'line',
            data: y,
            showSymbol: false,
            smooth: false,
            lineStyle: { color: cp.accent, width: 2 },
            areaStyle: {
              color: {
                type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
                colorStops: [{ offset: 0, color: cp.accentAreaTop }, { offset: 1, color: cp.accentAreaBottom }],
              },
            },
            markLine: y.length ? {
              silent: true,
              symbol: 'none',
              lineStyle: { color: cp.amber, type: 'dotted', width: 1.2 },
              label: { formatter: `均值 ${mean.toFixed(2)}%`, position: 'insideEndTop', color: cp.amber, fontSize: 10 },
              data: [{ yAxis: mean }],
            } : undefined,
          },
        ],
      };
    }

    const d = series.nav.d;
    const v = series.nav.v;
    if (!d.length) return {};
    const v0 = v[0] || 1;
    const lastChg = v0 > 0 ? v[v.length - 1] / v0 - 1 : 0;
    const hasBmk = Boolean(series.benchmark && series.benchmark.d.length >= 2 && !logScale);
    const isExcess = hasBmk && excessMode;

    // Optional dividend & manager-change vertical reference pins inside visible window
    const dSet = new Set(d);
    const findNearestDate = (target: string): string | null => {
      if (dSet.has(target)) return target;
      if (target < d[0] || target > d[d.length - 1]) return null;
      // Binary search first date >= target
      let lo = 0, hi = d.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (d[mid] < target) lo = mid + 1;
        else hi = mid;
      }
      return d[lo] ?? null;
    };

    const divMarks =
      showDivs && overview?.dividends.length
        ? overview.dividends
            .filter((dv) => dv.ex_date && dSet.has(dv.ex_date))
            .slice(0, 30)
            .map((dv) => ({ xAxis: dv.ex_date!, label: { show: false } }))
        : [];

    const mgrMarks =
      showMgrChanges && overview?.manager_changes?.length
        ? overview.manager_changes
            .map((mc) => ({ mapped: findNearestDate(mc.date), names: mc.names }))
            .filter((x): x is { mapped: string; names: string[] } => x.mapped !== null)
            .slice(-15)
            .map((x) => ({
              xAxis: x.mapped,
              lineStyle: { color: cp.dark ? '#A78BFA' : '#7C3AED', type: 'dashed', width: 1.2, opacity: 0.85 },
              label: {
                show: true,
                formatter: x.names[0],
                position: 'insideEndTop',
                fontSize: 9.5,
                color: cp.dark ? '#C4B5FD' : '#6D28D9',
                distance: 4,
              },
            }))
        : [];

    const bmkName = series.benchmark ? idxMap[series.benchmark.ts_code] || series.benchmark.ts_code : '';

    // Relative excess wealth ratio curve: ((1 + Rf) / (1 + Rb) - 1) * 100%
    if (isExcess) {
      const relVals: (number | null)[] = d.map((dt, i) => {
        const bp = bmkPctByDate.get(dt);
        if (bp === undefined || v0 <= 0) return null;
        const rf = v[i] / v0;
        const rb = 1 + bp / 100;
        if (rb <= 0) return null;
        return Number(((rf / rb - 1) * 100).toFixed(3));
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
          ...baseTooltip(cp),
          trigger: 'axis',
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
          type: 'category',
          data: d,
          boundaryGap: false,
          axisLine: { lineStyle: { color: cp.grid } },
          axisTick: { show: false },
          axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: string) => (d.length > 500 ? val.slice(0, 7) : val.slice(2, 10)) },
        },
        yAxis: {
          type: 'value',
          scale: true,
          splitNumber: 4,
          splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
          axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: number) => `${val > 0 ? '+' : ''}${val.toFixed(0)}%` },
        },
        dataZoom: d.length > 160 ? [
          { type: 'inside', filterMode: 'none' },
          { type: 'slider', height: 18, bottom: 4, borderColor: 'transparent', backgroundColor: cp.grid, fillerColor: relTop, showDetail: false },
        ] : undefined,
        series: [{
          name: `相对 ${bmkName} 净值超额 (%)`,
          type: 'line',
          data: relVals,
          connectNulls: true,
          showSymbol: false,
          lineStyle: { color: relColor, width: 2 },
          areaStyle: {
            color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: relTop }, { offset: 1, color: relBot }] },
          },
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              { yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1.2 }, label: { show: false } },
              ...mgrMarks,
            ],
          },
        }],
      };
    }

    const lineColor = hasBmk ? cp.accent : lastChg >= 0 ? cp.pos : cp.neg;
    const areaTop = hasBmk ? cp.accentAreaTop : lastChg >= 0 ? cp.posAreaTop : cp.negAreaTop;
    const areaBot = hasBmk ? cp.accentAreaBottom : lastChg >= 0 ? cp.posAreaBottom : cp.negAreaBottom;

    const plotFund = hasBmk ? v.map((x) => Number(((x / v0 - 1) * 100).toFixed(3))) : v;
    const bmkAligned = hasBmk
      ? d.map((dt) => {
          const val = bmkPctByDate.get(dt);
          return val !== undefined ? val : null;
        })
      : [];

    return {
      animationDuration: 280,
      grid: { left: hasBmk ? 54 : 52, right: 16, top: hasBmk ? 30 : 16, bottom: d.length > 160 ? 50 : 28 },
      legend: hasBmk ? {
        top: 0,
        left: 0,
        icon: 'roundRect',
        itemWidth: 12,
        itemHeight: 3,
        textStyle: { color: cp.inkSecondary, fontSize: 11 },
      } : undefined,
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: cp.crosshair, type: 'dashed', width: 1 } },
        formatter: (params: unknown) => {
          const arr = params as { dataIndex?: number; seriesName?: string; value?: number | null; color?: string; axisValueLabel?: string }[];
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
        type: 'category',
        data: d,
        boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (val: string) => (d.length > 500 ? val.slice(0, 7) : val.slice(2, 10)) },
      },
      yAxis: {
        type: logScale ? 'log' : 'value',
        scale: true,
        splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: {
          color: cp.axis,
          ...MONO_AXIS_FONT,
          formatter: (val: number) => (hasBmk ? `${val > 0 ? '+' : ''}${val.toFixed(0)}%` : val.toFixed(val >= 10 ? 1 : 2)),
        },
      },
      dataZoom: d.length > 160 ? [
        { type: 'inside', filterMode: 'none' },
        {
          type: 'slider',
          height: 18,
          bottom: 4,
          borderColor: 'transparent',
          backgroundColor: cp.grid,
          fillerColor: areaTop,
          handleSize: '110%',
          showDetail: false,
        },
      ] : undefined,
      series: [
        {
          name: overview?.profile.name || tsCode,
          type: 'line',
          data: plotFund,
          showSymbol: false,
          lineStyle: { color: lineColor, width: 2 },
          areaStyle: {
            color: {
              type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [{ offset: 0, color: areaTop }, { offset: 1, color: areaBot }],
            },
          },
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              ...(hasBmk ? [{ yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1 }, label: { show: false } }] : []),
              ...divMarks.map((m) => ({
                ...m,
                lineStyle: { color: cp.amber, type: 'dotted', width: 1, opacity: 0.7 },
              })),
              ...mgrMarks,
            ],
          },
        },
        ...(hasBmk
          ? [{
              name: `${bmkName} (${series.benchmark!.ts_code})`,
              type: 'line',
              data: bmkAligned,
              connectNulls: true,
              showSymbol: false,
              lineStyle: { color: cp.bmk, width: 1.4, type: 'dashed' },
            }]
          : []),
      ],
    };
  }, [series, tsCode, cp, logScale, showDivs, showMgrChanges, excessMode, overview, bmkPctByDate, idxMap, navType]);

  // Drawdown chart option
  const ddOption = useMemo<EChartsCoreOption>(() => {
    const dd = series?.drawdown;
    if (!dd || !dd.d.length) return {};
    const sum = dd.summary;
    const marks: Record<string, unknown>[] = [];
    if (sum && sum.max_drawdown < 0) {
      marks.push({
        name: '谷底',
        coord: [sum.trough_date, Number((sum.max_drawdown * 100).toFixed(3))],
        symbol: 'circle',
        symbolSize: 8,
        itemStyle: { color: cp.pos, borderColor: cp.surface, borderWidth: 1.5 },
        label: {
          show: true,
          formatter: `${(sum.max_drawdown * 100).toFixed(2)}%`,
          position: 'bottom',
          fontSize: 10,
          color: cp.pos,
          fontWeight: 600,
        },
      });
      if (sum.recovery_date) {
        marks.push({
          name: '修复',
          coord: [sum.recovery_date, 0],
          symbol: 'diamond',
          symbolSize: 7,
          itemStyle: { color: cp.accent, borderColor: cp.surface, borderWidth: 1.2 },
          label: { show: false },
        });
      }
    }
    return {
      animationDuration: 260,
      grid: { left: 48, right: 16, top: 18, bottom: 26 },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        formatter: (params: unknown) => {
          const arr = params as { axisValueLabel?: string; value?: number }[];
          if (!arr?.length) return '';
          return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:2px;">${escapeHtml(String(arr[0].axisValueLabel))}</div>
            <div>动态回撤：<strong style="color:${cp.neg}">${Number(arr[0].value).toFixed(2)}%</strong></div>`;
        },
      },
      xAxis: {
        type: 'category',
        data: dd.d,
        boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) },
      },
      yAxis: {
        type: 'value',
        max: 0,
        splitNumber: 3,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v.toFixed(0)}%` },
      },
      series: [{
        type: 'line',
        data: dd.dd,
        showSymbol: false,
        lineStyle: { color: cp.neg, width: 1.5 },
        areaStyle: {
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: 'rgba(14,122,86,0.03)' }, { offset: 1, color: cp.negAreaTop }],
          },
        },
        markPoint: marks.length ? { data: marks, silent: true } : undefined,
      }],
    };
  }, [series?.drawdown, cp]);

  // Rolling 1Y option
  const rollOption = useMemo<EChartsCoreOption>(() => {
    const r = series?.rolling_1y;
    if (!r || !r.d.length) return {};
    return {
      animationDuration: 260,
      grid: { left: 48, right: 16, top: 18, bottom: 26 },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        formatter: (params: unknown) => {
          const arr = params as { dataIndex?: number; axisValueLabel?: string; value?: number }[];
          if (!arr?.length) return '';
          const i = arr[0].dataIndex ?? 0;
          const val = Number(arr[0].value);
          return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:2px;">${escapeHtml(r.start[i] || '')} → ${escapeHtml(String(arr[0].axisValueLabel))}</div>
            <div>滚动1年：<strong style="color:${val >= 0 ? cp.pos : cp.neg}">${val > 0 ? '+' : ''}${val.toFixed(2)}%</strong></div>`;
        },
      },
      xAxis: {
        type: 'category',
        data: r.d,
        boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) },
      },
      yAxis: {
        type: 'value',
        splitNumber: 3,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(0)}%` },
      },
      series: [{
        type: 'line',
        data: r.r,
        showSymbol: false,
        lineStyle: { color: cp.accent, width: 1.6 },
        areaStyle: {
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: cp.accentAreaTop }, { offset: 1, color: cp.accentAreaBottom }],
          },
        },
        markLine: {
          silent: true,
          symbol: 'none',
          data: [
            { yAxis: 0, lineStyle: { color: cp.zeroLine, type: 'solid', width: 1 }, label: { show: false } },
            ...(isValidNum(r.median)
              ? [{
                  yAxis: r.median,
                  lineStyle: { color: cp.amber, type: 'dotted', width: 1.4 },
                  label: { show: false },
                }]
              : []),
          ],
        },
      }],
    };
  }, [series?.rolling_1y, cp]);

  // Yearly return bar option
  const yearlyOption = useMemo<EChartsCoreOption>(() => {
    if (!overview?.yearly_returns.length) return {};
    const isM = overview.profile.is_money;
    const rows = overview.yearly_returns
      .filter((r) => isValidNum(isM ? r.money_7d_yield_mean : r.total_return))
      .sort((a, b) => a.year - b.year);
    if (!rows.length) return {};
    const labels = rows.map((r) => (r.is_full_year ? `${r.year}` : `${r.year}*`));
    const showLbl = rows.length <= 18;
    const data = rows.map((r) => {
      const val = Number((((isM ? r.money_7d_yield_mean : r.total_return) ?? 0) * 100).toFixed(2));
      return {
        value: val,
        itemStyle: {
          color: isM ? cp.accent : val >= 0 ? cp.pos : cp.neg,
          opacity: r.is_full_year ? 0.88 : 0.45,
          borderRadius: val >= 0 ? [4, 4, 0, 0] : [0, 0, 4, 4],
        },
        row: r,
      };
    });
    return {
      animationDuration: 280,
      grid: { left: 46, right: 14, top: 24, bottom: rows.length > 14 ? 42 : 26 },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        axisPointer: { type: 'shadow', shadowStyle: { color: cp.grid } },
        formatter: (params: unknown) => {
          const arr = params as { data?: { value: number; row: (typeof rows)[number] } }[];
          const item = arr?.[0]?.data;
          if (!item) return '';
          const r = item.row;
          const rk = fmtRank(r.peer_rank, r.peer_count, r.peer_percentile);
          return `<div style="font-weight:600;margin-bottom:3px;">${r.year} 年${r.is_full_year ? '' : '（非完整年）'}</div>
            <div>${isM ? '7日年化均值' : '区间收益'}：<strong style="color:${isM ? cp.accent : item.value >= 0 ? cp.pos : cp.neg}">${isM ? item.value.toFixed(3) : (item.value > 0 ? '+' : '') + item.value.toFixed(2)}%</strong></div>
            ${!isM && isValidNum(r.max_drawdown) ? `<div style="font-size:11px;color:${cp.inkSecondary}">最大回撤：${(r.max_drawdown * 100).toFixed(2)}%</div>` : ''}
            <div style="font-size:11px;color:${cp.inkSecondary}">同类排名：${rk}</div>`;
        },
      },
      xAxis: {
        type: 'category',
        data: labels,
        axisLine: { lineStyle: { color: cp.zeroLine } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, rotate: rows.length > 14 ? 35 : 0 },
      },
      yAxis: {
        type: 'value',
        splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` },
      },
      series: [{
        type: 'bar',
        barMaxWidth: 28,
        data,
        label: showLbl ? {
          show: true,
          position: 'top',
          fontSize: 9.5,
          color: cp.inkSecondary,
          formatter: (p: { value: number }) => (isM ? `${p.value.toFixed(2)}%` : `${p.value > 0 ? '+' : ''}${p.value.toFixed(0)}%`),
        } : undefined,
      }],
    };
  }, [overview, cp]);

  // ETF premium/discount diverging option
  const etfPremOption = useMemo<EChartsCoreOption>(() => {
    const ep = series?.etf_premium;
    if (!ep || !ep.d.length) return {};
    return {
      animationDuration: 240,
      grid: { left: 48, right: 16, top: 14, bottom: 26 },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        formatter: (params: unknown) => {
          const arr = params as { dataIndex?: number; axisValueLabel?: string }[];
          const i = arr?.[0]?.dataIndex ?? 0;
          const pv = ep.prem_pct[i];
          return `<div style="font-size:11px;color:${cp.inkMuted};margin-bottom:3px;">${escapeHtml(ep.d[i])}</div>
            <div>折溢价率：<strong style="color:${pv >= 0 ? cp.pos : cp.neg}">${pv > 0 ? '+' : ''}${pv.toFixed(2)}%</strong></div>
            <div style="font-size:11px;color:${cp.inkSecondary}">收盘 ${ep.close[i].toFixed(4)} / 净值 ${ep.unit_nav[i].toFixed(4)}</div>`;
        },
      },
      xAxis: {
        type: 'category',
        data: ep.d,
        axisLine: { lineStyle: { color: cp.zeroLine } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 10) },
      },
      yAxis: {
        type: 'value',
        splitNumber: 3,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%` },
      },
      series: [{
        type: 'bar',
        data: ep.prem_pct.map((v) => ({ value: v, itemStyle: { color: v >= 0 ? cp.pos : cp.neg, opacity: 0.78 } })),
      }],
    };
  }, [series?.etf_premium, cp]);

  // Stacked area builder for asset & industry allocations (both share identical legend height -> pixel-aligned!)
  const makeStackedOption = (dates: string[], serList: { name: string; values: number[] }[]): EChartsCoreOption => {
    if (!dates.length || !serList.length) return {};
    return {
      animationDuration: 260,
      color: [...cp.stack],
      grid: { left: 46, right: 14, top: 14, bottom: 54 },
      legend: {
        type: 'scroll',
        bottom: 2,
        left: 4,
        right: 4,
        icon: 'roundRect',
        itemWidth: 10,
        itemHeight: 8,
        textStyle: { color: cp.inkSecondary, fontSize: 10.5 },
        pageIconColor: cp.inkSecondary,
        pageTextStyle: { color: cp.inkMuted, fontSize: 10 },
      },
      tooltip: {
        ...baseTooltip(cp),
        trigger: 'axis',
        confine: true,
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
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) },
      },
      yAxis: {
        type: 'value',
        splitNumber: 4,
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: number) => `${v}%` },
      },
      series: serList.map((s) => ({
        name: s.name,
        type: 'line',
        stack: 'alloc',
        showSymbol: dates.length <= 12,
        symbolSize: 4,
        lineStyle: { width: 0.8 },
        areaStyle: { opacity: 0.82 },
        emphasis: { focus: 'series' },
        data: s.values,
      })),
    };
  };

  // Scale dual-axis option
  const scaleOption = useMemo<EChartsCoreOption>(() => {
    const sc = scaleMgr?.scale ?? [];
    if (!sc.length) return {};
    const dates = sc.map((r) => r.end_date);
    const hasNav = sc.some((r) => isValidNum(r.merged_net_asset_yi));
    const hasSh = sc.some((r) => isValidNum(r.self_share_yi));
    return {
      animationDuration: 260,
      grid: { left: 56, right: hasNav && hasSh ? 56 : 18, top: 48, bottom: 28 },
      legend: {
        top: 0,
        right: 8,
        itemWidth: 12,
        itemHeight: 8,
        itemGap: 18,
        textStyle: { color: cp.inkSecondary, fontSize: 11 },
      },
      tooltip: { ...baseTooltip(cp), trigger: 'axis' },
      xAxis: {
        type: 'category',
        data: dates,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT, formatter: (v: string) => v.slice(2, 7) },
      },
      yAxis: [
        {
          type: 'value',
          name: hasNav ? '净资产(亿)' : '份额(亿份)',
          nameTextStyle: { color: cp.inkMuted, fontSize: 10 },
          splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
          axisLabel: { color: cp.axis, ...MONO_AXIS_FONT },
        },
        ...(hasNav && hasSh
          ? [{
              type: 'value',
              name: '份额(亿份)',
              nameTextStyle: { color: cp.inkMuted, fontSize: 10 },
              splitLine: { show: false },
              axisLabel: { color: cp.axis, ...MONO_AXIS_FONT },
            }]
          : []),
      ],
      series: [
        ...(hasNav
          ? [{
              name: '全基金合并净资产 (亿)',
              type: 'bar',
              barMaxWidth: 22,
              itemStyle: { color: cp.accent, opacity: 0.78, borderRadius: [3, 3, 0, 0] },
              data: sc.map((r) => (isValidNum(r.merged_net_asset_yi) ? Number(r.merged_net_asset_yi.toFixed(2)) : null)),
            }]
          : []),
        ...(hasSh
          ? [{
              name: '本份额总份额 (亿份)',
              type: 'line',
              yAxisIndex: hasNav ? 1 : 0,
              showSymbol: sc.length <= 24,
              symbolSize: 4,
              lineStyle: { color: cp.amber, width: 2 },
              itemStyle: { color: cp.amber },
              data: sc.map((r) => (isValidNum(r.self_share_yi) ? Number(r.self_share_yi.toFixed(2)) : null)),
            }]
          : []),
      ],
    };
  }, [scaleMgr, cp]);

  // Manager Gantt custom timeline option
  const mgrGanttOption = useMemo<EChartsCoreOption>(() => {
    const tl = scaleMgr?.manager_timeline ?? [];
    if (!tl.length) return {};
    // Show newest at top
    const rev = [...tl].reverse();
    const cats = rev.map((r, i) => `${r.name}${rev.filter((x) => x.name === r.name).length > 1 ? ` #${i + 1}` : ''}`);
    const data = rev.map((r, i) => [
      i,
      new Date(r.begin_date).getTime(),
      new Date(r.plot_end).getTime(),
      r.is_current ? 1 : 0,
      r.tenure_years,
      r.begin_date,
      r.plot_end,
      r.name,
    ]);
    return {
      animationDuration: 260,
      grid: { left: 82, right: 24, top: 14, bottom: 28 },
      tooltip: {
        ...baseTooltip(cp),
        formatter: (p: unknown) => {
          const val = (p as { value?: (string | number)[] })?.value;
          if (!val) return '';
          const cur = val[3] === 1;
          return `<div style="font-weight:600;margin-bottom:2px;">${escapeHtml(String(val[7]))} ${cur ? '<span style="font-size:10px;color:' + cp.accent + '">· 现任</span>' : ''}</div>
            <div style="font-size:11px;color:${cp.inkSecondary}">${val[5]} → ${cur ? '至今 (' + val[6] + ')' : val[6]}</div>
            <div style="font-size:11px;">任期：<strong>${Number(val[4]).toFixed(2)} 年</strong></div>`;
        },
      },
      xAxis: {
        type: 'time',
        splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } },
        axisLabel: { color: cp.axis, ...MONO_AXIS_FONT },
      },
      yAxis: {
        type: 'category',
        data: cats,
        axisLine: { lineStyle: { color: cp.grid } },
        axisTick: { show: false },
        axisLabel: { color: cp.inkSecondary, fontSize: 11 },
      },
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
            shape: {
              x: start[0],
              y: start[1] - h / 2,
              width: Math.max(4, end[0] - start[0]),
              height: h,
              r: 4,
            },
            style: {
              fill: isCur ? cp.accent : cp.inkMuted,
              opacity: isCur ? 0.92 : 0.45,
            },
          };
        },
        encode: { x: [1, 2], y: 0 },
        data,
      }],
    };
  }, [scaleMgr, cp]);

  if (ovLoading && !overview) {
    return (
      <div className="p-6 space-y-5">
        <div className="space-y-2.5">
          <div className="skeleton h-7 w-56" />
          <div className="skeleton h-4 w-80" />
        </div>
        <div className="skeleton h-10 w-40" />
        <div className="skeleton h-[320px] w-full rounded-2xl" />
        <div className="grid grid-cols-3 gap-3">
          {Array.from({ length: 6 }).map((_, i) => <div key={i} className="skeleton h-20 rounded-xl" />)}
        </div>
      </div>
    );
  }

  if (ovErr || !overview) {
    return (
      <div className="p-8 text-center">
        <Notice kind="danger">加载基金 {tsCode} 失败：{ovErr ?? '未找到记录'}</Notice>
      </div>
    );
  }

  const prof = overview.profile;
  const byW = overview.metrics_by_window;
  const focusW = byW[activeWindow] ? activeWindow : '1y';
  const rFocus = byW[focusW];
  const rInc = byW['inception'];
  const r1y = byW['1y'];
  const r3y = byW['3y'];
  const isMoney = prof.is_money;
  const isUnrel = prof.is_adj_unreliable;
  const focusLabel = meta.window_labels[focusW] ?? focusW;

  const scaleSub = rInc?.latest_scale_date
    ? isValidNum(rInc.scale_change_yoy)
      ? `同比 ${fmtPct(rInc.scale_change_yoy, 1, { signed: true })} · ${rInc.latest_scale_date}`
      : `截至 ${rInc.latest_scale_date}`
    : '暂无季报';

  const feeKnown = Boolean(rInc?.sales_fee_known);
  const feeSub = feeKnown ? '管理+托管+销售费' : '管理+托管（未含销售费）';

  // Adaptive 6-card KPI definitions (ZERO duplicate cards on monetary funds!)
  const kpiCards = isMoney
    ? (() => {
        const secLbl = focusW !== '3y' ? '近3年 7日年化均值' : '近1年 7日年化均值';
        const secRow = focusW !== '3y' ? r3y : r1y;
        return [
          {
            label: `${focusLabel} 7日年化`,
            value: fmtPct(rFocus?.money_7d_yield_mean, 3),
            tone: isValidNum(rFocus?.money_7d_yield_mean) ? ('accent' as const) : ('muted' as const),
            sub: null as string | null,
            peer: { pct: rFocus?.peer_percentile, rank: rFocus?.peer_rank, count: rFocus?.peer_count },
            tip: glossMap['money_7d'],
          },
          {
            label: '最新 7日年化',
            value: fmtPct(rInc?.money_7d_yield_latest, 3),
            tone: isValidNum(rInc?.money_7d_yield_latest) && (rInc?.money_7d_yield_latest ?? 0) > 0 ? ('pos' as const) : ('muted' as const),
            sub: rInc?.as_of_nav_date ? `截至 ${rInc.as_of_nav_date}` : '—',
            peer: null,
            tip: glossMap['money_7d'],
          },
          {
            label: secLbl,
            value: fmtPct(secRow?.money_7d_yield_mean, 3),
            tone: isValidNum(secRow?.money_7d_yield_mean) ? ('zero' as const) : ('muted' as const),
            sub: isValidNum(secRow?.money_7d_yield_mean) ? null : '不足窗口期',
            peer: { pct: secRow?.peer_percentile, rank: secRow?.peer_rank, count: secRow?.peer_count },
            tip: glossMap['money_7d'],
          },
          {
            label: '成立来 7日年化',
            value: fmtPct(rInc?.money_7d_yield_mean, 3),
            tone: isValidNum(rInc?.money_7d_yield_mean) ? ('zero' as const) : ('muted' as const),
            sub: fmtRank(rInc?.peer_rank, rInc?.peer_count),
            peer: null,
            tip: glossMap['money_7d'],
          },
          {
            label: '全基金合并规模',
            value: fmtYi(rInc?.latest_net_asset),
            tone: 'zero' as const,
            sub: scaleSub,
            peer: null,
            tip: glossMap['merged_scale'],
          },
          {
            label: '综合年费率',
            value: fmtPct(rInc?.total_fee_rate_pct, 2, { alreadyPct: true }),
            tone: 'zero' as const,
            sub: feeSub,
            peer: null,
            tip: glossMap['total_fee'],
          },
        ];
      })()
    : (() => {
        const secIs3y = focusW !== '3y';
        const secVal = secIs3y ? r3y?.ann_return : r1y?.total_return;
        const mddSrc = isValidNum(rFocus?.max_drawdown) ? rFocus : rInc;
        const mddLbl = isValidNum(rFocus?.max_drawdown) ? `${focusLabel}最大回撤` : '成立来最大回撤';
        const curDdVal = mddSrc?.current_drawdown;
        const mddSub = isValidNum(curDdVal)
          ? Math.abs(curDdVal) < 1e-6
            ? '当前处于窗口新高 (0.00%)'
            : `当前回撤 ${fmtPct(curDdVal, 2)}${mddSrc?.mdd_trough_date ? ` · 谷 ${mddSrc.mdd_trough_date.slice(2)}` : ''}`
          : mddSrc?.mdd_trough_date
            ? `谷底 ${mddSrc.mdd_trough_date}`
            : '—';
        return [
          {
            label: `${focusLabel}收益`,
            value: fmtPct(rFocus?.total_return, 2, { signed: true }),
            tone: valueTone(rFocus?.total_return),
            sub: isValidNum(rFocus?.peer_percentile) ? null : isValidNum(rFocus?.total_return) ? '暂无同类排名' : '未满窗口期',
            peer: { pct: rFocus?.peer_percentile, rank: rFocus?.peer_rank, count: rFocus?.peer_count },
            tip: glossMap['total_return'],
          },
          {
            label: secIs3y ? '近3年年化' : '近1年收益',
            value: fmtPct(secVal, 2, { signed: true }),
            tone: valueTone(secVal),
            sub: secIs3y
              ? isValidNum(r3y?.sharpe)
                ? `3年夏普 ${fmtRatio(r3y?.sharpe, 2)}`
                : '不足3年窗口'
              : fmtRank(r1y?.peer_rank, r1y?.peer_count),
            peer: null,
            tip: glossMap[secIs3y ? 'ann_return' : 'total_return'],
          },
          {
            label: mddLbl,
            value: fmtPct(mddSrc?.max_drawdown, 2),
            tone: isValidNum(mddSrc?.max_drawdown) && (mddSrc?.max_drawdown ?? 0) < 0 ? ('neg' as const) : ('muted' as const),
            sub: mddSub,
            peer: null,
            tip: glossMap['max_drawdown'],
          },
          {
            label: `${focusLabel}夏普比率`,
            value: fmtRatio(rFocus?.sharpe, 2),
            tone: isValidNum(rFocus?.sharpe) ? ('zero' as const) : ('muted' as const),
            sub: isValidNum(rFocus?.volatility) ? `波动率 ${fmtPct(rFocus?.volatility, 1)}` : '—',
            peer: null,
            tip: glossMap['sharpe'],
          },
          {
            label: '全基金合并规模',
            value: fmtYi(rInc?.latest_net_asset),
            tone: 'zero' as const,
            sub: scaleSub,
            peer: null,
            tip: glossMap['merged_scale'],
          },
          {
            label: '综合年费率',
            value: isValidNum(rInc?.total_fee_rate_pct) ? `${rInc!.total_fee_rate_pct!.toFixed(2)}%${feeKnown ? '' : '*'}` : '—',
            tone: 'zero' as const,
            sub: feeSub,
            peer: null,
            tip: glossMap['total_fee'],
          },
        ];
      })();

  const statusText = prof.status === 'L' ? '存续' : prof.status === 'D' ? '已清盘' : '状态未知';
  const statusColors =
    prof.status === 'L'
      ? { bg: 'var(--neg-soft)', color: 'var(--neg)' }
      : prof.status === 'D'
        ? { bg: 'var(--pos-soft)', color: 'var(--pos)' }
        : { bg: 'var(--warn-soft)', color: 'var(--warn)' };

  const dqFiltered = (feesDq?.dq_detail ?? []).filter((r) => !dqRuleFilter || r.rule === dqRuleFilter);

  return (
    <div className="h-full overflow-y-auto px-5 pt-5 pb-8 lg:px-7">
      <div className="mx-auto max-w-[1260px] space-y-5">
        {/* === HERO HEADER === */}
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-md bg-[var(--brand-bg)] px-2 py-0.5 font-mono-num text-[11px] font-semibold text-[var(--brand-ink)]">
                {prof.ts_code}
              </span>
              <span
                className="rounded-md px-2 py-0.5 text-[11px] font-semibold"
                style={{ background: statusColors.bg, color: statusColors.color }}
              >
                {statusText}
              </span>
              {prof.fund_type && (
                <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--accent-ink)]">
                  {prof.fund_type}
                </span>
              )}
              <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)]">
                {prof.market === 'E' ? '场内' : prof.market === 'O' ? '场外' : '未知市场'}
              </span>
              {prof.invest_type && prof.invest_type !== prof.fund_type && (
                <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] text-[var(--ink-muted)]">
                  {prof.invest_type}
                </span>
              )}
              {isMoney && (
                <span className="rounded-md bg-[var(--neg-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--neg)]">
                  7日年化口径
                </span>
              )}
              {isUnrel && (
                <span className="rounded-md bg-[var(--pos-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--pos)]">
                  复权不可靠已隔离
                </span>
              )}
            </div>

            <h1 className="text-[22px] sm:text-[25px] font-bold tracking-[-0.025em] text-[var(--ink-primary)] leading-tight">
              {prof.name || prof.ts_code}
            </h1>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-[var(--ink-muted)]">
              <span>管理人：<strong className="font-medium text-[var(--ink-secondary)]">{prof.management || '—'}</strong></span>
              <span className="text-[var(--ink-faint)]">·</span>
              <span className="tabular-nums">成立：{prof.found_date || '—'}</span>
              {overview.current_managers && overview.current_managers.length > 0 && (
                <>
                  <span className="text-[var(--ink-faint)]">·</span>
                  <button
                    type="button"
                    onClick={() => setTab('scale')}
                    className="inline-flex items-center gap-1 rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[11.5px] font-medium text-[var(--accent-ink)] transition-colors hover:brightness-95"
                    title="点击查看完整基金经理任职时间线与履历"
                  >
                    <UserCheck className="h-3 w-3 shrink-0" />
                    <span>
                      现任：{overview.current_managers.slice(0, 2).map((m) => m.name).join(' / ')}
                      {overview.current_managers.length > 2 ? ` 等${overview.current_managers.length}人` : ''}
                      {isValidNum(overview.current_managers[0].tenure_years) ? ` (${overview.current_managers[0].tenure_years.toFixed(1)}年)` : ''}
                    </span>
                  </button>
                </>
              )}
              {prof.custodian && wide && (
                <>
                  <span className="text-[var(--ink-faint)]">·</span>
                  <span>托管：{prof.custodian}</span>
                </>
              )}
              {(prof.delist_date || prof.due_date) && (
                <>
                  <span className="text-[var(--ink-faint)]">·</span>
                  <span className="tabular-nums text-[var(--pos)]">终止：{prof.delist_date || prof.due_date}</span>
                </>
              )}
            </div>

            {/* Sibling share class switcher pills */}
            {prof.siblings.length > 1 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                <span className="text-[11px] text-[var(--ink-faint)]">同基金份额：</span>
                {prof.siblings.slice(0, 8).map((sib) => {
                  const self = sib.ts_code === prof.ts_code;
                  const sfx = shareSuffix(sib.name);
                  return (
                    <button
                      key={sib.ts_code}
                      type="button"
                      disabled={self}
                      onClick={() => onSwitchFund(sib.ts_code)}
                      className={`rounded-lg border px-2 py-0.5 font-mono-num text-[11px] font-medium transition-colors ${
                        self
                          ? 'border-[var(--brand-bg)] bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                          : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]'
                      }`}
                      title={sib.name || sib.ts_code}
                    >
                      {sib.ts_code}{sfx ? ` (${sfx})` : ''}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right actions */}
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => onToggleWatchlist(prof.ts_code, prof.name || prof.ts_code)}
              className={`flex items-center gap-1 rounded-xl border px-2.5 py-2 text-[12px] font-semibold transition-all ${
                inWatchlist
                  ? 'border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]'
                  : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--warn-border)] hover:text-[var(--warn)]'
              }`}
              title={inWatchlist ? '已收藏到我的自选（快捷键 S 移出）' : '收藏到我的自选观察池（快捷键 S）'}
            >
              <Star className={`h-3.5 w-3.5 ${inWatchlist ? 'fill-current' : ''}`} />
              <span className="hidden sm:inline">{inWatchlist ? '已自选' : '自选'}</span>
            </button>

            <button
              type="button"
              disabled={!inCompare && compareFull}
              onClick={() => onToggleCompare(prof.ts_code, prof.name || prof.ts_code)}
              className={`flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[12px] font-semibold transition-all disabled:opacity-40 ${
                inCompare
                  ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)] hover:bg-[var(--pos-soft)] hover:border-[var(--pos-border)] hover:text-[var(--pos)]'
                  : 'border-transparent bg-[var(--brand-bg)] text-[var(--brand-ink)] hover:bg-[var(--brand-bg-hover)]'
              }`}
              title={inCompare ? '点击从对比栏移出' : compareFull ? '对比栏已满 5 只' : '加入底部对比坞（快捷键 C）'}
            >
              {inCompare ? <Check className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              <span>{inCompare ? '已在对比' : '加入对比'}</span>
            </button>

            <button
              type="button"
              onClick={onToggleWide}
              className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-2 text-[12px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              title={wide ? '返回左表右详分栏视图' : '展开全宽沉浸详情'}
            >
              {wide ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
              <span className="hidden sm:inline">{wide ? '分栏' : '全宽'}</span>
            </button>
          </div>
        </header>

        {/* Contextual banners */}
        {isUnrel && (
          <Notice
            kind="danger"
            action={
              navType === 'adj_nav' ? (
                <button
                  type="button"
                  onClick={() => setNavType('unit_nav')}
                  className="shrink-0 rounded-lg bg-[var(--pos)] px-2.5 py-1 text-[11px] font-semibold text-white"
                >
                  切至单位净值
                </button>
              ) : undefined
            }
          >
            该基金在 M2 校验中被标记为 <code>adj_unreliable</code>（复权净值不可靠），v2 复权净值与 M5 净值指标已隔离置空，当前展示原始单位/累计净值与质量明细。
          </Notice>
        )}
        {isMoney && (
          <Notice kind="info">
            货币类/短期理财债不计算净值回撤与夏普比率，改按复利 7 日年化收益率展示（Tushare 摊余成本货基原始净值最新截止 2026-06-12）。
          </Notice>
        )}

        {/* === LIVE SCRUBBING BIG METRIC (Google Finance / Apple Stocks signature + Excess Return!) === */}
        {scrub && (
          <div className="flex flex-wrap items-end justify-between gap-3 pt-0.5">
            <div className="space-y-1">
              <div className="flex items-baseline gap-2.5 flex-wrap">
                <span
                  className="text-[36px] sm:text-[40px] font-bold leading-none tracking-[-0.03em] tabular-nums transition-colors duration-100"
                  style={{ color: toneColorVar(scrub.tone) }}
                >
                  {scrub.primaryText}
                </span>
                {!scrub.isMoney && (
                  <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink-secondary)]">
                    {scrub.horizonTag}
                  </span>
                )}
                <span className="text-[12.5px] font-medium tabular-nums text-[var(--ink-secondary)]">
                  {scrub.subText}
                </span>
                {scrub.scrubbing && (
                  <span className="rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)]">
                    实时读数
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2.5 text-[11.5px] tabular-nums text-[var(--ink-muted)]">
                <span>{scrub.dateText}</span>
                {scrub.bmkText && (
                  <>
                    <span className="text-[var(--ink-faint)]">·</span>
                    <span>同期基准 {scrub.bmkText}</span>
                  </>
                )}
                {!scrub.isMoney && isValidNum(scrub.excessVal) && (
                  <span
                    className="rounded-md px-1.5 py-0.5 text-[11px] font-bold"
                    style={{
                      color: scrub.excessVal >= 0 ? 'var(--pos)' : 'var(--neg)',
                      background: scrub.excessVal >= 0 ? 'var(--pos-soft)' : 'var(--neg-soft)',
                    }}
                    title="区间超额收益 = 基金区间涨跌幅 − 参考基准区间涨跌幅"
                  >
                    超额 {scrub.excessVal > 0 ? '+' : ''}{scrub.excessVal.toFixed(2)}%
                  </span>
                )}
              </div>
            </div>

            {prof.market === 'E' && series?.etf_premium?.latest && (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-right tabular-nums">
                <div className="text-[10px] text-[var(--ink-muted)]">场内折溢价 · {series.etf_premium.latest.date}</div>
                <div
                  className="text-[13px] font-bold"
                  style={{ color: series.etf_premium.latest.prem_pct >= 0 ? 'var(--pos)' : 'var(--neg)' }}
                >
                  {series.etf_premium.latest.prem_pct > 0 ? '+' : ''}
                  {series.etf_premium.latest.prem_pct.toFixed(2)}%
                  <span className="ml-1.5 text-[10.5px] font-normal text-[var(--ink-muted)]">
                    收 {series.etf_premium.latest.close.toFixed(3)}
                  </span>
                </div>
              </div>
            )}
          </div>
        )}

        {/* === UNDERLINE TABS === */}
        <div className="border-b border-[var(--border)]">
          <div className="no-scrollbar flex items-center gap-1 overflow-x-auto" role="tablist">
            {([
              ['perf', '走势与风险'],
              ['holdings', '持仓与配置'],
              ['scale', '规模与经理'],
              ['fees', '费率与体检'],
              ['windows', '全窗口指标'],
            ] as const).map(([key, lbl]) => {
              const active = tab === key;
              return (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(key)}
                  className={`relative shrink-0 px-3.5 py-2.5 text-[13px] font-semibold transition-colors whitespace-nowrap ${
                    active
                      ? 'text-[var(--ink-primary)]'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                  }`}
                >
                  {lbl}
                  {active && (
                    <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-[var(--accent)]" />
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* =============================================================
            TAB 1: 走势与风险
           ============================================================= */}
        {tab === 'perf' && (
          <div className="space-y-5 anim-fade">
            {/* Clickable 8-Horizon Quick-Scan Return Strip (replaces separate range pills + exposes all horizons at a glance!) */}
            <div className="space-y-3">
              <div className="grid grid-cols-4 sm:grid-cols-8 gap-1.5">
                {CHART_RANGES.map((r) => {
                  const winKey = r.key === 'all' ? 'inception' : r.key;
                  const mRow = byW[winKey];
                  const val = isMoney ? mRow?.money_7d_yield_mean : mRow?.total_return;
                  const active = preset === r.key;
                  const txt = isMoney ? fmtPct(val, 2) : fmtPct(val, 2, { signed: true });
                  const tone = isMoney
                    ? isValidNum(val) ? 'accent' : 'muted'
                    : valueTone(val);
                  return (
                    <button
                      key={r.key}
                      type="button"
                      onClick={() => setPreset(r.key)}
                      title={`点击切换走势图至 ${r.title}（M5 完整窗口：${mRow?.is_complete ? '是' : '未满/无'}）`}
                      className={`flex flex-col items-center justify-center rounded-xl border px-1.5 py-2 transition-all ${
                        active
                          ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-[var(--shadow-xs)]'
                          : 'border-[var(--border)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]'
                      }`}
                    >
                      <span className={`text-[10.5px] font-medium ${active ? 'text-[var(--accent-ink)] font-semibold' : 'text-[var(--ink-muted)]'}`}>
                        {r.title.replace('以来', '').replace('全部历史', '成立来')}
                      </span>
                      <span
                        className="mt-0.5 text-[12px] font-bold tabular-nums leading-tight"
                        style={{ color: toneColorVar(tone) }}
                      >
                        {txt}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Compact Chart Options Toolbar (non-money) */}
              {!isMoney && (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <div className="flex items-center rounded-xl bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)]">
                      {NAV_TYPE_OPTS.map((nt) => (
                        <button
                          key={nt.key}
                          type="button"
                          onClick={() => setNavType(nt.key)}
                          className={`rounded-[8px] px-2.5 py-1 text-[11px] font-medium transition-all ${
                            navType === nt.key
                              ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                              : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                          }`}
                        >
                          {nt.label}
                        </button>
                      ))}
                    </div>

                    <select
                      value={bmk}
                      onChange={(e) => {
                        setBmk(e.target.value);
                        if (e.target.value === 'none') setExcessMode(false);
                      }}
                      disabled={logScale}
                      aria-label="叠加参考指数"
                      className="max-w-[175px] rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-45"
                    >
                      <option value="none">不叠加参考指数</option>
                      {meta.indices.map((ix) => (
                        <option key={ix.ts_code} value={ix.ts_code}>
                          + {ix.name}
                        </option>
                      ))}
                    </select>

                    {bmk !== 'none' && !logScale && (
                      <button
                        type="button"
                        onClick={() => setExcessMode((v) => !v)}
                        className={`rounded-xl border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                          excessMode
                            ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--accent-ink)]'
                        }`}
                        title="切换查看相对基准的累计超额净值比曲线 ((1+基)/(1+指) - 1)"
                      >
                        超额曲线
                      </button>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setLogScale((v) => {
                          if (!v) setExcessMode(false);
                          return !v;
                        });
                      }}
                      className={`rounded-xl border px-2 py-1 text-[11px] font-medium transition-colors ${
                        logScale
                          ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                          : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                      }`}
                      title="对数坐标（查看长期复利斜率，开启时暂隐藏基准%）"
                    >
                      对数
                    </button>

                    {(overview.manager_changes?.length ?? 0) > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowMgrChanges((v) => !v)}
                        className={`rounded-xl border px-2 py-1 text-[11px] font-medium transition-colors ${
                          showMgrChanges
                            ? 'border-violet-400/50 bg-violet-500/15 text-violet-700 dark:text-violet-300'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                        }`}
                        title={`在净值图上标注基金经理上任竖线（共 ${overview.manager_changes!.length} 次变更）`}
                      >
                        换帅 ({overview.manager_changes!.length})
                      </button>
                    )}

                    {overview.dividends.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowDivs((v) => !v)}
                        className={`rounded-xl border px-2 py-1 text-[11px] font-medium transition-colors ${
                          showDivs
                            ? 'border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                        }`}
                        title={`在净值图上标记历史分红除息日（共 ${overview.dividends.length} 次）`}
                      >
                        分红 ({overview.dividends.length})
                      </button>
                    )}
                  </div>
                </div>
              )}

              {/* Primary ECharts Canvas */}
              <div className="relative rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] px-3 pt-3 pb-2 shadow-[var(--shadow-xs)]">
                {serLoading && !series ? (
                  <div className="skeleton h-[330px] w-full rounded-xl" />
                ) : (series?.is_money ? (series.money_7d?.d.length ?? 0) : (series?.nav.d.length ?? 0)) > 0 ? (
                  <div className={serLoading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
                    <EChart
                      option={mainChartOption}
                      height={wide ? 385 : 325}
                      onAxisHover={setHoverIdx}
                    />
                  </div>
                ) : (
                  <div className="flex h-[240px] items-center justify-center text-[13px] text-[var(--ink-muted)]">
                    当前净值口径暂无有效数据序列{isUnrel && navType === 'adj_nav' ? '（请切换“单位”或“累计”净值查看）' : ''}
                  </div>
                )}
              </div>
            </div>

            {/* 6-Card High-Craft Editorial KPI Grid with Beginner Glossary Tooltips & Peer Tracks */}
            <div className={`grid gap-2.5 ${wide ? 'grid-cols-2 sm:grid-cols-3 xl:grid-cols-6' : 'grid-cols-2 sm:grid-cols-3'}`}>
              {kpiCards.map((card) => (
                <div
                  key={card.label}
                  className="flex flex-col justify-between rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-3.5 py-3 shadow-[var(--shadow-xs)] transition-colors hover:border-[var(--border-strong)]"
                >
                  <div className="flex items-center justify-between gap-1 text-[11px] font-medium text-[var(--ink-muted)]">
                    <span className="truncate">{card.label}</span>
                    {card.tip && (
                      <MetricTip title={card.tip.term} body={card.tip.short} formula={card.tip.formula} />
                    )}
                  </div>
                  <div
                    className="mt-1.5 text-[20px] font-bold leading-tight tracking-[-0.02em] tabular-nums"
                    style={{ color: toneColorVar(card.tone) }}
                  >
                    {card.value}
                  </div>
                  {card.peer && isValidNum(card.peer.pct) ? (
                    <PeerTrack percentile={card.peer.pct} rank={card.peer.rank} count={card.peer.count} />
                  ) : (
                    <div className="mt-1.5 truncate text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                      {card.sub ?? '—'}
                    </div>
                  )}
                </div>
              ))}
            </div>

            {/* Drawdown & Rolling 1Y Return (non-money) */}
            {!isMoney && series && (series.drawdown.d.length > 1 || series.rolling_1y.d.length > 1) && (
              <div className={`grid gap-4 ${wide ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
                {series.drawdown.d.length > 1 && (
                  <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                    <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">动态回撤曲线</h3>
                        {glossMap['max_drawdown'] && (
                          <MetricTip
                            title={glossMap['max_drawdown'].term}
                            body={glossMap['max_drawdown'].short}
                            formula={glossMap['max_drawdown'].formula}
                          />
                        )}
                      </div>
                      {series.drawdown.summary && (
                        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                          峰 {series.drawdown.summary.peak_date} · 谷{' '}
                          <strong className="text-[var(--pos)]">
                            {(series.drawdown.summary.max_drawdown * 100).toFixed(2)}%
                          </strong>{' '}
                          ({series.drawdown.summary.trough_date})
                          {series.drawdown.summary.recovery_date ? ` · 修 ${series.drawdown.summary.recovery_date}` : ' · 尚未修复'}
                        </span>
                      )}
                    </div>
                    <EChart option={ddOption} height={225} />
                  </div>
                )}

                {series.rolling_1y.d.length > 1 && (
                  <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">滚动 1 年收益率</h3>
                        {isValidNum(series.rolling_1y.median) && (
                          <span className="rounded-md bg-[var(--warn-soft)] px-1.5 py-0.5 text-[10.5px] font-semibold tabular-nums text-[var(--warn)]">
                            中位 {series.rolling_1y.median > 0 ? '+' : ''}{series.rolling_1y.median.toFixed(1)}%
                          </span>
                        )}
                      </div>
                      <span className="text-[11px] text-[var(--ink-muted)]">
                        任意日持有满 365 天 · 45 日空窗保护
                      </span>
                    </div>
                    <EChart option={rollOption} height={225} />
                  </div>
                )}
              </div>
            )}

            {/* Yearly Return Bar Chart */}
            {overview.yearly_returns.length > 0 && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">
                      {isMoney ? '逐年 7 日年化均值' : '逐年收益率表现'}
                    </h3>
                    <p className="text-[11px] text-[var(--ink-muted)]">半透明带 * 为非完整自然年（成立首年或当年至今）</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowYearlyTbl((v) => !v)}
                    className="flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                  >
                    <span>{showYearlyTbl ? '收起明细' : '明细表'}</span>
                    {showYearlyTbl ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                  </button>
                </div>
                <EChart option={yearlyOption} height={wide ? 275 : 245} />

                {showYearlyTbl && (
                  <div className="mt-3 max-h-[260px] overflow-auto rounded-xl border border-[var(--border)]">
                    <table className="w-full text-[11.5px] tabular-nums">
                      <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                        <tr>
                          <th className="px-3 py-2 text-left font-semibold">年份</th>
                          <th className="px-3 py-2 text-left font-semibold">起止日</th>
                          <th className="px-3 py-2 text-right font-semibold">观测日</th>
                          <th className="px-3 py-2 text-right font-semibold">{isMoney ? '7日年化均值' : '收益率'}</th>
                          {!isMoney && <th className="px-3 py-2 text-right font-semibold">波动率</th>}
                          {!isMoney && <th className="px-3 py-2 text-right font-semibold">最大回撤</th>}
                          <th className="px-3 py-2 text-right font-semibold">同类排名</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-subtle)]">
                        {[...overview.yearly_returns].sort((a, b) => b.year - a.year).map((r) => (
                          <tr key={r.year} className="hover:bg-[var(--bg-hover)]">
                            <td className="px-3 py-1.5 font-semibold text-[var(--ink-primary)]">
                              {r.year}{r.is_full_year ? '' : '*'}
                            </td>
                            <td className="px-3 py-1.5 text-[var(--ink-muted)]">{r.start_date} ~ {r.end_date}</td>
                            <td className="px-3 py-1.5 text-right text-[var(--ink-muted)]">{r.obs_days ?? '—'}</td>
                            <td
                              className="px-3 py-1.5 text-right font-semibold"
                              style={{ color: isMoney ? 'var(--accent-ink)' : toneColorVar(valueTone(r.total_return)) }}
                            >
                              {isMoney ? fmtPct(r.money_7d_yield_mean, 3) : fmtPct(r.total_return, 2, { signed: true })}
                            </td>
                            {!isMoney && <td className="px-3 py-1.5 text-right text-[var(--ink-secondary)]">{fmtPct(r.volatility, 2)}</td>}
                            {!isMoney && <td className="px-3 py-1.5 text-right text-[var(--neg)]">{fmtPct(r.max_drawdown, 2)}</td>}
                            <td className="px-3 py-1.5 text-right text-[var(--ink-secondary)]">{fmtRank(r.peer_rank, r.peer_count, r.peer_percentile)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {/* ETF / LOF / REITs Premium / Discount */}
            {prof.market === 'E' && series?.etf_premium && series.etf_premium.d.length > 0 && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">场内折溢价率走势</h3>
                    {glossMap['etf_premium'] && (
                      <MetricTip
                        title={glossMap['etf_premium'].term}
                        body={glossMap['etf_premium'].short}
                        formula={glossMap['etf_premium'].formula}
                      />
                    )}
                  </div>
                  <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                    正值溢价（红）· 负值折价（绿）· 共 {series.etf_premium.d.length} 个交易日
                  </span>
                </div>
                <EChart option={etfPremOption} height={220} />
              </div>
            )}
          </div>
        )}

        {/* =============================================================
            TAB 2: 持仓与配置 (Pixel-Aligned Side-by-Side!)
           ============================================================= */}
        {tab === 'holdings' && (
          <div className="space-y-5 anim-fade">
            {holdLoading && !holdings ? (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="skeleton h-[340px] rounded-2xl" />
                <div className="skeleton h-[340px] rounded-2xl" />
              </div>
            ) : holdings ? (
              <>
                <div className={`grid gap-4 ${wide ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
                  {/* Asset allocation card */}
                  <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                    <div className="mb-2 flex h-8 items-center justify-between gap-2">
                      <div>
                        <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">资产配置随时间变化</h3>
                      </div>
                      <span className="text-[11px] text-[var(--ink-muted)]">
                        {holdings.asset.src_code && holdings.asset.src_code !== tsCode
                          ? `主份额 ${holdings.asset.src_code}`
                          : 'PIT 定期报告'}
                      </span>
                    </div>
                    {holdings.asset.stacked.dates.length > 0 ? (
                      <>
                        <EChart
                          option={makeStackedOption(holdings.asset.stacked.dates, holdings.asset.stacked.series)}
                          height={285}
                        />
                        <div className="mt-2 flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]">
                          <span className="text-[10.5px] text-[var(--ink-muted)]">
                            {holdings.asset.has_leverage_gt_100 ? '注：债券基金正回购杠杆可使占比 > 100%。' : `${holdings.asset.stacked.dates.length} 个报告期`}
                          </span>
                          <button
                            type="button"
                            onClick={() => setShowAssetTbl((v) => !v)}
                            className="text-[11px] font-medium text-[var(--accent)] hover:underline"
                          >
                            {showAssetTbl ? '收起明细' : '展开明细'}
                          </button>
                        </div>
                        {showAssetTbl && (
                          <div className="mt-2 max-h-[200px] overflow-auto rounded-lg border border-[var(--border)]">
                            <table className="w-full text-[11px] tabular-nums">
                              <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                                <tr>
                                  <th className="px-2.5 py-1.5 text-left">报告期</th>
                                  <th className="px-2.5 py-1.5 text-left">资产类别</th>
                                  <th className="px-2.5 py-1.5 text-right">占比(%)</th>
                                  <th className="px-2.5 py-1.5 text-left">来源</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[var(--border-subtle)]">
                                {holdings.asset.rows.slice(0, 120).map((r, i) => (
                                  <tr key={i}>
                                    <td className="px-2.5 py-1">{String(r.end_date ?? '')}</td>
                                    <td className="px-2.5 py-1">{String(r.asset_type ?? '')}</td>
                                    <td className="px-2.5 py-1 text-right">{isValidNum(r.ratio) ? r.ratio.toFixed(2) : '—'}</td>
                                    <td className="px-2.5 py-1 text-[var(--ink-muted)]">{String(r.source ?? '')}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="flex h-[220px] items-center justify-center text-[12px] text-[var(--ink-muted)]">
                        暂无资产配置数据（AkShare 近 3 年全市场补全正在后台持续推进）
                      </div>
                    )}
                  </div>

                  {/* Industry allocation card — EXACT same header height (h-8) & chart height (285) */}
                  <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                    <div className="mb-2 flex h-8 items-center justify-between gap-2">
                      <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">行业配置随时间变化</h3>
                      <div className="flex items-center gap-2">
                        {holdings.industry.src_code && holdings.industry.src_code !== tsCode && (
                          <span className="text-[10.5px] text-[var(--ink-muted)]">主份额 {holdings.industry.src_code}</span>
                        )}
                        <select
                          value={indTopN}
                          onChange={(e) => setIndTopN(Number(e.target.value))}
                          aria-label="展示前 N 大行业"
                          className="rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)] focus:outline-none"
                        >
                          {[5, 6, 8, 10, 12].map((n) => (
                            <option key={n} value={n}>前 {n} 行业</option>
                          ))}
                        </select>
                      </div>
                    </div>
                    {holdings.industry.stacked.dates.length > 0 ? (
                      <>
                        <EChart
                          option={makeStackedOption(holdings.industry.stacked.dates, holdings.industry.stacked.series)}
                          height={285}
                        />
                        <div className="mt-2 flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]">
                          <span className="text-[10.5px] text-[var(--ink-muted)]">
                            {holdings.industry.stacked.dates.length} 个报告期 · 底部图例可左右翻页
                          </span>
                          <button
                            type="button"
                            onClick={() => setShowIndTbl((v) => !v)}
                            className="text-[11px] font-medium text-[var(--accent)] hover:underline"
                          >
                            {showIndTbl ? '收起明细' : '展开明细'}
                          </button>
                        </div>
                        {showIndTbl && (
                          <div className="mt-2 max-h-[200px] overflow-auto rounded-lg border border-[var(--border)]">
                            <table className="w-full text-[11px] tabular-nums">
                              <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                                <tr>
                                  <th className="px-2.5 py-1.5 text-left">报告期</th>
                                  <th className="px-2.5 py-1.5 text-left">行业</th>
                                  <th className="px-2.5 py-1.5 text-right">占比(%)</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[var(--border-subtle)]">
                                {holdings.industry.rows.slice(0, 150).map((r, i) => (
                                  <tr key={i}>
                                    <td className="px-2.5 py-1">{String(r.end_date ?? '')}</td>
                                    <td className="px-2.5 py-1">{String(r.industry ?? '')}</td>
                                    <td className="px-2.5 py-1 text-right">{isValidNum(r.nav_ratio) ? r.nav_ratio.toFixed(2) : '—'}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="flex h-[220px] items-center justify-center text-[12px] text-[var(--ink-muted)]">
                        暂无行业配置数据（纯债/货基或待后台补全）
                      </div>
                    )}
                  </div>
                </div>

                {/* Top-10 Stock Holdings with animated horizontal weight bars */}
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">前十大股票持仓</h3>
                        {isValidNum(holdings.top10_meta.sum_ratio_pct) && !holdings.top10_meta.feeder_suppressed && (
                          <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--accent-ink)]">
                            合计 {holdings.top10_meta.sum_ratio_pct.toFixed(2)}%
                          </span>
                        )}
                      </div>
                      <p className="text-[11px] text-[var(--ink-muted)]">
                        {holdings.top10_meta.query_code !== tsCode ? `关联主份额 ${holdings.top10_meta.query_code} · ` : ''}
                        以全基金合并净资产作分母
                        {isValidNum(holdings.top10_meta.merged_net_asset) ? `（当期 ${fmtYi(holdings.top10_meta.merged_net_asset)}）` : ''}
                      </p>
                    </div>

                    {holdings.stock_periods.length > 0 && (
                      <select
                        value={
                          holdPeriodKey ||
                          `${holdings.stock_periods[0].end_date}|${holdings.stock_periods[0].source}|${holdings.stock_periods[0].ann_date ?? ''}`
                        }
                        onChange={(e) => setHoldPeriodKey(e.target.value)}
                        aria-label="选择持仓报告期"
                        className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1.5 text-[11.5px] tabular-nums text-[var(--ink-secondary)] focus:outline-none"
                      >
                        {holdings.stock_periods.map((p, i) => {
                          const k = `${p.end_date}|${p.source}|${p.ann_date ?? ''}`;
                          const ann = p.ann_date ? p.ann_date : p.ann_date_est ? `${p.ann_date_est}(估)` : '—';
                          return (
                            <option key={k + i} value={k}>
                              {p.end_date} · {p.source} · 公告 {ann}
                            </option>
                          );
                        })}
                      </select>
                    )}
                  </div>

                  {(holdings.top10_meta.feeder_suppressed || holdings.top10_meta.note) && (
                    <div className="mb-3">
                      <Notice kind="info">
                        {holdings.top10_meta.note || '该基金为 ETF 联接基金，Tushare 原始前十大持仓占比口径易含目标 ETF 穿透重复，按 M5 口径已抑制占比汇总展示，仅保留明细。'}
                      </Notice>
                    </div>
                  )}

                  {holdings.top10.length > 0 ? (
                    <div className="overflow-x-auto">
                      <table className="w-full text-[12px] tabular-nums">
                        <thead className="border-b border-[var(--border)] text-[11px] text-[var(--ink-muted)]">
                          <tr>
                            <th className="w-10 py-2 text-left font-semibold">#</th>
                            <th className="py-2 text-left font-semibold">代码</th>
                            <th className="py-2 text-left font-semibold">股票简称</th>
                            <th className="py-2 text-right font-semibold">持仓市值 (万元)</th>
                            <th className="py-2 text-right font-semibold">持股数 (万股)</th>
                            <th className="w-[210px] py-2 pl-4 text-left font-semibold">占合并净资产比</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-subtle)]">
                          {holdings.top10.map((h, i) => {
                            const maxPct = Math.max(10, ...holdings.top10.map((x) => x.ratio_pct ?? 0));
                            const barW = isValidNum(h.ratio_pct) ? Math.min(100, (h.ratio_pct / maxPct) * 100) : 0;
                            return (
                              <tr key={`${h.symbol}-${i}`} className="hover:bg-[var(--bg-hover)]">
                                <td className="py-2.5 font-mono-num text-[11px] text-[var(--ink-faint)]">{h.rank ?? i + 1}</td>
                                <td className="py-2.5 font-mono-num text-[var(--ink-secondary)]">{h.symbol ?? '—'}</td>
                                <td className="py-2.5 font-semibold text-[var(--ink-primary)]">{h.stock_name || '—'}</td>
                                <td className="py-2.5 text-right text-[var(--ink-secondary)]">
                                  {isValidNum(h.mkv_wan) ? h.mkv_wan.toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—'}
                                </td>
                                <td className="py-2.5 text-right text-[var(--ink-muted)]">
                                  {isValidNum(h.amount_wan) ? h.amount_wan.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—'}
                                </td>
                                <td className="py-2.5 pl-4">
                                  {isValidNum(h.ratio_pct) ? (
                                    <div className="flex items-center gap-2.5">
                                      <div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                                        <div
                                          className="h-full rounded-full transition-all duration-500"
                                          style={{ width: `${barW}%`, background: 'var(--accent)' }}
                                        />
                                      </div>
                                      <span className="w-12 text-right font-semibold text-[var(--ink-primary)]">
                                        {h.ratio_pct.toFixed(2)}%
                                      </span>
                                    </div>
                                  ) : (
                                    <span className="text-[var(--ink-faint)]">—</span>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="py-10 text-center text-[12px] text-[var(--ink-muted)]">暂无前十大股票持仓明细</div>
                  )}
                </div>

                {/* Bond Holdings (when present) */}
                {holdings.bonds.rows.length > 0 && (
                  <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                    <div className="mb-3 flex items-center justify-between">
                      <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">最新债券持仓明细</h3>
                      <span className="text-[11px] text-[var(--ink-muted)]">
                        {holdings.bonds.rows.length} 条 · 来源 {holdings.bonds.src_code}
                      </span>
                    </div>
                    <div className="max-h-[280px] overflow-auto">
                      <table className="w-full text-[12px] tabular-nums">
                        <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-surface)] text-[11px] text-[var(--ink-muted)]">
                          <tr>
                            <th className="py-2 text-left font-semibold">报告期</th>
                            <th className="py-2 text-left font-semibold">债券代码</th>
                            <th className="py-2 text-left font-semibold">债券简称</th>
                            <th className="py-2 text-right font-semibold">市值 (万元)</th>
                            <th className="py-2 text-right font-semibold">占净值比(%)</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-subtle)]">
                          {holdings.bonds.rows.map((b, i) => (
                            <tr key={i} className="hover:bg-[var(--bg-hover)]">
                              <td className="py-2 text-[var(--ink-muted)]">{String(b.end_date ?? '—')}</td>
                              <td className="py-2 font-mono-num text-[var(--ink-secondary)]">{String(b.bond_code ?? b.symbol ?? '—')}</td>
                              <td className="py-2 font-medium text-[var(--ink-primary)]">{String(b.bond_name ?? '—')}</td>
                              <td className="py-2 text-right text-[var(--ink-secondary)]">
                                {isValidNum(b.mkv) ? Number(b.mkv).toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—'}
                              </td>
                              <td className="py-2 text-right font-semibold text-[var(--ink-primary)]">
                                {isValidNum(b.nav_ratio) ? `${Number(b.nav_ratio).toFixed(2)}%` : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </>
            ) : null}
          </div>
        )}

        {/* =============================================================
            TAB 3: 规模与经理
           ============================================================= */}
        {tab === 'scale' && (
          <div className="space-y-5 anim-fade">
            {smLoading && !scaleMgr ? (
              <div className="space-y-4">
                <div className="skeleton h-[300px] rounded-2xl" />
                <div className="skeleton h-[260px] rounded-2xl" />
              </div>
            ) : scaleMgr ? (
              <>
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                  <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">全基金合并规模与本份额走势</h3>
                    <span className="text-[11px] text-[var(--ink-muted)]">
                      {scaleMgr.is_quarterly
                        ? '已自动桥接 2026Q1→Q2 合并净资产披露口径切换'
                        : '暂无季末报告 · 已展示非季末日度份额回退序列'}
                    </span>
                  </div>
                  {scaleMgr.scale.length > 0 ? (
                    <EChart option={scaleOption} height={295} />
                  ) : (
                    <div className="py-12 text-center text-[12px] text-[var(--ink-muted)]">暂无规模与份额记录</div>
                  )}
                </div>

                <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                  <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">基金经理任职时间线</h3>
                      {scaleMgr.close_date && (
                        <span className="rounded bg-[var(--pos-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--pos)]">
                          已清盘 · 截断至 {scaleMgr.close_date}
                        </span>
                      )}
                      {scaleMgr.null_begin_count > 0 && (
                        <span className="rounded bg-[var(--warn-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--warn)]">
                          {scaleMgr.null_begin_count} 条缺任职起日（未杜撰）
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] text-[var(--ink-muted)]">
                      蓝色 = 现任 · 灰色 = 历任 · 共 {scaleMgr.managers.length} 条记录
                    </span>
                  </div>

                  {scaleMgr.manager_timeline.length > 0 ? (
                    <EChart
                      option={mgrGanttOption}
                      height={Math.min(440, Math.max(170, scaleMgr.manager_timeline.length * 28 + 56))}
                    />
                  ) : (
                    <div className="py-8 text-center text-[12px] text-[var(--ink-muted)]">暂无可绘制的任职区间</div>
                  )}

                  {/* Manager cards with expandable resumes */}
                  {scaleMgr.managers.length > 0 && (
                    <div className="mt-4 divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border)]">
                      {scaleMgr.managers.map((m, i) => {
                        const isCur = !m.end_date && !scaleMgr.close_date;
                        const open = expandedMgr === i;
                        return (
                          <div key={`${m.name}-${m.begin_date}-${i}`} className="px-3.5 py-2.5">
                            <div
                              className="flex cursor-pointer items-center justify-between gap-3"
                              onClick={() => setExpandedMgr(open ? null : i)}
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                <span className="text-[13px] font-semibold text-[var(--ink-primary)]">{m.name}</span>
                                {isCur && (
                                  <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)]">
                                    现任
                                  </span>
                                )}
                                {m.edu && <span className="text-[11px] text-[var(--ink-muted)]">{m.edu}</span>}
                                {m.gender && <span className="text-[11px] text-[var(--ink-faint)]">{m.gender}</span>}
                              </div>
                              <div className="flex items-center gap-2 text-[11.5px] tabular-nums text-[var(--ink-muted)] shrink-0">
                                <span>{m.begin_date || '起日缺失'} → {m.end_date || (scaleMgr.close_date ? `${scaleMgr.close_date}(止)` : '至今')}</span>
                                {m.resume && (open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />)}
                              </div>
                            </div>
                            {open && m.resume && (
                              <p className="mt-2 rounded-lg bg-[var(--bg-subtle)]/70 p-2.5 text-[11.5px] leading-relaxed text-[var(--ink-secondary)]">
                                {m.resume}
                              </p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </>
            ) : null}
          </div>
        )}

        {/* =============================================================
            TAB 4: 费率与体检
           ============================================================= */}
        {tab === 'fees' && (
          <div className="space-y-5 anim-fade">
            {fdLoading && !feesDq ? (
              <div className="space-y-4">
                <div className="skeleton h-[220px] rounded-2xl" />
                <div className="skeleton h-[220px] rounded-2xl" />
              </div>
            ) : feesDq ? (
              <>
                {/* Fee Schedule */}
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                  <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">运作费与申赎阶梯费率表</h3>
                    <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                      主表登记：管理费 {isValidNum(feesDq.basic_m_fee) ? `${feesDq.basic_m_fee.toFixed(2)}%` : '—'} · 托管费{' '}
                      {isValidNum(feesDq.basic_c_fee) ? `${feesDq.basic_c_fee.toFixed(2)}%` : '—'}
                    </span>
                  </div>
                  {feesDq.fees.length > 0 ? (
                    <div className="max-h-[340px] overflow-auto">
                      <table className="w-full text-[12px] tabular-nums">
                        <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-surface)] text-[11px] text-[var(--ink-muted)]">
                          <tr>
                            <th className="py-2 text-left font-semibold">费用类型</th>
                            <th className="py-2 text-left font-semibold">适用条件</th>
                            <th className="py-2 text-right font-semibold">费率</th>
                            <th className="py-2 text-left pl-4 font-semibold">来源</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-subtle)]">
                          {feesDq.fees.map((f, i) => (
                            <tr key={i} className="hover:bg-[var(--bg-hover)]">
                              <td className="py-2 font-medium text-[var(--ink-primary)]">{f.fee_type}</td>
                              <td className="py-2 text-[var(--ink-secondary)]">{f.cond_raw || '—'}</td>
                              <td className="py-2 text-right font-semibold text-[var(--ink-primary)]">
                                {isValidNum(f.rate)
                                  ? `${f.rate.toFixed(2)}%`
                                  : isValidNum(f.fixed_fee)
                                    ? `${f.fixed_fee} 元/笔`
                                    : f.raw_rate || '—'}
                              </td>
                              <td className="py-2 pl-4 text-[11px] text-[var(--ink-muted)]">{f.source || '—'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="py-8 text-center text-[12px] text-[var(--ink-muted)]">暂无阶梯费率明细</div>
                  )}
                </div>

                {/* Exact SQL-aggregated Data Quality Inspector */}
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {feesDq.dq_total === 0 ? (
                        <ShieldCheck className="h-4 w-4 text-[var(--neg)]" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 text-[var(--warn)]" />
                      )}
                      <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">数据质量体检记录</h3>
                      <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--ink-secondary)]">
                        精确总计 {fmtInt(feesDq.dq_total)} 条
                      </span>
                    </div>
                    {feesDq.dq_total > feesDq.dq_shown && (
                      <span className="text-[11px] text-[var(--ink-muted)]">
                        规则汇总统计全量；明细表展示最新 {feesDq.dq_shown} 条
                      </span>
                    )}
                  </div>

                  {feesDq.dq_total === 0 ? (
                    <div className="rounded-xl bg-[var(--neg-soft)] px-4 py-3 text-[12.5px] text-[var(--neg)]">
                      该基金当前在 <code>data_quality_issue</code> 中无异常校验记录。
                    </div>
                  ) : (
                    <>
                      <div className="mb-3 flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          onClick={() => setDqRuleFilter('')}
                          className={`rounded-full px-2.5 py-1 text-[11px] font-medium ${
                            !dqRuleFilter
                              ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                              : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)]'
                          }`}
                        >
                          全部 ({fmtInt(feesDq.dq_total)})
                        </button>
                        {feesDq.dq_summary.map((s, i) => (
                          <button
                            key={`${s.table_name}-${s.rule}-${s.resolved}-${i}`}
                            type="button"
                            onClick={() => setDqRuleFilter(dqRuleFilter === s.rule ? '' : s.rule)}
                            className={`rounded-full px-2.5 py-1 text-[11px] font-medium tabular-nums transition-colors ${
                              dqRuleFilter === s.rule
                                ? 'bg-[var(--accent)] text-white'
                                : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                            }`}
                          >
                            {s.rule} · {fmtInt(s.issue_count)} {s.resolved ? '(已解)' : ''}
                          </button>
                        ))}
                      </div>
                      <div className="max-h-[280px] overflow-auto rounded-xl border border-[var(--border)]">
                        <table className="w-full text-[11.5px] tabular-nums">
                          <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                            <tr>
                              <th className="px-3 py-1.5 text-left font-semibold">日期</th>
                              <th className="px-3 py-1.5 text-left font-semibold">表</th>
                              <th className="px-3 py-1.5 text-left font-semibold">规则</th>
                              <th className="px-3 py-1.5 text-left font-semibold">状态</th>
                              <th className="px-3 py-1.5 text-left font-semibold">详情</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border-subtle)]">
                            {dqFiltered.map((d, i) => (
                              <tr key={i} className="hover:bg-[var(--bg-hover)]">
                                <td className="px-3 py-1.5 font-mono-num whitespace-nowrap">{d.date || '—'}</td>
                                <td className="px-3 py-1.5 font-mono-num text-[var(--ink-muted)] whitespace-nowrap">{d.table_name}</td>
                                <td className="px-3 py-1.5 font-mono-num text-[var(--ink-primary)] whitespace-nowrap">{d.rule}</td>
                                <td className="px-3 py-1.5 whitespace-nowrap">
                                  <span className={`rounded px-1.5 py-0.5 text-[10px] ${d.resolved ? 'bg-[var(--neg-soft)] text-[var(--neg)]' : 'bg-[var(--warn-soft)] text-[var(--warn)]'}`}>
                                    {d.resolved ? '已解决' : '待关注'}
                                  </span>
                                </td>
                                <td className="px-3 py-1.5 text-[var(--ink-secondary)] max-w-[360px] truncate" title={d.detail ?? ''}>
                                  {d.detail || '—'}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}
                </div>

                {/* Code Lineage & SCD2 History (when present) */}
                {(feesDq.lineage.length > 0 || feesDq.history.length > 1) && (
                  <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)] space-y-3">
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">代码谱系与 SCD2 变更历史</h3>
                    {feesDq.lineage.length > 0 && (
                      <div className="space-y-1.5">
                        {feesDq.lineage.map((l, i) => (
                          <div key={i} className="flex flex-wrap items-center gap-2 rounded-lg bg-[var(--bg-subtle)]/60 px-3 py-2 text-[12px]">
                            <span className="font-mono-num font-semibold">{l.old_code}</span>
                            <span className="text-[var(--ink-faint)]">→</span>
                            <span className="font-mono-num font-semibold text-[var(--accent-ink)]">{l.new_code}</span>
                            {l.relation_type && <span className="rounded bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10.5px]">{l.relation_type}</span>}
                            {l.effective_date && <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">{l.effective_date}</span>}
                          </div>
                        ))}
                      </div>
                    )}
                    {feesDq.history.length > 0 && (
                      <div className="overflow-x-auto">
                        <table className="w-full text-[11.5px] tabular-nums">
                          <thead className="border-b border-[var(--border)] text-[var(--ink-muted)]">
                            <tr>
                              <th className="py-1.5 text-left">生效区间</th>
                              <th className="py-1.5 text-left">名称</th>
                              <th className="py-1.5 text-left">类型</th>
                              <th className="py-1.5 text-right">管理/托管费</th>
                              <th className="py-1.5 text-left pl-3">变更字段</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border-subtle)]">
                            {feesDq.history.map((h, i) => (
                              <tr key={i}>
                                <td className="py-1.5 whitespace-nowrap text-[var(--ink-muted)]">
                                  {h.valid_from || '—'} ~ {h.is_current ? '当前' : h.valid_to || '—'}
                                </td>
                                <td className="py-1.5 font-medium text-[var(--ink-primary)]">{h.name || '—'}</td>
                                <td className="py-1.5 text-[var(--ink-secondary)]">{h.fund_type || '—'}</td>
                                <td className="py-1.5 text-right text-[var(--ink-secondary)]">
                                  {isValidNum(h.m_fee) ? `${h.m_fee}%` : '—'} / {isValidNum(h.c_fee) ? `${h.c_fee}%` : '—'}
                                </td>
                                <td className="py-1.5 pl-3 text-[var(--ink-muted)]">{h.change_fields || '初始快照'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : null}
          </div>
        )}

        {/* =============================================================
            TAB 5: 全窗口指标 (All 10 M5 windows)
           ============================================================= */}
        {tab === 'windows' && (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)] anim-fade">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">
                  全部 10 个滚动窗口指标（快照日 {overview.snapshot_date}）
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
                  downloadCsv(`finbase_${prof.ts_code}_windows_${overview.snapshot_date}.csv`, hdr, rs);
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
                    <th>窗口</th>
                    <th>完整</th>
                    <th>起止区间</th>
                    {isMoney ? (
                      <>
                        <th>7日年化均值</th>
                        <th>最新7日年化</th>
                      </>
                    ) : (
                      <>
                        <th>区间收益</th>
                        <th>年化收益</th>
                        <th>最大回撤</th>
                        <th>当前回撤</th>
                        <th>波动率</th>
                        <th>夏普</th>
                        <th>索提诺</th>
                        <th>卡玛</th>
                        <th>Alpha</th>
                        <th>Beta</th>
                        <th>跟踪误差</th>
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
                    return (
                      <tr key={w} className={isCur ? 'bg-[var(--bg-active)]/60' : ''}>
                        <td>
                          <span className={isCur ? 'font-bold text-[var(--accent-ink)]' : ''}>
                            {meta.window_labels[w] ?? w}
                          </span>
                          <span className="ml-1.5 font-mono text-[10px] text-[var(--ink-faint)]">{w}</span>
                        </td>
                        <td className="text-right">
                          <span className={`inline-block h-2 w-2 rounded-full ${m?.is_complete ? 'bg-emerald-500' : 'bg-slate-300 dark:bg-slate-600'}`} />
                        </td>
                        <td className="text-right text-[11px] text-[var(--ink-muted)]">
                          {m?.start_date ? `${m.start_date} ~ ${m.as_of_nav_date ?? m.end_date}` : '—'}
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
                            <td className="text-right text-[var(--ink-secondary)]">{fmtPct(m?.current_drawdown, 2)}</td>
                            <td className="text-right">{fmtPct(m?.volatility, 2)}</td>
                            <td className="text-right font-medium">{fmtRatio(m?.sharpe, 2)}</td>
                            <td className="text-right">{fmtRatio(m?.sortino, 2)}</td>
                            <td className="text-right">{fmtRatio(m?.calmar, 2)}</td>
                            <td className="text-right" style={{ color: toneColorVar(valueTone(m?.alpha)) }}>
                              {fmtPct(m?.alpha, 2, { signed: true })}
                            </td>
                            <td className="text-right">{fmtRatio(m?.beta, 2)}</td>
                            <td className="text-right">{fmtPct(m?.tracking_error, 2)}</td>
                            <td className="text-right">{fmtPct(m?.monthly_win_rate, 1)}</td>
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
        )}

        {/* Quiet Stage 1 Disclaimer Footer */}
        <footer className="border-t border-[var(--border-subtle)] pt-4 text-[11px] text-[var(--ink-faint)] flex flex-wrap items-center justify-between gap-2">
          <span>FinBase 第一阶段只读数据底座 · 仅提供确定性指标计算与客观可视化，不构成投资建议，不含打分、预测或选基算法。</span>
          <span className="tabular-nums">PostgreSQL READ ONLY · {meta.calc_version}/{meta.nav_adj_version}</span>
        </footer>
      </div>
    </div>
  );
}
