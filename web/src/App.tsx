import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api } from './lib/api';
import type { MetaResponse, ScreenerFilters, ScreenerRow, SparklineItem } from './types';
import { CommandPalette } from './components/CommandPalette';
import { CompareDock } from './components/CompareDock';
import { CompareStage } from './components/CompareStage';
import { DataStatusView } from './components/DataStatusView';
import { DetailStage } from './components/DetailStage';
import { FilterDrawer } from './components/FilterDrawer';
import { FullTableView } from './components/FullTableView';
import { FundStream } from './components/FundStream';
import { GlossaryDrawer } from './components/GlossaryDrawer';
import { ManagerDrawer } from './components/ManagerDrawer';
import { StockHoldersDrawer } from './components/StockHoldersDrawer';
import { TopBar } from './components/TopBar';

const DEFAULT_NON_MONEY_TYPES = ['股票型', '混合型', '债券型', 'REITs', '其他'];

const DEFAULT_COMPARE = ['000001.OF', '110011.OF', '510300.SH'];
const WATCHLIST_STORAGE_KEY = 'finbase_watchlist_v1';

function loadWatchlist(): string[] {
  try {
    const raw = localStorage.getItem(WATCHLIST_STORAGE_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr.filter((x): x is string => typeof x === 'string' && x.length > 0).slice(0, 200) : [];
  } catch {
    return [];
  }
}

function makeDefaultFilters(snapDate = ''): ScreenerFilters {
  return {
    snapshot_date: snapDate,
    window: '1y',
    search: '',
    fund_types: [...DEFAULT_NON_MONEY_TYPES],
    markets: [],
    include_delisted: false,
    include_unknown_status: false,
    main_share_only: false,
    only_complete: false,
    exclude_unreliable: true,
    min_scale_yi: '',
    max_scale_yi: '',
    min_age_years: '',
    max_age_years: '',
    min_return_pct: '',
    max_return_pct: '',
    min_ann_return_pct: '',
    max_drawdown_pct: '',
    min_sharpe: '',
    max_fee_pct: '',
    min_mgr_tenure: '',
    max_peer_pct: '',
    sort_by: 'latest_net_asset',
    sort_dir: 'desc',
    page: 1,
    page_size: 50,
  };
}

function readInitialUrl() {
  const sp = new URLSearchParams(window.location.search);
  const viewParam = sp.get('view');
  const codeParam = sp.get('code')?.trim().toUpperCase() || '';
  return {
    activeView: (viewParam === 'status' ? 'status' : 'workbench') as 'workbench' | 'status',
    rightMode: (viewParam === 'compare' ? 'compare' : 'detail') as 'detail' | 'compare',
    code: codeParam || '000001.OF',
  };
}

export default function App() {
  const initUrl = useMemo(readInitialUrl, []);
  const [dark, setDark] = useState<boolean>(() => {
    try {
      return localStorage.getItem('finbase_theme') === 'dark';
    } catch {
      return false;
    }
  });

  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [metaErr, setMetaErr] = useState<string | null>(null);

  const [activeView, setActiveView] = useState<'workbench' | 'status'>(initUrl.activeView);
  const [rightMode, setRightMode] = useState<'detail' | 'compare'>(initUrl.rightMode);
  const [layout, setLayout] = useState<'split' | 'wide_table' | 'wide_stage'>('split');

  const [selectedCode, setSelectedCode] = useState<string>(initUrl.code);
  const [compareCodes, setCompareCodes] = useState<string[]>(DEFAULT_COMPARE);
  const [watchlistCodes, setWatchlistCodes] = useState<string[]>(loadWatchlist);
  const [watchlistActive, setWatchlistActive] = useState(false);
  const [nameMap, setNameMap] = useState<Record<string, string>>({
    '000001.OF': '华夏成长混合',
    '110011.OF': '易方达优质精选混合(QDII)',
    '510300.SH': '华泰柏瑞沪深300ETF',
    '000198.OF': '天弘余额宝货币',
  });

  const [filters, setFilters] = useState<ScreenerFilters>(() => makeDefaultFilters(''));
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [activeLens, setActiveLens] = useState('非货主力');

  const [rows, setRows] = useState<ScreenerRow[]>([]);
  const [total, setTotal] = useState(0);
  const [maxPage, setMaxPage] = useState(1);
  const [isMoneyOnly, setIsMoneyOnly] = useState(false);
  const [scrLoading, setScrLoading] = useState(true);

  const [sparklines, setSparklines] = useState<Record<string, SparklineItem>>({});
  const [sparkLoading, setSparkLoading] = useState(false);

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [filterOpen, setFilterOpen] = useState(false);
  const [managerTarget, setManagerTarget] = useState<{ personKey: string | null; name: string } | null>(null);
  const [stockTarget, setStockTarget] = useState<{ symbol: string; stockName: string | null } | null>(null);

  // Resizable split pane width (px)
  const [leftWidth, setLeftWidth] = useState<number>(() =>
    typeof window !== 'undefined' && window.innerWidth >= 1440 ? 440 : 395,
  );
  const draggingRef = useRef(false);

  // Apply light/dark theme synchronously before paint so zero elements stay on stale tokens
  useLayoutEffect(() => {
    const root = document.documentElement;
    root.setAttribute('data-theme', dark ? 'dark' : 'light');
    root.classList.toggle('theme-dark', dark);
    root.style.colorScheme = dark ? 'dark' : 'light';
    try {
      localStorage.setItem('finbase_theme', dark ? 'dark' : 'light');
    } catch {
      // ignore storage errors
    }
  }, [dark]);

  // Load metadata once on mount
  useEffect(() => {
    api
      .meta()
      .then((m) => {
        setMeta(m);
        if (m.latest_snapshot) {
          setFilters((prev) => (prev.snapshot_date ? prev : { ...prev, snapshot_date: m.latest_snapshot! }));
        }
      })
      .catch((e) => setMetaErr((e as Error).message));
  }, []);

  // Debounce list search
  useEffect(() => {
    const id = setTimeout(() => setDebouncedSearch(filters.search), 150);
    return () => clearTimeout(id);
  }, [filters.search]);

  // Persist local watchlist cleanly in localStorage (zero DB writes)
  useEffect(() => {
    try {
      localStorage.setItem(WATCHLIST_STORAGE_KEY, JSON.stringify(watchlistCodes));
    } catch {
      // ignore storage errors
    }
  }, [watchlistCodes]);

  // Fetch screener page
  const effectiveFilters = useMemo(
    () => ({
      ...filters,
      search: debouncedSearch,
      codes: watchlistActive ? watchlistCodes : undefined,
    }),
    [filters, debouncedSearch, watchlistActive, watchlistCodes],
  );

  useEffect(() => {
    if (!meta || !effectiveFilters.snapshot_date) return;
    if (watchlistActive && watchlistCodes.length === 0) {
      setRows([]);
      setTotal(0);
      setMaxPage(1);
      setIsMoneyOnly(false);
      setScrLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setScrLoading(true);
    api
      .screener(effectiveFilters, ctrl.signal)
      .then((res) => {
        setRows(res.items);
        setTotal(res.total);
        setMaxPage(res.max_page);
        setIsMoneyOnly(res.is_money_only);
        if (res.items.length) {
          setNameMap((prev) => {
            const next = { ...prev };
            for (const it of res.items) {
              if (it.name) next[it.ts_code] = it.name;
            }
            return next;
          });
        }
      })
      .catch(() => {
        // ignore abort
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setScrLoading(false);
      });
    return () => ctrl.abort();
  }, [meta, effectiveFilters]);

  // Async batch sparklines for visible page (single PK-indexed SQL query!)
  const pageCodesKey = useMemo(() => rows.map((r) => r.ts_code).join(','), [rows]);
  useEffect(() => {
    if (!pageCodesKey) return;
    const codes = pageCodesKey.split(',');
    const missing = codes.filter((c) => !sparklines[c]);
    if (!missing.length) return;
    const ctrl = new AbortController();
    setSparkLoading(true);
    api
      .sparklines(missing, ctrl.signal)
      .then((res) => {
        setSparklines((prev) => ({ ...prev, ...res.series }));
      })
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setSparkLoading(false);
      });
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageCodesKey]);

  // Keep clean deep-link URL synced without page reloads
  useEffect(() => {
    const sp = new URLSearchParams();
    if (activeView === 'status') {
      sp.set('view', 'status');
    } else if (rightMode === 'compare') {
      sp.set('view', 'compare');
    } else if (selectedCode) {
      sp.set('code', selectedCode);
    }
    const qs = sp.toString();
    const target = qs ? `?${qs}` : window.location.pathname;
    window.history.replaceState(null, '', target);
  }, [activeView, rightMode, selectedCode]);

  const maxCompare = meta?.max_compare_funds ?? 5;

  const handleToggleCompare = useCallback(
    (code: string, name?: string) => {
      if (name) setNameMap((prev) => (prev[code] ? prev : { ...prev, [code]: name }));
      setCompareCodes((cur) => {
        if (cur.includes(code)) return cur.filter((x) => x !== code);
        if (cur.length >= maxCompare) return cur;
        return [...cur, code];
      });
    },
    [maxCompare],
  );

  const handleToggleWatchlist = useCallback((code: string, name?: string) => {
    if (name) setNameMap((prev) => (prev[code] ? prev : { ...prev, [code]: name }));
    setWatchlistCodes((cur) => {
      if (cur.includes(code)) return cur.filter((x) => x !== code);
      return [code, ...cur].slice(0, 200);
    });
  }, []);

  const handleToggleWatchlistMode = useCallback(() => {
    setWatchlistActive((prev) => {
      const next = !prev;
      if (next) {
        setActiveLens('');
        setFilters((f) => ({ ...f, page: 1 }));
      } else {
        setActiveLens('非货主力');
      }
      return next;
    });
  }, []);

  const handleSelectFund = useCallback((code: string) => {
    setSelectedCode(code);
    setActiveView('workbench');
    setRightMode('detail');
    setLayout((prev) => (prev === 'wide_table' ? 'split' : prev));
  }, []);

  const handlePatchFilters = useCallback((patch: Partial<ScreenerFilters>, resetLens = false) => {
    setFilters((prev) => ({ ...prev, ...patch }));
    if (resetLens) setActiveLens('');
  }, []);

  const handleFilterByType = useCallback((fundType: string) => {
    setWatchlistActive(false);
    setActiveLens('');
    setLayout('split');
    setActiveView('workbench');
    setFilters((prev) => ({
      ...prev,
      fund_types: [fundType],
      markets: [],
      page: 1,
    }));
  }, []);

  const handleCompareWatchlist = useCallback(() => {
    if (watchlistCodes.length < 2) return;
    setCompareCodes(watchlistCodes.slice(0, maxCompare));
    setActiveView('workbench');
    setRightMode('compare');
    if (layout === 'wide_table') setLayout('split');
  }, [watchlistCodes, maxCompare, layout]);

  const handleSelectLens = useCallback(
    (lensName: string) => {
      if (!meta) return;
      const found = meta.quick_lenses.find((l) => l.name === lensName);
      if (!found) return;
      const cfg = found.config;
      setWatchlistActive(false);
      setActiveLens(lensName);
      setFilters((prev) => {
        let nextSort = prev.sort_by;
        let nextDir = prev.sort_dir;
        if (lensName === '货币现金') {
          nextSort = 'money_7d_yield_mean';
          nextDir = 'desc';
        } else if (
          lensName === '低费率 ≤0.5%' ||
          prev.sort_by === 'money_7d_yield_mean' ||
          prev.sort_by === 'money_7d_yield_latest'
        ) {
          nextSort = 'latest_net_asset';
          nextDir = 'desc';
        }
        return {
          ...prev,
          fund_types: cfg.fund_types ? [...cfg.fund_types] : [],
          markets: cfg.markets ? [...cfg.markets] : [],
          min_scale_yi: cfg.min_scale_yi !== undefined ? String(cfg.min_scale_yi) : '',
          max_fee_pct: cfg.max_fee_pct !== undefined ? String(cfg.max_fee_pct) : '',
          min_age_years: cfg.min_age_years !== undefined ? String(cfg.min_age_years) : '',
          sort_by: nextSort,
          sort_dir: nextDir,
          page: 1,
        };
      });
    },
    [meta],
  );

  const handleReset = useCallback(() => {
    setWatchlistActive(false);
    setActiveLens('非货主力');
    setFilters(makeDefaultFilters(meta?.latest_snapshot || ''));
    setDebouncedSearch('');
  }, [meta?.latest_snapshot]);

  const activeFilterCount = useMemo(() => {
    const numKeys = [
      'min_scale_yi', 'max_scale_yi', 'min_age_years', 'max_age_years',
      'min_return_pct', 'max_return_pct', 'min_ann_return_pct', 'max_drawdown_pct',
      'min_sharpe', 'max_fee_pct', 'min_mgr_tenure', 'max_peer_pct',
    ] as const;
    let cnt = numKeys.reduce((acc, k) => acc + (filters[k].trim() ? 1 : 0), 0);
    const isDefaultNonMoney =
      activeLens === '非货主力' &&
      filters.fund_types.length === DEFAULT_NON_MONEY_TYPES.length &&
      DEFAULT_NON_MONEY_TYPES.every((t) => filters.fund_types.includes(t));
    if (filters.fund_types.length && !isDefaultNonMoney) cnt += 1;
    if (filters.markets.length) cnt += 1;
    if (filters.only_complete) cnt += 1;
    if (filters.include_delisted) cnt += 1;
    if (filters.include_unknown_status) cnt += 1;
    if (!filters.exclude_unreliable) cnt += 1;
    return cnt;
  }, [filters]);

  // Global keyboard shortcuts: Ctrl+K / / -> palette; ↑↓/jk -> flip funds; c -> toggle compare; Esc -> close overlays
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      const inInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target as HTMLElement | null)?.isContentEditable;
      if (e.key === 'Escape') {
        setPaletteOpen(false);
        setGlossaryOpen(false);
        setFilterOpen(false);
        return;
      }
      if (inInput || paletteOpen || glossaryOpen || filterOpen) return;
      if (e.key === '/') {
        e.preventDefault();
        setPaletteOpen(true);
        return;
      }
      if (activeView === 'workbench' && layout === 'split' && rows.length > 0) {
        if (e.key === 'ArrowDown' || e.key === 'j') {
          e.preventDefault();
          const curIdx = rows.findIndex((r) => r.ts_code === selectedCode);
          const next = rows[Math.min(rows.length - 1, curIdx < 0 ? 0 : curIdx + 1)];
          if (next) {
            setSelectedCode(next.ts_code);
            setRightMode('detail');
          }
        } else if (e.key === 'ArrowUp' || e.key === 'k') {
          e.preventDefault();
          const curIdx = rows.findIndex((r) => r.ts_code === selectedCode);
          const prev = rows[Math.max(0, curIdx <= 0 ? 0 : curIdx - 1)];
          if (prev) {
            setSelectedCode(prev.ts_code);
            setRightMode('detail');
          }
        } else if (e.key.toLowerCase() === 'c' && !e.ctrlKey && !e.metaKey && !e.altKey) {
          e.preventDefault();
          handleToggleCompare(selectedCode, nameMap[selectedCode]);
        } else if (e.key.toLowerCase() === 's' && !e.ctrlKey && !e.metaKey && !e.altKey) {
          e.preventDefault();
          handleToggleWatchlist(selectedCode, nameMap[selectedCode]);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [activeView, layout, rows, selectedCode, paletteOpen, glossaryOpen, filterOpen, handleToggleCompare, handleToggleWatchlist, nameMap]);

  // Smooth draggable split pane resize
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      if (!draggingRef.current) return;
      const clamped = Math.max(340, Math.min(580, e.clientX));
      setLeftWidth(clamped);
    };
    const onUp = () => {
      draggingRef.current = false;
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
  }, []);

  if (metaErr) {
    return (
      <div className="flex h-screen items-center justify-center p-6">
        <div className="surface-card max-w-md rounded-2xl p-6 text-center space-y-2">
          <h1 className="text-[16px] font-bold text-[var(--pos)]">无法连接 FinBase 只读 API</h1>
          <p className="text-[12.5px] text-[var(--ink-muted)]">{metaErr}</p>
        </div>
      </div>
    );
  }

  if (!meta) {
    return (
      <div className="flex h-screen flex-col">
        <div className="h-14 border-b border-[var(--border)] bg-[var(--bg-surface)] px-5 flex items-center justify-between">
          <div className="skeleton h-7 w-40" />
          <div className="skeleton h-8 w-80" />
          <div className="skeleton h-7 w-32" />
        </div>
        <div className="flex flex-1 min-h-0">
          <div className="w-[420px] border-r border-[var(--border)] bg-[var(--bg-surface)] p-4 space-y-3">
            <div className="skeleton h-9 w-full" />
            <div className="skeleton h-7 w-full" />
            {Array.from({ length: 10 }).map((_, i) => <div key={i} className="skeleton h-12 w-full" />)}
          </div>
          <div className="flex-1 p-7 space-y-5">
            <div className="skeleton h-8 w-64" />
            <div className="skeleton h-11 w-44" />
            <div className="skeleton h-[340px] w-full rounded-2xl" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      data-theme={dark ? 'dark' : 'light'}
      className={`flex h-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--ink-primary)] ${dark ? 'theme-dark' : ''}`}
    >
      <TopBar
        activeView={activeView}
        onChangeView={setActiveView}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenGlossary={() => setGlossaryOpen(true)}
        dark={dark}
        onToggleTheme={() => setDark((v) => !v)}
        snapshotDate={filters.snapshot_date || meta.latest_snapshot}
        calcVersion={meta.calc_version}
        navAdjVersion={meta.nav_adj_version}
      />

      {/* MAIN BODY */}
      <main className="relative flex-1 min-h-0 overflow-hidden">
        {activeView === 'status' ? (
          <div className="h-full overflow-y-auto">
            <DataStatusView snapshotDate={filters.snapshot_date || meta.latest_snapshot || ''} dark={dark} />
          </div>
        ) : layout === 'wide_table' ? (
          <FullTableView
            meta={meta}
            filters={filters}
            activeLens={activeLens}
            rows={rows}
            total={total}
            page={filters.page}
            maxPage={maxPage}
            isMoneyOnly={isMoneyOnly}
            loading={scrLoading}
            compareCodes={compareCodes}
            maxCompare={maxCompare}
            activeFilterCount={activeFilterCount}
            onPatchFilters={handlePatchFilters}
            onSelectLens={handleSelectLens}
            onOpenFilterDrawer={() => setFilterOpen(true)}
            onCollapse={() => setLayout('split')}
            onInspectFund={handleSelectFund}
            onBatchAddCompare={(picked) => {
              setCompareCodes((cur) => Array.from(new Set([...cur, ...picked])).slice(0, maxCompare));
              setRightMode('compare');
              setLayout('split');
            }}
            onReset={handleReset}
          />
        ) : (
          <div className="mx-auto flex h-full max-w-[1920px] min-h-0">
            {/* Left Fund Stream (hidden in wide_stage) */}
            {layout === 'split' && (
              <>
                <div
                  className="hidden lg:flex h-full min-h-0 shrink-0 flex-col border-r border-[var(--border)]"
                  style={{ width: leftWidth }}
                >
                  <FundStream
                    meta={meta}
                    filters={filters}
                    activeLens={activeLens}
                    rows={rows}
                    total={total}
                    page={filters.page}
                    maxPage={maxPage}
                    isMoneyOnly={isMoneyOnly}
                    loading={scrLoading}
                    sparklines={sparklines}
                    sparkLoading={sparkLoading}
                    selectedCode={selectedCode}
                    compareCodes={compareCodes}
                    watchlistCodes={watchlistCodes}
                    watchlistActive={watchlistActive}
                    maxCompare={maxCompare}
                    activeFilterCount={activeFilterCount}
                    isCompareMode={rightMode === 'compare'}
                    onSelectFund={handleSelectFund}
                    onToggleCompare={handleToggleCompare}
                    onToggleWatchlistMode={handleToggleWatchlistMode}
                    onCompareWatchlist={handleCompareWatchlist}
                    onPatchFilters={handlePatchFilters}
                    onSelectLens={handleSelectLens}
                    onOpenFilterDrawer={() => setFilterOpen(true)}
                    onExpandTable={() => setLayout('wide_table')}
                    onReset={handleReset}
                  />
                </div>

                {/* Hairline Draggable Resize Handle */}
                <div
                  role="separator"
                  aria-orientation="vertical"
                  aria-label="拖动调整左右分栏宽度"
                  title="拖动调整列表宽度"
                  onPointerDown={() => {
                    draggingRef.current = true;
                    document.body.style.cursor = 'col-resize';
                    document.body.style.userSelect = 'none';
                  }}
                  className="hidden lg:block w-1 -ml-0.5 cursor-col-resize bg-transparent transition-colors hover:bg-[var(--accent)]/40 active:bg-[var(--accent)] shrink-0 z-10"
                />
              </>
            )}

            {/* Right Immersive Stage (Single-Fund Detail ↔ Live Multi-Fund Compare) */}
            <div className="flex-1 min-w-0 h-full bg-[var(--bg-canvas)]">
              {rightMode === 'compare' ? (
                <CompareStage
                  codes={compareCodes}
                  nameMap={nameMap}
                  snapshotDate={filters.snapshot_date || meta.latest_snapshot || ''}
                  defaultWindow={filters.window}
                  meta={meta}
                  wide={layout === 'wide_stage'}
                  dark={dark}
                  onRemoveCode={(c) => setCompareCodes((cur) => cur.filter((x) => x !== c))}
                  onInspectFund={handleSelectFund}
                  onOpenStock={(symbol, stockName) => setStockTarget({ symbol, stockName: stockName ?? null })}
                  onApplyPreset={(pc) => setCompareCodes(pc.slice(0, maxCompare))}
                  onBackDetail={() => setRightMode('detail')}
                  onToggleWide={() => setLayout((l) => (l === 'wide_stage' ? 'split' : 'wide_stage'))}
                />
              ) : (
                <DetailStage
                  tsCode={selectedCode}
                  snapshotDate={filters.snapshot_date || meta.latest_snapshot || ''}
                  activeWindow={filters.window}
                  meta={meta}
                  wide={layout === 'wide_stage'}
                  dark={dark}
                  inCompare={compareCodes.includes(selectedCode)}
                  inWatchlist={watchlistCodes.includes(selectedCode)}
                  compareFull={compareCodes.length >= maxCompare}
                  onToggleCompare={handleToggleCompare}
                  onToggleWatchlist={handleToggleWatchlist}
                  onSwitchFund={handleSelectFund}
                  onOpenManager={(personKey, name) => setManagerTarget({ personKey, name })}
                  onOpenStock={(symbol, stockName) => setStockTarget({ symbol, stockName: stockName ?? null })}
                  onFilterByType={handleFilterByType}
                  onToggleWide={() => setLayout((l) => (l === 'wide_stage' ? 'split' : 'wide_stage'))}
                  onFundLoaded={(c, nm) =>
                    setNameMap((prev) => (prev[c] === nm ? prev : { ...prev, [c]: nm }))
                  }
                />
              )}
            </div>
          </div>
        )}
      </main>

      {/* Signature Floating Glassmorphic Comparison Dock (Workbench only) */}
      {activeView === 'workbench' && (
        <CompareDock
          codes={compareCodes}
          nameMap={nameMap}
          watchlistCodes={watchlistCodes}
          maxCompare={maxCompare}
          presets={meta.compare_presets}
          isCompareMode={rightMode === 'compare' && layout !== 'wide_table'}
          dark={dark}
          onInspectFund={handleSelectFund}
          onRemoveCode={(c) => setCompareCodes((cur) => cur.filter((x) => x !== c))}
          onAddCode={(c, nm) => handleToggleCompare(c, nm)}
          onApplyPreset={(pc) => {
            setCompareCodes(pc.slice(0, maxCompare));
            setRightMode('compare');
            if (layout === 'wide_table') setLayout('split');
          }}
          onCompareWatchlist={handleCompareWatchlist}
          onClear={() => setCompareCodes([])}
          onToggleMode={() => {
            if (layout === 'wide_table') {
              setLayout('split');
              setRightMode('compare');
            } else {
              setRightMode((m) => (m === 'compare' ? 'detail' : 'compare'));
            }
          }}
        />
      )}

      {/* Global Overlays */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        compareCodes={compareCodes}
        watchlistCodes={watchlistCodes}
        maxCompare={maxCompare}
        onSelectFund={handleSelectFund}
        onOpenManager={(personKey, name) => setManagerTarget({ personKey, name })}
        onOpenStock={(symbol, stockName) => setStockTarget({ symbol, stockName: stockName ?? null })}
        onToggleCompare={handleToggleCompare}
        onToggleWatchlist={handleToggleWatchlist}
      />

      <GlossaryDrawer
        open={glossaryOpen}
        onClose={() => setGlossaryOpen(false)}
        items={meta.glossary}
      />

      <ManagerDrawer
        open={Boolean(managerTarget)}
        personKey={managerTarget?.personKey ?? null}
        name={managerTarget?.name ?? null}
        snapshotDate={filters.snapshot_date || meta.latest_snapshot || ''}
        currentFundCode={selectedCode}
        onClose={() => setManagerTarget(null)}
        onSelectFund={(code, nm) => {
          if (nm) setNameMap((prev) => ({ ...prev, [code]: nm }));
          handleSelectFund(code);
        }}
      />

      <StockHoldersDrawer
        open={Boolean(stockTarget)}
        symbol={stockTarget?.symbol ?? null}
        stockName={stockTarget?.stockName ?? null}
        snapshotDate={filters.snapshot_date || meta.latest_snapshot || ''}
        currentFundCode={selectedCode}
        compareCodes={compareCodes}
        maxCompare={maxCompare}
        onClose={() => setStockTarget(null)}
        onSelectFund={handleSelectFund}
        onToggleCompare={handleToggleCompare}
      />

      <FilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        meta={meta}
        filters={filters}
        total={total}
        activeCount={activeFilterCount}
        onPatch={handlePatchFilters}
        onReset={handleReset}
      />
    </div>
  );
}
