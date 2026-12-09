export interface IndexItem {
  ts_code: string;
  name: string;
  market?: string | null;
  publisher?: string | null;
  category?: string | null;
  min_date?: string | null;
  max_date?: string | null;
  row_count?: number | null;
}

export interface QuickLens {
  name: string;
  config: {
    fund_types?: string[];
    markets?: string[];
    min_scale_yi?: number;
    max_fee_pct?: number;
    min_age_years?: number;
  };
}

export interface ComparePreset {
  id: string;
  label: string;
  desc: string;
  codes: string[];
}

export interface GlossaryItem {
  key: string;
  term: string;
  category: string;
  short: string;
  formula: string;
}

export interface MetaResponse {
  snapshot_dates: string[];
  latest_snapshot: string | null;
  fund_types: string[];
  calc_version: string;
  nav_adj_version: string;
  max_compare_funds: number;
  indices: IndexItem[];
  quick_lenses: QuickLens[];
  window_labels: Record<string, string>;
  sort_fields: { key: string; label: string }[];
  market_labels: Record<string, string>;
  status_labels: Record<string, string>;
  compare_presets: ComparePreset[];
  glossary: GlossaryItem[];
}

export interface SearchHit {
  ts_code: string;
  name: string;
  management: string;
  fund_type: string;
  market: string;
  status: string;
}

export interface ScreenerRow {
  ts_code: string;
  name: string;
  management: string | null;
  fund_type: string | null;
  invest_type: string | null;
  market: string | null;
  status: string | null;
  found_date: string | null;
  delist_date: string | null;
  main_code: string | null;
  age_years: number | null;
  is_money_like: boolean;
  is_money_fund?: boolean | null;
  is_complete?: boolean | null;
  is_adj_unreliable?: boolean | null;
  latest_net_asset: number | null;
  latest_scale_date: string | null;
  total_return: number | null;
  ann_return: number | null;
  max_drawdown: number | null;
  volatility: number | null;
  downside_vol: number | null;
  sharpe: number | null;
  sortino: number | null;
  calmar: number | null;
  alpha: number | null;
  beta: number | null;
  tracking_error: number | null;
  info_ratio: number | null;
  monthly_win_rate: number | null;
  peer_rank: number | null;
  peer_count: number | null;
  peer_percentile: number | null;
  total_fee_rate_pct: number | null;
  sales_fee_known: boolean | null;
  top10_holding_ratio: number | null;
  mgr_tenure_years: number | null;
  scale_change_qoq: number | null;
  scale_change_yoy: number | null;
  money_7d_yield_mean: number | null;
  money_7d_yield_latest: number | null;
}

export interface ScreenerResponse {
  total: number;
  page: number;
  max_page: number;
  page_size: number;
  snapshot_date: string | null;
  window: string;
  sort_by: string;
  sort_dir: 'asc' | 'desc';
  is_money_only: boolean;
  items: ScreenerRow[];
}

export interface ScreenerFilters {
  snapshot_date: string;
  window: string;
  search: string;
  codes?: string[];
  fund_types: string[];
  markets: string[];
  include_delisted: boolean;
  include_unknown_status: boolean;
  main_share_only: boolean;
  only_complete: boolean;
  exclude_unreliable: boolean;
  min_scale_yi: string;
  max_scale_yi: string;
  min_age_years: string;
  max_age_years: string;
  min_return_pct: string;
  max_return_pct: string;
  min_ann_return_pct: string;
  max_drawdown_pct: string;
  min_sharpe: string;
  max_fee_pct: string;
  min_mgr_tenure: string;
  max_peer_pct: string;
  sort_by: string;
  sort_dir: 'asc' | 'desc';
  page: number;
  page_size: number;
}

export interface SparklineItem {
  kind: 'nav' | 'money';
  pts: number[];
  chg: number | null;
  latest?: number;
}

export interface SiblingShare {
  ts_code: string;
  name: string | null;
  status: string | null;
  market: string | null;
  found_date: string | null;
}

export interface FundProfile {
  ts_code: string;
  name: string | null;
  management: string | null;
  custodian: string | null;
  fund_type: string | null;
  invest_type: string | null;
  type: string | null;
  market: string | null;
  status: string | null;
  found_date: string | null;
  due_date: string | null;
  list_date: string | null;
  delist_date: string | null;
  m_fee: number | null;
  c_fee: number | null;
  benchmark: string | null;
  main_code: string | null;
  main_code_rule: string | null;
  is_adj_unreliable: boolean;
  is_money: boolean;
  default_benchmark: string | null;
  siblings: SiblingShare[];
}

