import { useEffect, useState } from 'react';
import {
  ArrowUpRight,
  Briefcase,
  Building2,
  Calendar,
  GraduationCap,
  Info,
  UserCheck,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { fmtPct, fmtRank, fmtYi, isValidNum, shortFundType, toneColorVar, valueTone } from '../lib/format';
import type { ManagerFundItem, ManagerProfileResponse } from '../types';

interface ManagerDrawerProps {
  open: boolean;
  personKey: string | null;
  name: string | null;
  snapshotDate: string;
  currentFundCode: string;
  onClose: () => void;
  onSelectFund: (code: string, name?: string) => void;
}

export function ManagerDrawer({
  open,
  personKey,
  name,
  snapshotDate,
  currentFundCode,
  onClose,
  onSelectFund,
}: ManagerDrawerProps) {
  const [data, setData] = useState<ManagerProfileResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<'active' | 'past'>('active');
  const [mainOnly, setMainOnly] = useState(true);
  const [bioOpen, setBioOpen] = useState(false);

  useEffect(() => {
    if (!open || (!personKey && !name)) return;
    const ctrl = new AbortController();
    setLoading(true);
    setErr(null);
    setTab('active');
    setBioOpen(false);
    api
      .managerProfile({ personKey, name, snapshotDate: snapshotDate || undefined }, ctrl.signal)
      .then((res) => setData(res))
      .catch((e) => {
        if (!ctrl.signal.aborted) setErr((e as Error).message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [open, personKey, name, snapshotDate]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const listAll: ManagerFundItem[] = data ? (tab === 'active' ? data.active_funds : data.past_funds) : [];
  const filteredList = mainOnly ? listAll.filter((f) => f.is_main_share) : listAll;
  const shownList = filteredList.length > 0 ? filteredList : listAll;

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="基金经理档案穿透">
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-slate-950/45 backdrop-blur-[3px] anim-fade"
        onClick={onClose}
      />

      {/* Drawer Panel */}
      <aside className="anim-drawer relative z-10 flex h-full w-full max-w-[640px] flex-col border-l border-[var(--border)] bg-[var(--bg-surface)] shadow-[var(--shadow-modal)]">
        {/* Header */}
        <div className="shrink-0 border-b border-[var(--border)] px-6 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
                  <UserCheck className="h-4.5 w-4.5" />
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-[19px] font-extrabold tracking-[-0.025em] text-[var(--ink-primary)]">
                      {data?.name || name || '基金经理'}
                    </h2>
                    {data?.edu && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-subtle)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--ink-secondary)]">
                        <GraduationCap className="h-3 w-3 text-[var(--ink-muted)]" />
                        {data.edu}
                      </span>
                    )}
                    {data?.gender && (
                      <span className="rounded-full bg-[var(--bg-subtle)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--ink-muted)]">
                        {data.gender === 'M' ? '男' : data.gender === 'F' ? '女' : data.gender}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11.5px] text-[var(--ink-muted)]">
                    {data?.companies?.length ? (
                      <span className="inline-flex items-center gap-1">
                        <Building2 className="h-3 w-3" />
                        {data.companies.slice(0, 3).join(' · ')}
                      </span>
                    ) : null}
                    {data?.first_begin_date && (
                      <span className="inline-flex items-center gap-1 tabular-nums">
                        <Calendar className="h-3 w-3" />
                        首任 {data.first_begin_date}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[var(--border)] text-[var(--ink-muted)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              aria-label="关闭基金经理抽屉"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* 4 Summary KPI Strip */}
          {data && (
            <div className="mt-4 grid grid-cols-2 sm:grid-cols-4 gap-2.5">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/55 px-3 py-2">
                <div className="eyebrow-label">从业年限</div>
                <div className="mt-0.5 text-[17px] font-bold tabular-nums text-[var(--ink-primary)]">
                  {isValidNum(data.career_years) ? `${data.career_years.toFixed(1)} 年` : '—'}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/55 px-3 py-2">
                <div className="eyebrow-label">在管基金（去重）</div>
                <div className="mt-0.5 text-[17px] font-bold tabular-nums text-[var(--accent)]">
                  {data.active_fund_group_count} 只
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/55 px-3 py-2">
                <div className="eyebrow-label">在管合并规模</div>
                <div className="mt-0.5 text-[17px] font-bold tabular-nums text-[var(--ink-primary)]">
                  {isValidNum(data.active_merged_aum) ? fmtYi(data.active_merged_aum, 1) : '—'}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/55 px-3 py-2">
                <div className="eyebrow-label">历史曾管份额</div>
                <div className="mt-0.5 text-[17px] font-bold tabular-nums text-[var(--ink-secondary)]">
                  {data.past_share_count} 只
                </div>
              </div>
            </div>
          )}

          {data?.person_key_inferred && (
            <div className="mt-2.5 flex items-center gap-1.5 text-[10.5px] text-[var(--ink-muted)]">
              <Info className="h-3 w-3 shrink-0 text-[var(--accent)]" />
              <span>
                身份归并键 <code className="font-mono-num">{data.person_key}</code> 由「姓名 + 首任管理人」确定性推导（上游无官方个人 ID），规模已按主基金去重不重复累加。
              </span>
            </div>
          )}
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4 space-y-4">
          {loading && (
            <div className="space-y-3">
              <div className="skeleton h-16 rounded-xl" />
              <div className="skeleton h-52 rounded-xl" />
            </div>
          )}
          {err && (
            <div className="rounded-xl border border-[var(--pos-border)] bg-[var(--pos-soft)] px-4 py-3 text-[12.5px] text-[var(--pos)]">
              加载基金经理档案失败：{err}
            </div>
          )}

          {data && !loading && (
            <>
              {/* Collapsible Resume */}
              {data.resume && (
                <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/40 px-3.5 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-[var(--ink-secondary)]">
                      <Briefcase className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                      个人履历
                    </span>
                    <button
                      type="button"
                      onClick={() => setBioOpen((v) => !v)}
                      className="text-[11px] font-medium text-[var(--accent)] hover:underline"
                    >
                      {bioOpen ? '收起' : '展开全文'}
                    </button>
                  </div>
                  <p className={`mt-1.5 text-[12px] leading-relaxed text-[var(--ink-secondary)] ${bioOpen ? '' : 'line-clamp-2'}`}>
                    {data.resume}
                  </p>
                </div>
              )}

              {/* Tabs + Main-share toggle */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-2">
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setTab('active')}
                    className={`rounded-lg px-3 py-1.5 text-[12px] font-semibold transition-colors ${
                      tab === 'active'
                        ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                        : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                    }`}
                  >
                    当前在管 ({data.active_share_count})
                  </button>
                  <button
                    type="button"
                    onClick={() => setTab('past')}
                    className={`rounded-lg px-3 py-1.5 text-[12px] font-semibold transition-colors ${
                      tab === 'past'
                        ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                        : 'text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]'
                    }`}
                  >
                    历史曾管 ({data.past_share_count})
                  </button>
                </div>

                <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11.5px] text-[var(--ink-secondary)]">
                  <input
                    type="checkbox"
                    checked={mainOnly}
                    onChange={(e) => setMainOnly(e.target.checked)}
                    className="h-3.5 w-3.5 rounded accent-[var(--accent)]"
                  />
                  <span>仅看主份额</span>
                </label>
              </div>

              {/* Managed Fund Cards/Rows */}
              {shownList.length === 0 ? (
                <div className="py-10 text-center text-[12.5px] text-[var(--ink-muted)]">
                  该分组下暂无基金记录
                </div>
              ) : (
                <div className="space-y-2">
                  {shownList.map((f) => {
                    const isSelf = f.ts_code === currentFundCode;
                    const primaryVal = f.is_money ? f.y7d_1y : f.ret_1y;
                    const tone = f.is_money ? 'accent' : valueTone(primaryVal);
                    return (
                      <button
                        key={`${f.ts_code}-${f.begin_date ?? ''}`}
                        type="button"
                        onClick={() => {
                          onSelectFund(f.ts_code, f.fund_name);
                          onClose();
                        }}
                        className={`group w-full rounded-xl border px-3.5 py-2.5 text-left transition-all ${
                          isSelf
                            ? 'border-[var(--accent-border)] bg-[var(--accent-soft)]'
                            : 'border-[var(--border)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <span className="truncate text-[13px] font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent)]">
                                {f.fund_name}
                              </span>
                              {isSelf && (
                                <span className="shrink-0 rounded bg-[var(--accent)] px-1.5 py-0.5 text-[9.5px] font-bold text-white">
                                  当前查看
                                </span>
                              )}
                              {f.status === 'D' && (
                                <span className="shrink-0 rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[9.5px] font-medium text-[var(--ink-muted)]">
                                  已清盘
                                </span>
                              )}
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] tabular-nums text-[var(--ink-muted)]">
                              <span className="font-mono-num">{f.ts_code}</span>
                              <span>{shortFundType(f.fund_type)}</span>
                              <span>
                                任期 {f.begin_date ?? '—'} → {f.end_date ?? '至今'}
                                {isValidNum(f.tenure_years) ? ` (${f.tenure_years.toFixed(1)}年)` : ''}
                              </span>
                              {isValidNum(f.latest_net_asset) && (
                                <span>规模 {fmtYi(f.latest_net_asset, 1)}</span>
                              )}
                            </div>
                          </div>

                          <div className="shrink-0 text-right tabular-nums">
                            <div className="flex items-center justify-end gap-1">
                              <span
                                className="text-[14px] font-bold"
                                style={{ color: toneColorVar(tone) }}
                              >
                                {isValidNum(primaryVal)
                                  ? f.is_money
                                    ? `${(primaryVal * 100).toFixed(3)}%`
                                    : fmtPct(primaryVal, 2, { signed: true })
                                  : '—'}
                              </span>
                              <ArrowUpRight className="h-3.5 w-3.5 text-[var(--ink-faint)] transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[var(--accent)]" />
                            </div>
                            <div className="mt-0.5 text-[10.5px] text-[var(--ink-muted)]">
                              {f.is_money
                                ? '近1年7日年化'
                                : isValidNum(f.mdd_1y)
                                  ? `近1年 · 撤 ${(f.mdd_1y * 100).toFixed(1)}%`
                                  : '近1年收益'}
                              {f.rank_1y && f.count_1y ? ` · ${fmtRank(f.rank_1y, f.count_1y)}` : ''}
                            </div>
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
