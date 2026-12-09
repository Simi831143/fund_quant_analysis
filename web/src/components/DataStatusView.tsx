import { useEffect, useMemo, useState } from 'react';
import type { EChartsCoreOption } from 'echarts';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Database,
  RefreshCw,
  Search,
  Server,
} from 'lucide-react';
import { api, clearClientCache } from '../lib/api';
import { baseTooltip, getChartPalette, MONO_AXIS_FONT } from '../lib/chartTheme';
import { fmtInt, isValidNum } from '../lib/format';
import type { StatusResponse } from '../types';
import { EChart } from './EChart';

interface DataStatusViewProps {
  snapshotDate: string;
  dark: boolean;
}

type StatusTab = 'tables' | 'coverage' | 'tasks' | 'dq' | 'logs';

export function DataStatusView({ snapshotDate, dark }: DataStatusViewProps) {
  const [tab, setTab] = useState<StatusTab>('tables');
  const [exactGiant, setExactGiant] = useState(false);
  const [data, setData] = useState<StatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [msFilter, setMsFilter] = useState<string>('全部');
  const [tblQuery, setTblQuery] = useState('');

  // DQ sample explorer
  const [dqTbl, setDqTbl] = useState<string>('');
  const [dqRule, setDqRule] = useState<string>('');
  const [onlyUnres, setOnlyUnres] = useState(true);
  const [dqSamples, setDqSamples] = useState<Record<string, unknown>[]>([]);
  const [dqLoading, setDqLoading] = useState(false);

  const cp = useMemo(() => getChartPalette(dark), [dark]);

  const loadStatus = (refresh = false, exact = exactGiant) => {
    setLoading(true);
    setErr(null);
    if (refresh) clearClientCache();
    api
      .status({ exactGiant: exact, refresh, snapshotDate: snapshotDate || undefined })
      .then((res) => setData(res))
      .catch((e) => setErr((e as Error).message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadStatus(false, exactGiant);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exactGiant, snapshotDate]);

  useEffect(() => {
    if (tab !== 'dq') return;
    const ctrl = new AbortController();
    setDqLoading(true);
    api
      .dqSamples({ tableName: dqTbl || undefined, rule: dqRule || undefined, onlyUnresolved: onlyUnres, limit: 200 }, ctrl.signal)
      .then((res) => setDqSamples(res.items))
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setDqLoading(false);
      });
    return () => ctrl.abort();
  }, [tab, dqTbl, dqRule, onlyUnres]);

  const filteredTables = useMemo(() => {
    const q = tblQuery.trim().toLowerCase();
    return (data?.tables ?? []).filter((t) => {
      if (msFilter !== '全部' && t.milestone !== msFilter) return false;
      if (!q) return true;
      return t.table_name.toLowerCase().includes(q) || (t.description || '').toLowerCase().includes(q);
    });
  }, [data?.tables, msFilter, tblQuery]);

  // Fund type distribution chart
  const fundTypeOption = useMemo<EChartsCoreOption>(() => {
    const rows = data?.coverage.fund_type_df ?? [];
    if (!rows.length) return {};
    const rev = [...rows].reverse();
    return {
      animationDuration: 280,
      grid: { left: 96, right: 24, top: 28, bottom: 26 },
      legend: { top: 0, left: 0, textStyle: { color: cp.inkSecondary, fontSize: 11 } },
      tooltip: { ...baseTooltip(cp), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: { type: 'value', splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
      yAxis: { type: 'category', data: rev.map((r) => r.fund_type), axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.inkSecondary, fontSize: 11.5 } },
      series: [
        { name: '存续 (L)', type: 'bar', stack: 'st', itemStyle: { color: cp.accent }, data: rev.map((r) => r.live) },
        { name: '已清盘 (D)', type: 'bar', stack: 'st', itemStyle: { color: cp.inkMuted, opacity: 0.55 }, data: rev.map((r) => r.delisted) },
        { name: '状态空', type: 'bar', stack: 'st', itemStyle: { color: cp.amber, opacity: 0.75, borderRadius: [0, 4, 4, 0] }, data: rev.map((r) => r.unknown) },
      ],
    };
  }, [data?.coverage.fund_type_df, cp]);

  // Top DQ rules bar chart
  const dqBarOption = useMemo<EChartsCoreOption>(() => {
    const rows = [...(data?.dq_summary ?? [])]
      .map((r) => ({
        label: `${r.rule} (${r.table_name})`,
        val: Number(r.unresolved ?? r.issue_count ?? r.total ?? 0),
      }))
      .filter((r) => r.val > 0)
      .sort((a, b) => b.val - a.val)
      .slice(0, 12)
      .reverse();
    if (!rows.length) return {};
    return {
      animationDuration: 280,
      grid: { left: 16, right: 56, top: 12, bottom: 24, containLabel: true },
      tooltip: { ...baseTooltip(cp), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: { type: 'value', splitLine: { lineStyle: { color: cp.grid, type: 'dashed' } }, axisLabel: { color: cp.axis, ...MONO_AXIS_FONT } },
      yAxis: { type: 'category', data: rows.map((r) => r.label), axisLine: { lineStyle: { color: cp.grid } }, axisTick: { show: false }, axisLabel: { color: cp.inkSecondary, fontSize: 10.5 } },
      series: [{
        type: 'bar',
        barMaxWidth: 18,
        itemStyle: { color: cp.amber, borderRadius: [0, 4, 4, 0], opacity: 0.85 },
        label: { show: true, position: 'right', color: cp.inkSecondary, fontSize: 10, formatter: (p: { value: number }) => p.value.toLocaleString('en-US') },
        data: rows.map((r) => r.val),
      }],
    };
  }, [data?.dq_summary, cp]);

  const dqTables = useMemo(() => Array.from(new Set((data?.dq_summary ?? []).map((x) => x.table_name))).sort(), [data?.dq_summary]);
  const dqRulesForTbl = useMemo(
    () =>
      Array.from(
        new Set(
          (data?.dq_summary ?? [])
            .filter((x) => !dqTbl || x.table_name === dqTbl)
            .map((x) => x.rule),
        ),
      ).sort(),
    [data?.dq_summary, dqTbl],
  );

  const cov = data?.coverage;
  const kpis = cov
    ? [
        { label: 'PostgreSQL 体积', value: data.db_size, sub: '28 张 M1–M5 业务表', tone: 'primary' },
        { label: '基金主表总数', value: fmtInt(cov.total_funds), sub: `存续 ${fmtInt(cov.live_funds)} · 清盘 ${fmtInt(cov.delisted_funds)}`, tone: 'primary' },
        { label: 'M5 指标覆盖', value: fmtInt(cov.metrics_funds ?? 0), sub: `快照日 ${data.snapshot_date ?? '—'}`, tone: 'accent' },
        { label: '任务完成 Key', value: fmtInt(cov.collect_task.ok_keys), sub: `共 ${data.tasks.length} 项 collect_task`, tone: 'neg' },
        { label: '失败 Key 数', value: fmtInt(cov.collect_task.failed_keys), sub: cov.collect_task.failed_keys === 0 ? '全部成功' : '可断点续跑重试', tone: cov.collect_task.failed_keys > 0 ? 'warn' : 'neg' },
        { label: '未解决质量问题', value: fmtInt(cov.dq.unresolved_issues), sub: `隔离 ${fmtInt(cov.dq.adj_unreliable_funds)} 只复权异常`, tone: 'warn' },
      ]
    : [];

  const covMeters = cov
    ? [
        { label: '主代码归并 (main_code)', count: cov.with_main_code, denom: cov.total_funds },
        { label: '基金经理任职记录', count: cov.mgr_funds, denom: cov.total_funds },
        { label: 'M5 滚动指标覆盖', count: cov.metrics_funds ?? 0, denom: cov.total_funds },
        { label: 'M5 合并规模覆盖', count: cov.m5_scale_funds ?? 0, denom: cov.metrics_funds || cov.total_funds },
        { label: 'M5 综合费率覆盖', count: cov.m5_fee_funds ?? 0, denom: cov.metrics_funds || cov.total_funds },
        { label: 'AkShare 销售服务费', count: cov.fee_sales_funds, denom: cov.live_funds },
        { label: 'AkShare 债券持仓（近3年补全）', count: cov.bond_hold_funds, denom: cov.main_share_funds || cov.live_funds },
        { label: 'AkShare 行业配置（近3年补全）', count: cov.ind_alloc_funds, denom: cov.main_share_funds || cov.live_funds },
        { label: 'AkShare 资产配置（近3年补全）', count: cov.asset_alloc_funds, denom: cov.main_share_funds || cov.live_funds },
      ]
    : [];

  return (
    <div className="mx-auto max-w-[1440px] px-5 py-6 space-y-5 anim-fade">
      {/* Header Bar */}
      <div className="surface-card flex flex-wrap items-center justify-between gap-4 rounded-2xl px-5 py-4">
        <div className="flex items-center gap-3.5">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
            <Server className="h-5 w-5" />
          </span>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[19px] font-bold tracking-[-0.02em] text-[var(--ink-primary)]">
                数据状态与质量总览
              </h1>
              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--neg-soft)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--neg)]">
                <CheckCircle2 className="h-3 w-3" />
                READ ONLY
              </span>
            </div>
            <p className="mt-0.5 text-[12px] text-[var(--ink-muted)]">
              实时透视 M1–M5 全部 28 张业务表行数、新鲜度、覆盖率、断点任务进度与数据质量审计
              {data?.refreshed_at ? ` · 刷新于 ${data.refreshed_at}` : ''}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/60 px-3 py-1.5 text-[12px] text-[var(--ink-secondary)]">
            <input
              type="checkbox"
              checked={exactGiant}
              onChange={(e) => setExactGiant(e.target.checked)}
              className="h-3.5 w-3.5 rounded accent-[var(--accent)]"
            />
            <span>大表精确 COUNT(*)</span>
          </label>
          <button
            type="button"
            disabled={loading}
            onClick={() => loadStatus(true, exactGiant)}
            className="flex items-center gap-1.5 rounded-xl bg-[var(--brand-bg)] px-3.5 py-2 text-[12px] font-semibold text-[var(--brand-ink)] transition-colors hover:bg-[var(--brand-bg-hover)] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>刷新缓存快照</span>
          </button>
        </div>
      </div>

      {err && (
        <div className="rounded-xl border border-[var(--pos-border)] bg-[var(--pos-soft)] px-4 py-3 text-[12.5px] text-[var(--pos)]">
          加载数据状态失败：{err}
        </div>
      )}

      {/* 6 Uniform KPI Cards */}
      {loading && !data ? (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
          {Array.from({ length: 6 }).map((_, i) => <div key={i} className="skeleton h-[92px] rounded-2xl" />)}
        </div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
          {kpis.map((k) => {
            const color =
              k.tone === 'accent'
                ? 'var(--accent)'
                : k.tone === 'neg'
                  ? 'var(--neg)'
                  : k.tone === 'warn'
                    ? 'var(--warn)'
                    : 'var(--ink-primary)';
            return (
              <div
                key={k.label}
                className="surface-card flex flex-col justify-between rounded-2xl px-4 py-3.5 min-h-[92px]"
              >
                <div className="text-[11.5px] font-medium text-[var(--ink-muted)]">{k.label}</div>
                <div className="mt-1 text-[22px] font-bold tracking-[-0.025em] tabular-nums leading-tight" style={{ color }}>
                  {k.value}
                </div>
                <div className="mt-1 truncate text-[10.5px] tabular-nums text-[var(--ink-muted)]">{k.sub}</div>
              </div>
            );
          })}
        </div>
      )}

      {/* Tabs */}
      <div className="border-b border-[var(--border)]">
        <div className="no-scrollbar flex items-center gap-1 overflow-x-auto">
          {([
            ['tables', '28 张业务表'],
            ['coverage', '覆盖率统计'],
            ['tasks', 'collect_task 进度'],
            ['dq', 'data_quality_issue'],
            ['logs', 'fetch_log 汇总'],
          ] as const).map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k)}
              className={`relative shrink-0 px-4 py-2.5 text-[13px] font-semibold transition-colors whitespace-nowrap ${
                tab === k ? 'text-[var(--ink-primary)]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              }`}
            >
              {lbl}
              {tab === k && <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-[var(--accent)]" />}
            </button>
          ))}
        </div>
      </div>

      {/* TAB: 28 Tables */}
      {tab === 'tables' && data && (
        <div className="surface-card rounded-2xl overflow-hidden anim-fade">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {['全部', 'M1', 'M2', 'M3', 'M4', 'M5'].map((ms) => (
                <button
                  key={ms}
                  type="button"
                  onClick={() => setMsFilter(ms)}
                  className={`rounded-full px-3 py-1 text-[11.5px] font-semibold transition-colors ${
                    msFilter === ms
                      ? 'bg-[var(--brand-bg)] text-[var(--brand-ink)]'
                      : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                  }`}
                >
                  {ms}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-3 py-1.5">
              <Search className="h-3.5 w-3.5 text-[var(--ink-faint)]" />
              <input
                type="text"
                value={tblQuery}
                onChange={(e) => setTblQuery(e.target.value)}
                placeholder="筛选表名或说明…"
                className="w-48 bg-transparent text-[12px] text-[var(--ink-primary)] focus:outline-none"
              />
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-[12.5px] tabular-nums">
              <thead className="border-b border-[var(--border)] bg-[var(--bg-subtle)]/70 text-[11px] text-[var(--ink-muted)]">
                <tr>
                  <th className="px-4 py-2.5 text-left font-semibold">里程碑</th>
                  <th className="px-4 py-2.5 text-left font-semibold">表名</th>
                  <th className="px-4 py-2.5 text-left font-semibold">业务说明</th>
                  <th className="px-4 py-2.5 text-right font-semibold">行数</th>
                  <th className="px-4 py-2.5 text-center font-semibold">统计口径</th>
                  <th className="px-4 py-2.5 text-right font-semibold">最新业务日</th>
                  <th className="px-4 py-2.5 text-right font-semibold">最近入库时间</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {filteredTables.map((t) => (
                  <tr key={t.table_name} className="hover:bg-[var(--bg-hover)]">
                    <td className="px-4 py-2.5">
                      <span className="rounded-md bg-[var(--accent-soft)] px-2 py-0.5 font-mono-num text-[10.5px] font-bold text-[var(--accent-ink)]">
                        {t.milestone}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono-num font-semibold text-[var(--ink-primary)]">
                      <span className="inline-flex items-center gap-2">
                        <span className={`h-1.5 w-1.5 rounded-full ${t.row_count > 0 ? 'bg-emerald-500' : 'bg-slate-400'}`} />
                        {t.table_name}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-[var(--ink-secondary)]">{t.description}</td>
                    <td className="px-4 py-2.5 text-right font-semibold text-[var(--ink-primary)]">{fmtInt(t.row_count)}</td>
                    <td className="px-4 py-2.5 text-center">
                      <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                        t.count_mode === 'exact'
                          ? 'bg-[var(--neg-soft)] text-[var(--neg)]'
                          : 'bg-[var(--bg-subtle)] text-[var(--ink-muted)]'
                      }`}>
                        {t.count_mode === 'exact' ? '精确' : 'PG估算'}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono-num text-[var(--ink-secondary)]">{t.latest_biz_date}</td>
                    <td className="px-4 py-2.5 text-right font-mono-num text-[var(--ink-muted)]">{t.last_updated}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB: Coverage */}
      {tab === 'coverage' && data && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 anim-fade">
          <div className="surface-card rounded-2xl p-5">
            <div className="mb-3 flex items-center gap-2">
              <Database className="h-4 w-4 text-[var(--accent)]" />
              <h3 className="text-[13.5px] font-bold text-[var(--ink-primary)]">基金类型与存续状态分布</h3>
            </div>
            <EChart option={fundTypeOption} height={330} />
          </div>

          <div className="surface-card rounded-2xl p-5 space-y-3.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-[var(--accent)]" />
                <h3 className="text-[13.5px] font-bold text-[var(--ink-primary)]">关键维度覆盖进度</h3>
              </div>
              <span className="text-[11px] text-[var(--ink-muted)]">参考指数 {data.coverage.index_cnt} 只</span>
            </div>
            <div className="space-y-3">
              {covMeters.map((m) => {
                const pct = m.denom > 0 ? Math.min(100, (m.count / m.denom) * 100) : 0;
                return (
                  <div key={m.label} className="space-y-1">
                    <div className="flex items-center justify-between text-[12px]">
                      <span className="font-medium text-[var(--ink-secondary)]">{m.label}</span>
                      <span className="tabular-nums text-[var(--ink-primary)]">
                        <strong>{fmtInt(m.count)}</strong>
                        <span className="text-[var(--ink-muted)]"> / {fmtInt(m.denom)} ({pct.toFixed(1)}%)</span>
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                      <div
                        className="h-full rounded-full transition-all duration-500"
                        style={{
                          width: `${pct}%`,
                          background: pct >= 95 ? 'var(--neg)' : 'var(--accent)',
                        }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* TAB: collect_task */}
      {tab === 'tasks' && data && (
        <div className="surface-card rounded-2xl overflow-hidden anim-fade">
          <div className="overflow-x-auto">
            <table className="w-full text-[12px] tabular-nums">
              <thead className="border-b border-[var(--border)] bg-[var(--bg-subtle)]/70 text-[11px] text-[var(--ink-muted)]">
                <tr>
                  <th className="px-4 py-2.5 text-left font-semibold">任务名</th>
                  <th className="w-[200px] px-4 py-2.5 text-left font-semibold">完成度</th>
                  <th className="px-4 py-2.5 text-right font-semibold">成功</th>
                  <th className="px-4 py-2.5 text-right font-semibold">失败</th>
                  <th className="px-4 py-2.5 text-right font-semibold">总计 Key</th>
                  <th className="px-4 py-2.5 text-right font-semibold">累计行数</th>
                  <th className="px-4 py-2.5 text-right font-semibold">最近完成</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {data.tasks.map((t) => {
                  const pct = t.total > 0 ? (t.ok / t.total) * 100 : 0;
                  return (
                    <tr key={t.task} className="hover:bg-[var(--bg-hover)]">
                      <td className="px-4 py-2 font-mono-num font-semibold text-[var(--ink-primary)]">{t.task}</td>
                      <td className="px-4 py-2">
                        <div className="flex items-center gap-2">
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                            <div
                              className="h-full rounded-full"
                              style={{ width: `${pct}%`, background: t.failed > 0 ? 'var(--warn)' : 'var(--neg)' }}
                            />
                          </div>
                          <span className="w-11 text-right text-[11px] text-[var(--ink-muted)]">{pct.toFixed(1)}%</span>
                        </div>
                      </td>
                      <td className="px-4 py-2 text-right text-[var(--neg)] font-medium">{fmtInt(t.ok)}</td>
                      <td className="px-4 py-2 text-right font-semibold" style={{ color: t.failed > 0 ? 'var(--pos)' : 'var(--ink-faint)' }}>
                        {fmtInt(t.failed)}
                      </td>
                      <td className="px-4 py-2 text-right text-[var(--ink-secondary)]">{fmtInt(t.total)}</td>
                      <td className="px-4 py-2 text-right text-[var(--ink-secondary)]">{fmtInt(t.total_rows)}</td>
                      <td className="px-4 py-2 text-right font-mono-num text-[var(--ink-muted)]">{t.last_finished ?? '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB: DQ issues */}
      {tab === 'dq' && data && (
        <div className="space-y-4 anim-fade">
          <div className="surface-card rounded-2xl p-5">
            <div className="mb-2 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-[var(--warn)]" />
              <h3 className="text-[13.5px] font-bold text-[var(--ink-primary)]">Top 12 数据质量规则分布（未解决）</h3>
            </div>
            <EChart option={dqBarOption} height={320} />
          </div>

          <div className="surface-card rounded-2xl overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={dqTbl}
                  onChange={(e) => {
                    setDqTbl(e.target.value);
                    setDqRule('');
                  }}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">全部表 ({dqTables.length})</option>
                  {dqTables.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
                <select
                  value={dqRule}
                  onChange={(e) => setDqRule(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">全部规则 ({dqRulesForTbl.length})</option>
                  {dqRulesForTbl.map((r) => <option key={r} value={r}>{r}</option>)}
                </select>
                <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-[var(--ink-secondary)]">
                  <input type="checkbox" checked={onlyUnres} onChange={(e) => setOnlyUnres(e.target.checked)} className="h-3.5 w-3.5 rounded accent-[var(--accent)]" />
                  <span>仅未解决</span>
                </label>
              </div>
              <span className="text-[11.5px] tabular-nums text-[var(--ink-muted)]">
                {dqLoading ? '加载中…' : `抽样 ${dqSamples.length} 条`}
              </span>
            </div>

            <div className="max-h-[420px] overflow-auto">
              <table className="w-full text-[11.5px] tabular-nums">
                <thead className="sticky top-0 border-b border-[var(--border)] bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                  <tr>
                    <th className="px-3.5 py-2 text-left font-semibold">代码</th>
                    <th className="px-3.5 py-2 text-left font-semibold">表</th>
                    <th className="px-3.5 py-2 text-left font-semibold">规则</th>
                    <th className="px-3.5 py-2 text-left font-semibold">日期</th>
                    <th className="px-3.5 py-2 text-left font-semibold">详情</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {dqSamples.map((r, i) => (
                    <tr key={i} className="hover:bg-[var(--bg-hover)]">
                      <td className="px-3.5 py-1.5 font-mono-num font-semibold text-[var(--ink-primary)] whitespace-nowrap">{String(r.ts_code ?? '—')}</td>
                      <td className="px-3.5 py-1.5 font-mono-num text-[var(--ink-muted)] whitespace-nowrap">{String(r.table_name ?? '')}</td>
                      <td className="px-3.5 py-1.5 font-mono-num text-[var(--ink-secondary)] whitespace-nowrap">{String(r.rule ?? '')}</td>
                      <td className="px-3.5 py-1.5 font-mono-num text-[var(--ink-muted)] whitespace-nowrap">{String(r.date ?? '—')}</td>
                      <td className="px-3.5 py-1.5 text-[var(--ink-secondary)] max-w-[420px] truncate" title={String(r.detail ?? '')}>{String(r.detail ?? '—')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB: fetch_log */}
      {tab === 'logs' && data && (
        <div className="surface-card rounded-2xl overflow-hidden anim-fade">
          <div className="overflow-x-auto">
            <table className="w-full text-[12px] tabular-nums">
              <thead className="border-b border-[var(--border)] bg-[var(--bg-subtle)]/70 text-[11px] text-[var(--ink-muted)]">
                <tr>
                  <th className="px-4 py-2.5 text-left font-semibold">数据源</th>
                  <th className="px-4 py-2.5 text-left font-semibold">接口名</th>
                  <th className="px-4 py-2.5 text-right font-semibold">调用次数</th>
                  <th className="px-4 py-2.5 text-right font-semibold">成功</th>
                  <th className="px-4 py-2.5 text-right font-semibold">失败</th>
                  <th className="px-4 py-2.5 text-right font-semibold">返回行数</th>
                  <th className="px-4 py-2.5 text-right font-semibold">最近调用</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {data.fetch_logs.map((r, i) => (
                  <tr key={i} className="hover:bg-[var(--bg-hover)]">
                    <td className="px-4 py-2 font-medium text-[var(--ink-secondary)]">{String(r.source ?? '—')}</td>
                    <td className="px-4 py-2 font-mono-num font-semibold text-[var(--ink-primary)]">{String(r.api_name ?? r.api ?? '—')}</td>
                    <td className="px-4 py-2 text-right">{isValidNum(r.calls) ? fmtInt(r.calls) : isValidNum(r.total_calls) ? fmtInt(r.total_calls) : '—'}</td>
                    <td className="px-4 py-2 text-right text-[var(--neg)]">{isValidNum(r.ok_calls) ? fmtInt(r.ok_calls) : '—'}</td>
                    <td className="px-4 py-2 text-right text-[var(--pos)]">{isValidNum(r.err_calls) ? fmtInt(r.err_calls) : isValidNum(r.failed_calls) ? fmtInt(r.failed_calls) : '0'}</td>
                    <td className="px-4 py-2 text-right text-[var(--ink-secondary)]">{isValidNum(r.total_rows) ? fmtInt(r.total_rows) : '—'}</td>
                    <td className="px-4 py-2 text-right font-mono-num text-[var(--ink-muted)]">{String(r.last_fetched ?? '—')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