export interface MetricRow {
  window: string;
  start_date: string | null;
  end_date: string | null;
  as_of_nav_date: string | null;
  obs_days: number | null;
  is_complete: boolean | null;
  is_money_fund: boolean | null;
  total_return: number | null;
  ann_return: number | null;
  volatility: number | null;
  downside_vol: number | null;
  max_drawdown: number | null;
  mdd_peak_date: string | null;
  mdd_trough_date: string | null;
  mdd_recovery_date: string | null;
  current_drawdown: number | null;
  sharpe: number | null;
  sortino: number | null;
  calmar: number | null;
  benchmark_code: string | null;
  beta: number | null;
  alpha: number | null;
  tracking_error: number | null;
  info_ratio: number | null;
  monthly_win_rate: number | null;
  peer_group: string | null;
  peer_rank: number | null;
  peer_count: number | null;
  peer_percentile: number | null;
  money_7d_yield_mean: number | null;
  money_7d_yield_latest: number | null;
  total_fee_rate_pct: number | null;
  sales_fee_known: boolean | null;
  top10_holding_ratio: number | null;
  mgr_tenure_years: number | null;
  latest_net_asset: number | null;
  latest_scale_date: string | null;
  scale_change_qoq: number | null;
  scale_change_yoy: number | null;
}

export interface YearlyReturnRow {
  ts_code?: string;
  year: number;
  is_full_year: boolean;
  is_money_fund?: boolean;
  start_date: string | null;
  end_date: string | null;
  obs_days: number | null;
  total_return: number | null;
  money_7d_yield_mean: number | null;
  volatility: number | null;
  max_drawdown: number | null;
  peer_rank: number | null;
  peer_count: number | null;
  peer_percentile: number | null;
}

export interface DividendRow {
  ex_date: string | null;
  ann_date: string | null;
  record_date: string | null;
  pay_date: string | null;
  div_proc: string | null;
  div_cash: number | null;
  base_date: string | null;
  source: string | null;
}

export interface SplitRow {
  split_date: string | null;
  split_type: string | null;
  split_ratio: number | null;
  raw_ratio: string | null;
  source: string | null;
}

export interface CurrentManager {
  name: string;
  begin_date: string | null;
  tenure_years: number | null;
}

export interface ManagerChangePin {
  date: string;
  names: string[];
}

export interface FundOverviewResponse {
  snapshot_date: string;
  profile: FundProfile;
  current_managers?: CurrentManager[];
  manager_changes?: ManagerChangePin[];
  metrics: MetricRow[];
  metrics_by_window: Record<string, MetricRow>;
  yearly_returns: YearlyReturnRow[];
  dividends: DividendRow[];
  splits: SplitRow[];
}

export interface FundSeriesResponse {
  ts_code: string;
  is_money: boolean;
  is_adj_unreliable: boolean;
  nav_type: 'adj_nav' | 'unit_nav' | 'accum_nav';
  preset: string;
  money_7d?: { d: string[]; y7: number[] };
  nav: { d: string[]; v: number[]; unit: (number | null)[]; accum: (number | null)[] };
  benchmark: { ts_code: string; d: string[]; close: number[]; pct: number[] } | null;
  drawdown: {
    d: string[];
    dd: number[];
    summary: {
      max_drawdown: number;
      peak_date: string;
      trough_date: string;
      recovery_date: string | null;
      current_drawdown?: number;
    } | null;
  };
  rolling_1y: { d: string[]; r: number[]; start: string[]; median?: number | null };
  etf_premium: {
    d: string[];
    prem_pct: number[];
    close: number[];
    unit_nav: number[];
    latest: { date: string; prem_pct: number; close: number; unit_nav: number };
  } | null;
}

export interface StackedData {
  dates: string[];
  series: { name: string; values: number[] }[];
}

export interface HoldingsResponse {
  ts_code: string;
  asset: {
    src_code: string;
    has_leverage_gt_100: boolean;
    stacked: StackedData;
    rows: Record<string, unknown>[];
  };
  industry: {
    src_code: string;
    top_n: number;
    stacked: StackedData;
    rows: Record<string, unknown>[];
  };
  stock_periods: {
    end_date: string;
    source: string;
    ann_date: string | null;
    ann_date_est: string | null;
    row_cnt?: number;
  }[];
  top10: {
    rank: number | null;
    symbol: string | null;
    stock_name: string | null;
    mkv_wan: number | null;
    amount_wan: number | null;
    ratio_pct: number | null;
    ratio_source?: string | null;
  }[];
  top10_meta: {
    query_code: string;
    merged_net_asset: number | null;
    sum_ratio_pct: number | null;
    note?: string | null;
    feeder_suppressed: boolean;
    active_period: {
      end_date: string;
      source: string;
      ann_date: string | null;
      ann_date_est: string | null;
    } | null;
  };
  bonds: {
    src_code: string;
    rows: Record<string, unknown>[];
  };
}

