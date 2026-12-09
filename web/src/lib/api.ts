import type {
  CompareResponse,
  FeesDqResponse,
  FundOverviewResponse,
  FundSeriesResponse,
  HoldingsResponse,
  MetaResponse,
  ScaleManagersResponse,
  ScreenerFilters,
  ScreenerResponse,
  SearchHit,
  SparklineItem,
  StatusResponse,
} from '../types';

const MEM_CACHE = new Map<string, { exp: number; data: unknown }>();
const MAX_ENTRIES = 160;

async function getJson<T>(url: string, opts?: { ttlMs?: number; signal?: AbortSignal; bypass?: boolean }): Promise<T> {
  const ttl = opts?.ttlMs ?? 120_000;
  const now = Date.now();
  if (!opts?.bypass && ttl > 0) {
    const hit = MEM_CACHE.get(url);
    if (hit && hit.exp > now) {
      return hit.data as T;
    }
  }
  const resp = await fetch(url, { method: 'GET', signal: opts?.signal, headers: { Accept: 'application/json' } });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (err?.error) msg = String(err.error);
    } catch {
      // ignore non-json errors
    }
    throw new Error(msg);
  }
  const data = (await resp.json()) as T;
  if (ttl > 0) {
    MEM_CACHE.set(url, { exp: now + ttl, data });
    if (MEM_CACHE.size > MAX_ENTRIES) {
      const firstKey = MEM_CACHE.keys().next().value;
      if (firstKey !== undefined) MEM_CACHE.delete(firstKey);
    }
  }
  return data;
}

export function clearClientCache(): void {
  MEM_CACHE.clear();
}

export function buildScreenerQuery(f: ScreenerFilters): string {
  const p = new URLSearchParams();
  if (f.snapshot_date) p.set('snapshot_date', f.snapshot_date);
  p.set('window', f.window);
  if (f.search.trim()) p.set('search', f.search.trim());
  const hasCodes = Boolean(f.codes && f.codes.length > 0);
  if (hasCodes) p.set('codes', f.codes!.join(','));
  if (f.fund_types.length) p.set('fund_types', f.fund_types.join(','));
  if (f.markets.length) p.set('markets', f.markets.join(','));
  if (!hasCodes || f.include_delisted) p.set('include_delisted', f.include_delisted ? '1' : '0');
  if (!hasCodes || f.include_unknown_status) p.set('include_unknown_status', f.include_unknown_status ? '1' : '0');
  p.set('main_share_only', f.main_share_only ? '1' : '0');
  p.set('only_complete', f.only_complete ? '1' : '0');
  if (!hasCodes) p.set('exclude_unreliable', f.exclude_unreliable ? '1' : '0');
  const numKeys = [
    'min_scale_yi', 'max_scale_yi', 'min_age_years', 'max_age_years',
    'min_return_pct', 'max_return_pct', 'min_ann_return_pct', 'max_drawdown_pct',
    'min_sharpe', 'max_fee_pct', 'min_mgr_tenure', 'max_peer_pct',
  ] as const;
  for (const k of numKeys) {
    const v = f[k].trim();
    if (v) p.set(k, v);
  }
  p.set('sort_by', f.sort_by);
  p.set('sort_dir', f.sort_dir);
  p.set('page', String(f.page));
  p.set('page_size', String(f.page_size));
  return p.toString();
}

