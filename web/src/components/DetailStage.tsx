import { useEffect, useMemo, useState } from 'react';
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  Maximize2,
  Minimize2,
  MoveHorizontal,
  Plus,
  Sparkles,
  Star,
  UserCheck,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { getChartPalette } from '../lib/chartTheme';
import {
  CHART_RANGES,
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
import { AllWindowsTab } from './detail/AllWindowsTab';
import { DetailNotice } from './detail/DetailNotice';
import { FeesDqTab } from './detail/FeesDqTab';
import { HoldingsTab } from './detail/HoldingsTab';
import { PerfHistoryCard } from './detail/PerfHistoryCard';
import { ScaleManagersTab } from './detail/ScaleManagersTab';
import {
  buildDrawdownOption,
  buildEtfPremOption,
  buildMainChartOption,
  buildRolling1yOption,
  buildYearlyOption,
} from './detail/detailCharts';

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
  onOpenManager: (personKey: string | null, name: string) => void;
  onOpenStock: (symbol: string, stockName?: string | null) => void;
  onFilterByType?: (fundType: string) => void;
  onToggleWide: () => void;
  onFundLoaded?: (code: string, name: string) => void;
}

const NAV_TYPE_OPTS = [
  { key: 'adj_nav', label: '复权 v2' },
  { key: 'unit_nav', label: '单位' },
  { key: 'accum_nav', label: '累计' },
] as const;