export interface ScaleManagersResponse {
  ts_code: string;
  is_quarterly: boolean;
  scale: {
    end_date: string;
    merged_net_asset_yi: number | null;
    self_share_yi: number | null;
    share_cnt?: number | null;
    is_quarterly?: boolean;
  }[];
  managers: {
    name: string;
    person_key: string | null;
    gender: string | null;
    birth_year: string | number | null;
    edu: string | null;
    begin_date: string | null;
    end_date: string | null;
    ann_date: string | null;
    resume: string | null;
  }[];
  manager_timeline: {
    name: string;
    person_key: string;
    begin_date: string;
    plot_end: string;
    is_current: boolean;
    tenure_years: number;
    edu: string;
    gender: string;
  }[];
  null_begin_count: number;
  as_of_date: string;
  close_date: string | null;
}

export interface FeesDqResponse {
  ts_code: string;
  basic_m_fee: number | null;
  basic_c_fee: number | null;
  fees: {
    fee_type: string;
    cond_raw: string | null;
    cond_min: number | null;
    cond_max: number | null;
    cond_unit: string | null;
    rate: number | null;
    fixed_fee: number | null;
    raw_rate: string | null;
    source: string | null;
    fetched_at: string | null;
  }[];
  dq_total: number;
  dq_shown: number;
  dq_summary: {
    table_name: string;
    rule: string;
    resolved: boolean;
    issue_count: number;
  }[];
  dq_detail: {
    table_name: string;
    date: string | null;
    rule: string;
    resolved: boolean;
    detail: string | null;
    detected_at: string | null;
  }[];
  lineage: {
    old_code: string;
    new_code: string;
    relation_type: string | null;
    effective_date: string | null;
    rule: string | null;
    detail: string | null;
  }[];
  history: {
    name: string | null;
    management: string | null;
    fund_type: string | null;
    status: string | null;
    m_fee: number | null;
    c_fee: number | null;
    valid_from: string | null;
    valid_to: string | null;
    is_current: boolean | null;
    change_fields: string | null;
    source: string | null;
  }[];
}

export interface CompareResponse {
  codes: string[];
  clipped?: boolean;
  snapshot_date: string;
  window: string;
  nav_type?: string;
  benchmark?: string | null;
  preset?: string;
  common_start?: boolean;
  all_money: boolean;
  has_money?: boolean;
  unreliable_codes?: string[];
  empty_nav_codes?: string[];
  date_order_error: boolean;
  eff_start?: string | null;
  eff_end?: string | null;
  profiles?: {
    ts_code: string;
    name: string | null;
    fund_type: string | null;
    market: string | null;
    status: string | null;
    management: string | null;
    found_date: string | null;
    is_adj_unreliable: boolean;
  }[];
  metrics?: (MetricRow & { ts_code: string; name?: string; fund_type?: string; management?: string; found_date?: string; market?: string; status?: string })[];
  normalized?: Record<string, { d: string[]; norm: number[]; pct: number[]; last_pct: number; is_benchmark: boolean }>;
  drawdowns?: Record<string, { d: string[]; dd: number[]; mdd: number | null }>;
  correlation?: {
    codes: string[];
    matrix: (number | null)[][];
    overlap_days: number[][];
    min_overlap: number;
  } | null;
  money_7d?: Record<string, { d: string[]; y7: number[]; mean: number; latest: number }>;
  yearly?: YearlyReturnRow[];
}

export interface StatusResponse {
  snapshot_date: string | null;
  exact_giant: boolean;
  db_size: string;
  refreshed_at: string;
  tables: {
    table_name: string;
    milestone: string;
    description: string;
    row_count: number;
    count_mode: string;
    size_pretty?: string;
    latest_biz_date: string;
    last_updated: string;
  }[];
  coverage: {
    total_funds: number;
    live_funds: number;
    delisted_funds: number;
    null_status_funds: number;
    exchange_funds: number;
    otc_funds: number;
    with_main_code: number;
    main_share_funds: number;
    fee_sales_funds: number;
    bond_hold_funds: number;
    ind_alloc_funds: number;
    asset_alloc_funds: number;
    mgr_funds: number;
    index_cnt: number;
    metrics_funds?: number;
    nav_metrics_funds?: number;
    money_metrics_funds?: number;
    m5_fee_funds?: number;
    m5_sales_known?: number;
    m5_top10_funds?: number;
    m5_mgr_funds?: number;
    m5_scale_funds?: number;
    collect_task: { total_keys: number; ok_keys: number; failed_keys: number; other_keys: number };
    dq: { total_issues: number; unresolved_issues: number; adj_unreliable_funds: number };
    fund_type_df: { fund_type: string; live: number; delisted: number; unknown: number; total: number }[];
  };
  tasks: {
    task: string;
    total: number;
    ok: number;
    failed: number;
    other: number;
    total_rows: number;
    last_finished: string | null;
  }[];
  failed_tasks: Record<string, unknown>[];
  dq_summary: {
    table_name: string;
    rule: string;
    unresolved?: number;
    resolved?: number;
    total?: number;
    issue_count?: number;
    affected_funds?: number;
  }[];
  fetch_logs: Record<string, unknown>[];
}