export const api = {
  meta: () => getJson<MetaResponse>('/api/meta', { ttlMs: 300_000 }),

  search: (q: string, opts?: { limit?: number; includeDelisted?: boolean; signal?: AbortSignal }) => {
    const p = new URLSearchParams({
      q,
      limit: String(opts?.limit ?? 18),
      include_delisted: (opts?.includeDelisted ?? true) ? '1' : '0',
    });
    return getJson<{ query: string; items: SearchHit[] }>(`/api/search?${p}`, { ttlMs: 60_000, signal: opts?.signal });
  },

  screener: (f: ScreenerFilters, signal?: AbortSignal) =>
    getJson<ScreenerResponse>(`/api/screener?${buildScreenerQuery(f)}`, { ttlMs: 120_000, signal }),

  sparklines: (codes: string[], signal?: AbortSignal) => {
    if (!codes.length) return Promise.resolve({ series: {} as Record<string, SparklineItem> });
    const p = new URLSearchParams({ codes: codes.join(','), days: '365', points: '30' });
    return getJson<{ series: Record<string, SparklineItem> }>(`/api/sparklines?${p}`, { ttlMs: 300_000, signal });
  },

  fundOverview: (code: string, snapshotDate?: string, signal?: AbortSignal) => {
    const p = new URLSearchParams();
    if (snapshotDate) p.set('snapshot_date', snapshotDate);
    const qs = p.toString();
    return getJson<FundOverviewResponse>(`/api/fund/${encodeURIComponent(code)}/overview${qs ? `?${qs}` : ''}`, { ttlMs: 300_000, signal });
  },

  fundSeries: (
    code: string,
    opts: { navType: string; benchmark: string; preset: string },
    signal?: AbortSignal,
  ) => {
    const p = new URLSearchParams({
      nav_type: opts.navType,
      preset: opts.preset,
    });
    if (opts.benchmark && opts.benchmark !== 'none') p.set('benchmark', opts.benchmark);
    return getJson<FundSeriesResponse>(`/api/fund/${encodeURIComponent(code)}/series?${p}`, { ttlMs: 300_000, signal });
  },

  fundHoldings: (
    code: string,
    opts?: { topN?: number; reportDate?: string; source?: string; annDate?: string | null },
    signal?: AbortSignal,
  ) => {
    const p = new URLSearchParams({ top_n: String(opts?.topN ?? 8) });
    if (opts?.reportDate) p.set('report_date', opts.reportDate);
    if (opts?.source) p.set('source', opts.source);
    if (opts?.annDate) p.set('ann_date', opts.annDate);
    return getJson<HoldingsResponse>(`/api/fund/${encodeURIComponent(code)}/holdings?${p}`, { ttlMs: 300_000, signal });
  },

  fundScaleManagers: (code: string, signal?: AbortSignal) =>
    getJson<ScaleManagersResponse>(`/api/fund/${encodeURIComponent(code)}/scale_managers`, { ttlMs: 300_000, signal }),

  fundFeesDq: (code: string, signal?: AbortSignal) =>
    getJson<FeesDqResponse>(`/api/fund/${encodeURIComponent(code)}/fees_dq`, { ttlMs: 180_000, signal }),

  compare: (
    opts: {
      codes: string[];
      snapshotDate?: string;
      window: string;
      navType: string;
      benchmark: string;
      preset: string;
      commonStart: boolean;
      startDate?: string;
      endDate?: string;
    },
    signal?: AbortSignal,
  ) => {
    const p = new URLSearchParams({
      codes: opts.codes.join(','),
      window: opts.window,
      nav_type: opts.navType,
      preset: opts.preset,
      common_start: opts.commonStart ? '1' : '0',
    });
    if (opts.snapshotDate) p.set('snapshot_date', opts.snapshotDate);
    if (opts.benchmark && opts.benchmark !== 'none') p.set('benchmark', opts.benchmark);
    if (opts.preset === '自定义') {
      if (opts.startDate) p.set('start_date', opts.startDate);
      if (opts.endDate) p.set('end_date', opts.endDate);
    }
    return getJson<CompareResponse>(`/api/compare?${p}`, { ttlMs: 180_000, signal });
  },

  status: (opts?: { exactGiant?: boolean; refresh?: boolean; snapshotDate?: string }, signal?: AbortSignal) => {
    const p = new URLSearchParams({
      exact_giant: opts?.exactGiant ? '1' : '0',
      refresh: opts?.refresh ? '1' : '0',
    });
    if (opts?.snapshotDate) p.set('snapshot_date', opts.snapshotDate);
    return getJson<StatusResponse>(`/api/status?${p}`, { ttlMs: opts?.refresh ? 0 : 90_000, bypass: opts?.refresh, signal });
  },

  dqSamples: (
    opts: { tableName?: string; rule?: string; onlyUnresolved?: boolean; limit?: number },
    signal?: AbortSignal,
  ) => {
    const p = new URLSearchParams({
      only_unresolved: (opts.onlyUnresolved ?? true) ? '1' : '0',
      limit: String(opts.limit ?? 200),
    });
    if (opts.tableName) p.set('table_name', opts.tableName);
    if (opts.rule) p.set('rule', opts.rule);
    return getJson<{ items: Record<string, unknown>[]; count: number }>(`/api/status/dq_samples?${p}`, { ttlMs: 60_000, signal });
  },
};