function formatFundAge(foundDate: string | null | undefined, endDate: string | null | undefined): string | null {
  if (!foundDate || !endDate) return null;
  const f = new Date(foundDate);
  const e = new Date(endDate);
  if (Number.isNaN(f.getTime()) || Number.isNaN(e.getTime()) || e < f) return null;
  const totalDays = Math.floor((e.getTime() - f.getTime()) / 86_400_000);
  const years = Math.floor(totalDays / 365);
  const remDays = totalDays - years * 365;
  return years > 0 ? `已成立 ${years}年${remDays}天` : `已成立 ${remDays}天`;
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
  onOpenManager,
  onOpenStock,
  onFilterByType,
  onToggleWide,
  onFundLoaded,
}: DetailStageProps) {
  const [tab, setTab] = useState<DetailTab>('perf');
  const [overview, setOverview] = useState<FundOverviewResponse | null>(null);
  const [ovLoading, setOvLoading] = useState(true);
  const [ovErr, setOvErr] = useState<string | null>(null);

  const [navType, setNavType] = useState<'adj_nav' | 'unit_nav' | 'accum_nav'>('adj_nav');
  const [preset, setPreset] = useState<string>('3y');
  const [tenureStart, setTenureStart] = useState<string | null>(null);
  const [bmk, setBmk] = useState<string>('none');
  const [logScale, setLogScale] = useState(false);
  const [showDivs, setShowDivs] = useState(false);
  const [showMgrChanges, setShowMgrChanges] = useState(false);
  const [excessMode, setExcessMode] = useState(false);

  const [series, setSeries] = useState<FundSeriesResponse | null>(null);
  const [serLoading, setSerLoading] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [dragRange, setDragRange] = useState<[number, number] | null>(null);
  const [showYearlyTbl, setShowYearlyTbl] = useState(false);

  const [holdings, setHoldings] = useState<HoldingsResponse | null>(null);
  const [holdLoading, setHoldLoading] = useState(false);
  const [indTopN, setIndTopN] = useState(8);
  const [holdPeriodKey, setHoldPeriodKey] = useState('');
  const [scaleMgr, setScaleMgr] = useState<ScaleManagersResponse | null>(null);
  const [smLoading, setSmLoading] = useState(false);
  const [feesDq, setFeesDq] = useState<FeesDqResponse | null>(null);
  const [fdLoading, setFdLoading] = useState(false);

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
    setDragRange(null);
    setTenureStart(null);
    setHoldings(null);
    setHoldPeriodKey('');
    setScaleMgr(null);
    setFeesDq(null);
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
        setNavType(p.is_adj_unreliable ? 'unit_nav' : 'adj_nav');
        setBmk(p.is_money || p.is_adj_unreliable ? 'none' : p.default_benchmark || '000300.SH');
      })
      .catch((e) => { if ((e as Error).name !== 'AbortError') setOvErr((e as Error).message); })
      .finally(() => { if (!ctrl.signal.aborted) setOvLoading(false); });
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
    setDragRange(null);
    api
      .fundSeries(tsCode, { navType, benchmark: bmk, preset, startDate: tenureStart }, ctrl.signal)
      .then((res) => setSeries(res))
      .catch(() => {})
      .finally(() => { if (!ctrl.signal.aborted) setSerLoading(false); });
    return () => ctrl.abort();
  }, [tsCode, overviewReadyForCode, navType, bmk, preset, tenureStart]);

  // 3. Lazy load Holdings tab
  useEffect(() => {
    if (tab !== 'holdings' || !overviewReadyForCode) return;
    const ctrl = new AbortController();
    setHoldLoading(true);
    const [rd, src, ad] = holdPeriodKey ? holdPeriodKey.split('|') : ['', '', ''];
    api
      .fundHoldings(tsCode, { topN: indTopN, reportDate: rd || undefined, source: src || undefined, annDate: ad || undefined }, ctrl.signal)
      .then((res) => setHoldings(res))
      .catch(() => {})
      .finally(() => { if (!ctrl.signal.aborted) setHoldLoading(false); });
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
      .finally(() => { if (!ctrl.signal.aborted) setSmLoading(false); });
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
      .finally(() => { if (!ctrl.signal.aborted) setFdLoading(false); });
    return () => ctrl.abort();
  }, [tab, tsCode, overviewReadyForCode, feesDq?.ts_code]);

  const bmkPctByDate = useMemo(() => {
    const m = new Map<string, number>();
    if (series?.benchmark) {
      const { d, pct } = series.benchmark;
      for (let i = 0; i < d.length; i++) m.set(d[i], pct[i]);
    }
    return m;
  }, [series?.benchmark]);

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

    const { d, v } = series.nav;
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
    const horizonTag = tenureStart
      ? excessMode && bName ? '现任任期超额' : '现任任期累计'
      : rangeMeta ? `${rangeMeta.title}${excessMode && bName ? '相对超额' : '累计'}` : '区间累计';

    return {
      isMoney: false as const,
      scrubbing: hoverIdx !== null && hoverIdx >= 0 && hoverIdx < d.length,
      horizonTag,
      primaryText: chgPct !== null ? `${chgPct > 0 ? '+' : ''}${chgPct.toFixed(2)}%` : '—',
      tone: chgPct === null ? ('muted' as const) : chgPct > 1e-6 ? ('pos' as const) : chgPct < -1e-6 ? ('neg' as const) : ('zero' as const),
      dateText: hoverIdx !== null ? `${d[0]} → ${d[i]}` : `${d[0]} → ${d[d.length - 1]}`,
      subText: `${navLbl} ${vi.toFixed(4)}${navType !== 'unit_nav' && isValidNum(unitI) ? ` · 单位 ${unitI.toFixed(4)}` : ''}`,
      bmkText: bName && effB !== undefined ? `${bName} ${effB > 0 ? '+' : ''}${effB.toFixed(2)}%` : null,
      excessVal,
    };
  }, [series, tsCode, hoverIdx, navType, bmkPctByDate, idxMap, preset, excessMode, tenureStart]);

  const mainChartOption = useMemo(
    () => buildMainChartOption({ series, tsCode, cp, logScale, showDivs, showMgrChanges, excessMode, overview, bmkPctByDate, idxMap, navType }),
    [series, tsCode, cp, logScale, showDivs, showMgrChanges, excessMode, overview, bmkPctByDate, idxMap, navType],
  );
  const ddOption = useMemo(() => buildDrawdownOption(series?.drawdown, cp), [series?.drawdown, cp]);
  const rollOption = useMemo(() => buildRolling1yOption(series?.rolling_1y, cp), [series?.rolling_1y, cp]);
  const yearlyOption = useMemo(() => buildYearlyOption(overview, cp), [overview, cp]);
  const etfPremOption = useMemo(() => buildEtfPremOption(series?.etf_premium, cp), [series?.etf_premium, cp]);

  const dragStats = useMemo(() => {
    if (!dragRange || !series || series.is_money || !series.nav.d.length) return null;
    const { d: dArr, v: vArr } = series.nav;
    const a = Math.max(0, Math.min(dArr.length - 1, dragRange[0]));
    const b = Math.max(0, Math.min(dArr.length - 1, dragRange[1]));
    if (b <= a) return null;
    const v0 = vArr[a], v1 = vArr[b];
    if (!isValidNum(v0) || !isValidNum(v1) || v0 <= 0) return null;
    const retPct = (v1 / v0 - 1) * 100;
    const d0 = dArr[a], d1 = dArr[b];
    const calDays = Math.max(1, Math.round((new Date(d1).getTime() - new Date(d0).getTime()) / 86_400_000));
    const annPct = calDays >= 365 && v1 / v0 > 0 ? (Math.pow(v1 / v0, 365 / calDays) - 1) * 100 : null;
    let peak = v0, mdd = 0;
    for (let i = a; i <= b; i++) {
      if (vArr[i] > peak) peak = vArr[i];
      const dd = peak > 0 ? vArr[i] / peak - 1 : 0;
      if (dd < mdd) mdd = dd;
    }
    let bmkRetPct: number | null = null;
    if (series.benchmark && series.benchmark.d.length > 1) {
      const bmMap = new Map<string, number>();
      for (let i = 0; i < series.benchmark.d.length; i++) bmMap.set(series.benchmark.d[i], series.benchmark.close[i]);
      let b0: number | undefined, b1: number | undefined;
      for (let i = a; i <= b; i++) {
        const cv = bmMap.get(dArr[i]);
        if (cv !== undefined) {
          if (b0 === undefined) b0 = cv;
          b1 = cv;
        }
      }
      if (b0 !== undefined && b1 !== undefined && b0 > 0) bmkRetPct = (b1 / b0 - 1) * 100;
    }
    return {
      d0, d1, calDays, obsDays: b - a + 1, retPct, annPct, mddPct: mdd * 100,
      bmkRetPct, excessPct: bmkRetPct !== null ? retPct - bmkRetPct : null,
    };
  }, [dragRange, series]);

  const rollExp = useMemo(() => {
    const r = series?.rolling_1y?.r ?? [];
    const d = series?.rolling_1y?.d ?? [];
    if (r.length < 2) return null;
    let posCnt = 0, maxV = -Infinity, minV = Infinity, maxD = '', minD = '';
    for (let i = 0; i < r.length; i++) {
      if (r[i] > 0) posCnt++;
      if (r[i] > maxV) { maxV = r[i]; maxD = d[i] ?? ''; }
      if (r[i] < minV) { minV = r[i]; minD = d[i] ?? ''; }
    }
    return { posProb: (posCnt / r.length) * 100, median: series?.rolling_1y?.median ?? null, maxV, maxD, minV, minD, obs: r.length };
  }, [series?.rolling_1y]);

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
        <DetailNotice kind="danger">加载基金 {tsCode} 失败：{ovErr ?? '未找到记录'}</DetailNotice>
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

  const kpiCards = isMoney
    ? (() => {
        const secLbl = focusW !== '3y' ? '近3年 7日年化均值' : '近1年 7日年化均值';
        const secRow = focusW !== '3y' ? r3y : r1y;
        return [
          { label: `${focusLabel} 7日年化`, value: fmtPct(rFocus?.money_7d_yield_mean, 3), tone: isValidNum(rFocus?.money_7d_yield_mean) ? ('accent' as const) : ('muted' as const), sub: null as string | null, peer: { pct: rFocus?.peer_percentile, rank: rFocus?.peer_rank, count: rFocus?.peer_count }, tip: glossMap['money_7d'] },
          { label: '最新 7日年化', value: fmtPct(rInc?.money_7d_yield_latest, 3), tone: isValidNum(rInc?.money_7d_yield_latest) && (rInc?.money_7d_yield_latest ?? 0) > 0 ? ('pos' as const) : ('muted' as const), sub: rInc?.as_of_nav_date ? `截至 ${rInc.as_of_nav_date}` : '—', peer: null, tip: glossMap['money_7d'] },
          { label: secLbl, value: fmtPct(secRow?.money_7d_yield_mean, 3), tone: isValidNum(secRow?.money_7d_yield_mean) ? ('zero' as const) : ('muted' as const), sub: isValidNum(secRow?.money_7d_yield_mean) ? null : '不足窗口期', peer: { pct: secRow?.peer_percentile, rank: secRow?.peer_rank, count: secRow?.peer_count }, tip: glossMap['money_7d'] },
          { label: '成立来 7日年化', value: fmtPct(rInc?.money_7d_yield_mean, 3), tone: isValidNum(rInc?.money_7d_yield_mean) ? ('zero' as const) : ('muted' as const), sub: fmtRank(rInc?.peer_rank, rInc?.peer_count), peer: null, tip: glossMap['money_7d'] },
          { label: '全基金合并规模', value: fmtYi(rInc?.latest_net_asset), tone: 'zero' as const, sub: scaleSub, peer: null, tip: glossMap['merged_scale'] },
          { label: '综合年费率', value: fmtPct(rInc?.total_fee_rate_pct, 2, { alreadyPct: true }), tone: 'zero' as const, sub: feeSub, peer: null, tip: glossMap['total_fee'] },
        ];
      })()
    : (() => {
        const secIs3y = focusW !== '3y';
        const secVal = secIs3y ? r3y?.ann_return : r1y?.total_return;
        const mddSrc = isValidNum(rFocus?.max_drawdown) ? rFocus : rInc;
        const mddLbl = isValidNum(rFocus?.max_drawdown) ? `${focusLabel}最大回撤` : '成立来最大回撤';
        const curDdVal = mddSrc?.current_drawdown;
        const mddSub = isValidNum(curDdVal)
          ? Math.abs(curDdVal) < 1e-6 ? '当前处于窗口新高 (0.00%)' : `当前回撤 ${fmtPct(curDdVal, 2)}${mddSrc?.mdd_trough_date ? ` · 谷 ${mddSrc.mdd_trough_date.slice(2)}` : ''}`
          : mddSrc?.mdd_trough_date ? `谷底 ${mddSrc.mdd_trough_date}` : '—';
        return [
          { label: `${focusLabel}收益`, value: fmtPct(rFocus?.total_return, 2, { signed: true }), tone: valueTone(rFocus?.total_return), sub: isValidNum(rFocus?.peer_percentile) ? null : isValidNum(rFocus?.total_return) ? '暂无同类排名' : '未满窗口期', peer: { pct: rFocus?.peer_percentile, rank: rFocus?.peer_rank, count: rFocus?.peer_count }, tip: glossMap['total_return'] },
          { label: secIs3y ? '近3年年化' : '近1年收益', value: fmtPct(secVal, 2, { signed: true }), tone: valueTone(secVal), sub: secIs3y ? (isValidNum(r3y?.sharpe) ? `3年夏普 ${fmtRatio(r3y?.sharpe, 2)}` : '不足3年窗口') : fmtRank(r1y?.peer_rank, r1y?.peer_count), peer: null, tip: glossMap[secIs3y ? 'ann_return' : 'total_return'] },
          { label: mddLbl, value: fmtPct(mddSrc?.max_drawdown, 2), tone: isValidNum(mddSrc?.max_drawdown) && (mddSrc?.max_drawdown ?? 0) < 0 ? ('neg' as const) : ('muted' as const), sub: mddSub, peer: null, tip: glossMap['max_drawdown'] },
          { label: `${focusLabel}夏普比率`, value: fmtRatio(rFocus?.sharpe, 2), tone: isValidNum(rFocus?.sharpe) ? ('zero' as const) : ('muted' as const), sub: isValidNum(rFocus?.volatility) ? `波动率 ${fmtPct(rFocus?.volatility, 1)}` : '—', peer: null, tip: glossMap['sharpe'] },
          { label: '全基金合并规模', value: fmtYi(rInc?.latest_net_asset), tone: 'zero' as const, sub: scaleSub, peer: null, tip: glossMap['merged_scale'] },
          { label: '综合年费率', value: isValidNum(rInc?.total_fee_rate_pct) ? `${rInc!.total_fee_rate_pct!.toFixed(2)}%${feeKnown ? '' : '*'}` : '—', tone: 'zero' as const, sub: feeSub, peer: null, tip: glossMap['total_fee'] },
        ];
      })();

  const statusText = prof.status === 'L' ? '存续' : prof.status === 'D' ? '已清盘' : '状态未知';
  const statusColors = prof.status === 'L'
    ? { bg: 'var(--neg-soft)', color: 'var(--neg)' }
    : prof.status === 'D'
      ? { bg: 'var(--pos-soft)', color: 'var(--pos)' }
      : { bg: 'var(--warn-soft)', color: 'var(--warn)' };

  return (
    <div className="canvas-stage h-full overflow-y-auto px-4 pt-4 pb-10 lg:px-7">
      <div className="mx-auto max-w-[1280px] space-y-5">
        {/* === ARCHITECTURAL HERO STAGE === */}
        <section className="hero-stage rounded-[22px] px-5 pt-5 pb-0" data-tone={scrub?.tone || 'accent'}>
          <div className="relative z-10 space-y-4">
            <header className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1 space-y-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="rounded-lg bg-[var(--brand-bg)] px-2.5 py-0.5 font-mono-num text-[11px] font-bold tracking-[0.02em] text-[var(--brand-ink)] shadow-[var(--shadow-xs)]">
                    {prof.ts_code}
                  </span>
                  {prof.status !== 'L' && (
                    <span className="rounded-lg px-2 py-0.5 text-[11px] font-semibold" style={{ background: statusColors.bg, color: statusColors.color }}>
                      {statusText}
                    </span>
                  )}
                  {prof.fund_type && (
                    <button
                      type="button"
                      onClick={() => onFilterByType?.(prof.fund_type!)}
                      className="rounded-lg bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--accent-ink)] transition-colors hover:bg-[var(--accent)] hover:text-white"
                      title={`点击在左侧列表筛选全部「${prof.fund_type}」同类基金`}
                    >
                      {prof.fund_type}
                    </button>
                  )}
                  {prof.market === 'E' && (
                    <span className="rounded-lg border border-[var(--accent-border)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-semibold text-[var(--accent-ink)]">场内交易</span>
                  )}
                  {prof.invest_type && prof.invest_type !== prof.fund_type && (
                    <span className="rounded-lg bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] text-[var(--ink-muted)]">{prof.invest_type}</span>
                  )}
                  {isMoney && (
                    <span className="rounded-lg bg-[var(--neg-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--neg)]">7日年化口径</span>
                  )}
                  {isUnrel && (
                    <span className="rounded-lg bg-[var(--pos-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--pos)]">复权不可靠已隔离</span>
                  )}
                </div>

                <h1 className="text-[23px] sm:text-[27px] font-extrabold tracking-[-0.03em] text-[var(--ink-primary)] leading-[1.15]">
                  {prof.name || prof.ts_code}
                </h1>

                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[12px] text-[var(--ink-muted)]">
                  <span className="font-medium text-[var(--ink-secondary)]">{prof.management || '—'}</span>
                  <span className="text-[var(--ink-faint)]">·</span>
                  <span className="tabular-nums">
                    {prof.found_date ? `${prof.found_date} 成立` : '—'}
                    {(() => {
                      const ageStr = formatFundAge(
                        prof.found_date,
                        prof.status === 'D' ? (prof.delist_date || prof.due_date || overview.snapshot_date) : overview.snapshot_date,
                      );
                      return ageStr ? ` (${ageStr})` : '';
                    })()}
                  </span>
                  {overview.current_managers && overview.current_managers.length > 0 && (
                    <>
                      <span className="text-[var(--ink-faint)]">·</span>
                      <div className="inline-flex flex-wrap items-center gap-1">
                        <span className="text-[11.5px] text-[var(--ink-muted)]">现任</span>
                        {overview.current_managers.slice(0, 3).map((m) => {
                          const retNote = isMoney
                            ? (isValidNum(m.tenure_y7d_mean) ? ` · 本基金任期7日年化均值 ${(m.tenure_y7d_mean * 100).toFixed(2)}%` : '')
                            : (isValidNum(m.tenure_return) ? ` · 本基金任期回报 ${m.tenure_return > 0 ? '+' : ''}${(m.tenure_return * 100).toFixed(2)}%` : '');
                          return (
                            <button
                              key={`${m.name}-${m.begin_date ?? ''}`}
                              type="button"
                              onClick={() => onOpenManager(m.person_key ?? null, m.name)}
                              className="group inline-flex items-center gap-1 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2 py-[1px] text-[11.5px] font-semibold text-[var(--accent-ink)] transition-all hover:bg-[var(--accent)] hover:text-white"
                              title={`点击穿透查看 ${m.name} 在管及历任的全部基金${retNote}`}
                            >
                              <UserCheck className="h-3 w-3 shrink-0" />
                              <span>{m.name}{isValidNum(m.tenure_years) ? ` ${m.tenure_years.toFixed(1)}年` : ''}</span>
                              <ArrowUpRight className="h-3 w-3 opacity-70 group-hover:opacity-100" />
                            </button>
                          );
                        })}
                        {overview.current_managers.length > 3 && (
                          <button type="button" onClick={() => setTab('scale')} className="text-[11px] font-medium text-[var(--accent)] hover:underline">
                            +{overview.current_managers.length - 3}人
                          </button>
                        )}
                      </div>
                    </>
                  )}
                  {(prof.delist_date || prof.due_date) && (
                    <>
                      <span className="text-[var(--ink-faint)]">·</span>
                      <span className="tabular-nums text-[var(--pos)]">终止 {prof.delist_date || prof.due_date}</span>
                    </>
                  )}
                </div>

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
                            self ? 'border-[var(--brand-bg)] bg-[var(--brand-bg)] text-[var(--brand-ink)]' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]'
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

              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => onToggleWatchlist(prof.ts_code, prof.name || prof.ts_code)}
                  className={`flex items-center gap-1 rounded-xl border px-2.5 py-2 text-[12px] font-semibold transition-all ${
                    inWatchlist ? 'border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--warn-border)] hover:text-[var(--warn)]'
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
                    inCompare ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)] hover:bg-[var(--pos-soft)] hover:border-[var(--pos-border)] hover:text-[var(--pos)]' : 'border-transparent bg-[var(--brand-bg)] text-[var(--brand-ink)] hover:bg-[var(--brand-bg-hover)]'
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

            {isUnrel && (
              <DetailNotice
                kind="danger"
                action={navType === 'adj_nav' ? (
                  <button type="button" onClick={() => setNavType('unit_nav')} className="shrink-0 rounded-lg bg-[var(--pos)] px-2.5 py-1 text-[11px] font-semibold text-white">
                    切至单位净值
                  </button>
                ) : undefined}
              >
                该基金在 M2 校验中被标记为 <code>adj_unreliable</code>（复权净值不可靠），v2 复权净值与 M5 净值指标已隔离置空，当前展示原始单位/累计净值与质量明细。
              </DetailNotice>
            )}
            {isMoney && (
              <DetailNotice kind="info">
                货币类/短期理财债不计算净值回撤与夏普比率，改按 7 日年化收益率展示（优先采用 AkShare 官方每日 7 日年化，历史缺口由 Tushare 复利净值无缝衔接）。
              </DetailNotice>
            )}

            {scrub && (
              <div className="flex flex-wrap items-end justify-between gap-3 pt-0.5">
                <div className="space-y-1">
                  <div className="flex items-baseline gap-2.5 flex-wrap">
                    <span className="text-[36px] sm:text-[40px] font-bold leading-none tracking-[-0.03em] tabular-nums transition-colors duration-100" style={{ color: toneColorVar(scrub.tone) }}>
                      {scrub.primaryText}
                    </span>
                    {!scrub.isMoney && (
                      <span className="rounded-md bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink-secondary)]">{scrub.horizonTag}</span>
                    )}
                    <span className="text-[12.5px] font-medium tabular-nums text-[var(--ink-secondary)]">{scrub.subText}</span>
                    {scrub.scrubbing && (
                      <span className="rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)]">实时读数</span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2.5 text-[11.5px] tabular-nums text-[var(--ink-muted)]">
                    <span>{scrub.dateText}</span>
                    {scrub.bmkText && (<><span className="text-[var(--ink-faint)]">·</span><span>同期基准 {scrub.bmkText}</span></>)}
                    {!scrub.isMoney && isValidNum(scrub.excessVal) && (
                      <span
                        className="rounded-md px-1.5 py-0.5 text-[11px] font-bold"
                        style={{ color: scrub.excessVal >= 0 ? 'var(--pos)' : 'var(--neg)', background: scrub.excessVal >= 0 ? 'var(--pos-soft)' : 'var(--neg-soft)' }}
                        title="区间超额收益 = 基金区间涨跌幅 − 参考基准区间涨跌幅"
                      >
                        超额 {scrub.excessVal > 0 ? '+' : ''}{scrub.excessVal.toFixed(2)}%
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  {overview.latest_daily && (
                    !isMoney ? (
                      <div
                        className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-right tabular-nums"
                        title={
                          isValidNum(overview.latest_daily.accum_nav)
                            ? `累计净值 ${overview.latest_daily.accum_nav.toFixed(4)} · 日涨跌按${overview.latest_daily.ret_basis === 'unit' ? '单位净值' : '复权净值(v2)'}计算`
                            : undefined
                        }
                      >
                        <div className="text-[10px] text-[var(--ink-muted)]">
                          最新单位净值 · {overview.latest_daily.date.slice(5)}
                        </div>
                        <div className="flex items-baseline justify-end gap-2">
                          <span className="text-[14px] font-extrabold text-[var(--ink-primary)]">
                            {isValidNum(overview.latest_daily.unit_nav) ? overview.latest_daily.unit_nav.toFixed(4) : '—'}
                          </span>
                          {isValidNum(overview.latest_daily.daily_return_pct) && (
                            <span
                              className="text-[12px] font-bold"
                              style={{ color: toneColorVar(valueTone(overview.latest_daily.daily_return_pct)) }}
                            >
                              日 {overview.latest_daily.daily_return_pct > 0 ? '+' : ''}
                              {overview.latest_daily.daily_return_pct.toFixed(2)}%
                            </span>
                          )}
                        </div>
                      </div>
                    ) : isValidNum(overview.latest_daily.income_per_10k) ? (
                      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-right tabular-nums">
                        <div className="text-[10px] text-[var(--ink-muted)]">
                          每万份收益 · {overview.latest_daily.date.slice(5)}
                        </div>
                        <div className="text-[14px] font-extrabold text-[var(--ink-primary)]">
                          ¥{overview.latest_daily.income_per_10k.toFixed(4)}
                        </div>
                      </div>
                    ) : null
                  )}
                  {prof.market === 'E' && series?.etf_premium?.latest && (
                    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-right tabular-nums">
                      <div className="text-[10px] text-[var(--ink-muted)]">场内折溢价 · {series.etf_premium.latest.date}</div>
                      <div className="text-[13px] font-bold" style={{ color: series.etf_premium.latest.prem_pct >= 0 ? 'var(--pos)' : 'var(--neg)' }}>
                        {series.etf_premium.latest.prem_pct > 0 ? '+' : ''}{series.etf_premium.latest.prem_pct.toFixed(2)}%
                        <span className="ml-1.5 text-[10.5px] font-normal text-[var(--ink-muted)]">收 {series.etf_premium.latest.close.toFixed(3)}</span>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            <div className="-mx-5 border-t border-[var(--border-subtle)] px-5 pt-0.5">
              <div className="no-scrollbar flex items-center gap-1 overflow-x-auto" role="tablist">
                {([['perf', '走势与风险'], ['holdings', '持仓与配置'], ['scale', '规模与经理'], ['fees', '费率与分红'], ['windows', '全窗口指标']] as const).map(([key, lbl]) => {
                  const active = tab === key;
                  return (
                    <button
                      key={key}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => setTab(key)}
                      className={`relative shrink-0 px-3.5 py-2.5 text-[13px] font-semibold transition-colors whitespace-nowrap ${
                        active ? 'text-[var(--ink-primary)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                      }`}
                    >
                      {lbl}
                      {active && <span className="absolute inset-x-2 bottom-0 h-[2.5px] rounded-full bg-[var(--accent)]" />}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </section>

        {/* TAB 1: 走势与风险 */}
        {tab === 'perf' && (
          <div className="space-y-5 anim-fade">
            <div className="space-y-3">
              <div className="grid grid-cols-4 sm:grid-cols-8 gap-1.5">
                {CHART_RANGES.map((r) => {
                  const winKey = r.key === 'all' ? 'inception' : r.key;
                  const mRow = byW[winKey];
                  const val = isMoney ? mRow?.money_7d_yield_mean : mRow?.total_return;
                  const active = !tenureStart && preset === r.key;
                  const txt = isMoney ? fmtPct(val, 2) : fmtPct(val, 2, { signed: true });
                  const tone = isMoney ? (isValidNum(val) ? 'accent' : 'muted') : valueTone(val);
                  return (
                    <button
                      key={r.key}
                      type="button"
                      onClick={() => { setTenureStart(null); setPreset(r.key); }}
                      title={`点击切换走势图至 ${r.title}（M5 完整窗口：${mRow?.is_complete ? '是' : '未满/无'}）`}
                      className={`flex flex-col items-center justify-center rounded-xl border px-1.5 py-2 transition-all ${
                        active ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-[var(--shadow-xs)]' : 'border-[var(--border)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]'
                      }`}
                    >
                      <span className={`text-[10.5px] font-medium ${active ? 'text-[var(--accent-ink)] font-semibold' : 'text-[var(--ink-muted)]'}`}>
                        {r.title.replace('以来', '').replace('全部历史', '成立来')}
                      </span>
                      <span className="mt-0.5 text-[12px] font-bold tabular-nums leading-tight" style={{ color: toneColorVar(tone) }}>{txt}</span>
                    </button>
                  );
                })}
              </div>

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
                            navType === nt.key ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                          }`}
                        >
                          {nt.label}
                        </button>
                      ))}
                    </div>

                    <select
                      value={bmk}
                      onChange={(e) => { setBmk(e.target.value); if (e.target.value === 'none') setExcessMode(false); }}
                      disabled={logScale}
                      aria-label="叠加参考指数"
                      className="max-w-[175px] rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-secondary)] focus:border-[var(--accent)] focus:outline-none disabled:opacity-45"
                    >
                      <option value="none">不叠加参考指数</option>
                      {meta.indices.map((ix) => <option key={ix.ts_code} value={ix.ts_code}>+ {ix.name}</option>)}
                    </select>

                    {bmk !== 'none' && !logScale && (
                      <button
                        type="button"
                        onClick={() => setExcessMode((v) => !v)}
                        className={`rounded-xl border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                          excessMode ? 'border-[var(--accent)] bg-[var(--accent)] text-white' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--accent-ink)]'
                        }`}
                        title="切换查看相对基准的累计超额净值比曲线 ((1+基)/(1+指) - 1)"
                      >
                        超额曲线
                      </button>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {(() => {
                      const curMgrs = (overview.current_managers ?? []).filter((m) => m.begin_date);
                      if (!curMgrs.length) return null;
                      const anchorMgr = [...curMgrs].sort((a, b) => (a.begin_date! < b.begin_date! ? -1 : 1))[0];
                      const on = tenureStart === anchorMgr.begin_date;
                      return (
                        <button
                          type="button"
                          onClick={() => setTenureStart(on ? null : anchorMgr.begin_date!)}
                          className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1 text-[11px] font-semibold transition-all ${
                            on ? 'border-[var(--accent)] bg-[var(--accent)] text-white shadow-[var(--shadow-xs)]' : 'border-[var(--accent-border)] bg-[var(--accent-soft)]/70 text-[var(--accent-ink)] hover:bg-[var(--accent-soft)]'
                          }`}
                          title={`一键将净值与回撤曲线切至现任经理 ${anchorMgr.name} 上任日（${anchorMgr.begin_date}）至今，排除前任历史干扰`}
                        >
                          <UserCheck className="h-3 w-3" />
                          <span>现任任期{isValidNum(anchorMgr.tenure_years) ? ` (${anchorMgr.tenure_years.toFixed(1)}年)` : ''}</span>
                        </button>
                      );
                    })()}
                    <button
                      type="button"
                      onClick={() => setLogScale((v) => { if (!v) setExcessMode(false); return !v; })}
                      className={`rounded-xl border px-2 py-1 text-[11px] font-medium transition-colors ${
                        logScale ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent-ink)]' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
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
                          showMgrChanges ? 'border-violet-400/50 bg-violet-500/15 text-violet-700 dark:text-violet-300' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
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
                          showDivs ? 'border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]' : 'border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                        }`}
                        title={`在净值图上标记历史分红除息日（共 ${overview.dividends.length} 次）`}
                      >
                        分红 ({overview.dividends.length})
                      </button>
                    )}
                  </div>
                </div>
              )}

              <div className="surface-card relative rounded-2xl px-3.5 pt-3 pb-2.5">
                {!isMoney && !dragStats && (series?.nav.d.length ?? 0) > 2 && (
                  <div className="mb-1 flex items-center justify-end gap-1.5 text-[10.5px] text-[var(--ink-faint)]">
                    <MoveHorizontal className="h-3 w-3" />
                    <span>横向拖拽测算区间 · 光标联动</span>
                  </div>
                )}

                {dragStats && (
                  <div className="glass-hud mb-2 flex items-center justify-between gap-2.5 rounded-xl px-3 py-2 text-[11.5px] tabular-nums anim-fade">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 min-w-0">
                      <span className="inline-flex items-center gap-1 font-semibold text-[var(--accent-ink)] shrink-0">
                        <Sparkles className="h-3.5 w-3.5" />
                        区间测算
                      </span>
                      <span className="font-mono-num text-[var(--ink-secondary)]">{dragStats.d0} → {dragStats.d1}（{dragStats.calDays}天）</span>
                      <span>涨跌 <strong style={{ color: toneColorVar(valueTone(dragStats.retPct)) }}>{dragStats.retPct > 0 ? '+' : ''}{dragStats.retPct.toFixed(2)}%</strong></span>
                      {dragStats.annPct !== null && (
                        <span>年化 <strong style={{ color: toneColorVar(valueTone(dragStats.annPct)) }}>{dragStats.annPct > 0 ? '+' : ''}{dragStats.annPct.toFixed(2)}%</strong></span>
                      )}
                      <span>最大回撤 <strong className="text-[var(--neg)]">{dragStats.mddPct.toFixed(2)}%</strong></span>
                      {dragStats.bmkRetPct !== null && (
                        <span>
                          基准 {dragStats.bmkRetPct > 0 ? '+' : ''}{dragStats.bmkRetPct.toFixed(2)}%
                          {dragStats.excessPct !== null && (
                            <strong
                              className="ml-1.5 rounded px-1 py-0.5 text-[10.5px]"
                              style={{ color: dragStats.excessPct >= 0 ? 'var(--pos)' : 'var(--neg)', background: dragStats.excessPct >= 0 ? 'var(--pos-soft)' : 'var(--neg-soft)' }}
                            >
                              超额 {dragStats.excessPct > 0 ? '+' : ''}{dragStats.excessPct.toFixed(2)}%
                            </strong>
                          )}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => setDragRange(null)}
                      className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                    >
                      <X className="h-3 w-3" />
                      <span>清除</span>
                    </button>
                  </div>
                )}

                {serLoading && !series ? (
                  <div className="skeleton h-[330px] w-full rounded-xl" />
                ) : (series?.is_money ? (series.money_7d?.d.length ?? 0) : (series?.nav.d.length ?? 0)) > 0 ? (
                  <div className={serLoading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
                    <EChart
                      option={mainChartOption}
                      height={wide ? 390 : 330}
                      group={!isMoney ? 'detail-time-sync' : undefined}
                      onAxisHover={setHoverIdx}
                      enableRangeDrag={!isMoney}
                      selectedRange={dragRange}
                      onRangeChange={setDragRange}
                    />
                  </div>
                ) : (
                  <div className="flex h-[240px] items-center justify-center text-[13px] text-[var(--ink-muted)]">
                    当前净值口径暂无有效数据序列{isUnrel && navType === 'adj_nav' ? '（请切换“单位”或“累计”净值查看）' : ''}
                  </div>
                )}
              </div>
            </div>

            <div className={`grid gap-3 ${wide ? 'grid-cols-2 sm:grid-cols-3 xl:grid-cols-6' : 'grid-cols-2 sm:grid-cols-3'}`}>
              {kpiCards.map((card) => (
                <div key={card.label} className="kpi-bento flex flex-col justify-between rounded-2xl px-4 py-3.5">
                  <div className="flex items-center justify-between gap-1 text-[11px] font-semibold text-[var(--ink-muted)]">
                    <span className="truncate">{card.label}</span>
                    {card.tip && <MetricTip title={card.tip.term} body={card.tip.short} formula={card.tip.formula} />}
                  </div>
                  <div className="mt-1.5 text-[21px] font-extrabold leading-tight tracking-[-0.025em] tabular-nums" style={{ color: toneColorVar(card.tone) }}>
                    {card.value}
                  </div>
                  {card.peer && isValidNum(card.peer.pct) ? (
                    <PeerTrack percentile={card.peer.pct} rank={card.peer.rank} count={card.peer.count} />
                  ) : (
                    <div className="mt-1.5 truncate text-[10.5px] tabular-nums text-[var(--ink-muted)]">{card.sub ?? '—'}</div>
                  )}
                </div>
              ))}
            </div>

            <PerfHistoryCard
              key={prof.ts_code}
              tsCode={prof.ts_code}
              overview={overview}
              meta={meta}
              activePreset={tenureStart ? '' : preset}
              onSelectHorizon={(k) => {
                setTenureStart(null);
                setPreset(k);
              }}
            />

            {!isMoney && series && (series.drawdown.d.length > 1 || series.rolling_1y.d.length > 1) && (
              <div className={`grid gap-4 ${wide ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
                {series.drawdown.d.length > 1 && (
                  <div className="surface-card rounded-2xl p-4">
                    <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">动态回撤曲线</h3>
                        {glossMap['max_drawdown'] && (
                          <MetricTip title={glossMap['max_drawdown'].term} body={glossMap['max_drawdown'].short} formula={glossMap['max_drawdown'].formula} />
                        )}
                      </div>
                      {series.drawdown.summary && (
                        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                          峰 {series.drawdown.summary.peak_date} · 谷 <strong className="text-[var(--neg)]">{(series.drawdown.summary.max_drawdown * 100).toFixed(2)}%</strong> ({series.drawdown.summary.trough_date})
                          {series.drawdown.summary.recovery_date ? ` · 修 ${series.drawdown.summary.recovery_date}` : ' · 尚未修复'}
                        </span>
                      )}
                    </div>
                    <EChart option={ddOption} height={230} group="detail-time-sync" />
                  </div>
                )}

                {series.rolling_1y.d.length > 1 && (
                  <div className="surface-card rounded-2xl p-4">
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">滚动 1 年持有体验</h3>
                      <span className="text-[10.5px] text-[var(--ink-muted)]">任意日买入持满 365 天 · {rollExp?.obs ?? 0} 个观测日</span>
                    </div>
                    {rollExp && (
                      <div className="mb-2.5 grid grid-cols-4 gap-1.5 text-center tabular-nums">
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-2 py-1.5">
                          <div className="text-[10px] text-[var(--ink-muted)]">正收益概率</div>
                          <div className="text-[13px] font-extrabold" style={{ color: rollExp.posProb >= 50 ? 'var(--pos)' : 'var(--neg)' }}>{rollExp.posProb.toFixed(1)}%</div>
                        </div>
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-2 py-1.5">
                          <div className="text-[10px] text-[var(--ink-muted)]">收益中位数</div>
                          <div className="text-[13px] font-extrabold" style={{ color: toneColorVar(valueTone(rollExp.median)) }}>
                            {isValidNum(rollExp.median) ? `${rollExp.median > 0 ? '+' : ''}${rollExp.median.toFixed(1)}%` : '—'}
                          </div>
                        </div>
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-2 py-1.5" title={`最佳满1年截止日：${rollExp.maxD}`}>
                          <div className="text-[10px] text-[var(--ink-muted)]">历史最好1年</div>
                          <div className="text-[13px] font-extrabold text-[var(--pos)]">{rollExp.maxV > 0 ? '+' : ''}{rollExp.maxV.toFixed(1)}%</div>
                        </div>
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-2 py-1.5" title={`最差满1年截止日：${rollExp.minD}`}>
                          <div className="text-[10px] text-[var(--ink-muted)]">历史最差1年</div>
                          <div className="text-[13px] font-extrabold text-[var(--neg)]">{rollExp.minV > 0 ? '+' : ''}{rollExp.minV.toFixed(1)}%</div>
                        </div>
                      </div>
                    )}
                    <EChart option={rollOption} height={195} />
                  </div>
                )}
              </div>
            )}

            {overview.yearly_returns.length > 0 && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">{isMoney ? '逐年 7 日年化均值' : '逐年收益率表现'}</h3>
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
                            <td className="px-3 py-1.5 font-semibold text-[var(--ink-primary)]">{r.year}{r.is_full_year ? '' : '*'}</td>
                            <td className="px-3 py-1.5 text-[var(--ink-muted)]">{r.start_date} ~ {r.end_date}</td>
                            <td className="px-3 py-1.5 text-right text-[var(--ink-muted)]">{r.obs_days ?? '—'}</td>
                            <td className="px-3 py-1.5 text-right font-semibold" style={{ color: isMoney ? 'var(--accent-ink)' : toneColorVar(valueTone(r.total_return)) }}>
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

            {prof.market === 'E' && series?.etf_premium && series.etf_premium.d.length > 0 && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
                <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">场内折溢价率走势</h3>
                    {glossMap['etf_premium'] && (
                      <MetricTip title={glossMap['etf_premium'].term} body={glossMap['etf_premium'].short} formula={glossMap['etf_premium'].formula} />
                    )}
                  </div>
                  <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                    正值溢价（红）· 负值折价（绿）· 共 {series.etf_premium.d.length} 个交易日
                  </span>
                </div>
                <EChart option={etfPremOption} height={220} group="detail-time-sync" />
              </div>
            )}
          </div>
        )}

        {/* TAB 2: 持仓与配置 */}
        {tab === 'holdings' && (
          <HoldingsTab
            key={tsCode}
            tsCode={tsCode}
            isMoney={isMoney}
            wide={wide}
            cp={cp}
            holdings={holdings}
            loading={holdLoading}
            indTopN={indTopN}
            onChangeIndTopN={setIndTopN}
            holdPeriodKey={holdPeriodKey}
            onChangeHoldPeriodKey={setHoldPeriodKey}
            onOpenStock={onOpenStock}
          />
        )}

        {/* TAB 3: 规模与经理 */}
        {tab === 'scale' && (
          <ScaleManagersTab
            key={tsCode}
            scaleMgr={scaleMgr}
            loading={smLoading}
            cp={cp}
            onOpenManager={onOpenManager}
          />
        )}

        {/* TAB 4: 费率与分红 */}
        {tab === 'fees' && (
          <FeesDqTab
            key={tsCode}
            prof={prof}
            isUnrel={isUnrel}
            feesDq={feesDq}
            loading={fdLoading}
            onSwitchFund={onSwitchFund}
          />
        )}

        {/* TAB 5: 全窗口指标 */}
        {tab === 'windows' && (
          <AllWindowsTab
            tsCode={prof.ts_code}
            snapshotDate={overview.snapshot_date}
            isMoney={isMoney}
            focusW={focusW}
            byW={byW}
            rInc={rInc}
            idxMap={idxMap}
            meta={meta}
          />
        )}

        <footer className="border-t border-[var(--border-subtle)] pt-3.5 text-[10.5px] text-[var(--ink-faint)] flex flex-wrap items-center justify-between gap-2">
          <span>FinBase 客观量化研究底座 · 确定性指标计算与可视化，不构成投资建议。</span>
          <span className="tabular-nums">{meta.calc_version}/{meta.nav_adj_version}</span>
        </footer>
      </div>
    </div>
  );
}
