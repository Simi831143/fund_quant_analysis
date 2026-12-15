import { useMemo, useState } from 'react';
import { ArrowUpRight, ChevronDown, ChevronUp } from 'lucide-react';
import type { ChartPalette } from '../../lib/chartTheme';
import { fmtPct, isValidNum, toneColorVar, valueTone } from '../../lib/format';
import type { ScaleManagersResponse } from '../../types';
import { EChart } from '../EChart';
import { buildManagerGanttOption, buildScaleOption } from './detailCharts';

interface ScaleManagersTabProps {
  scaleMgr: ScaleManagersResponse | null;
  loading: boolean;
  cp: ChartPalette;
  onOpenManager: (personKey: string | null, name: string) => void;
}

export function ScaleManagersTab({ scaleMgr, loading, cp, onOpenManager }: ScaleManagersTabProps) {
  const [expandedMgr, setExpandedMgr] = useState<number | null>(null);
  const [showHolderTbl, setShowHolderTbl] = useState(false);
  const scaleOption = useMemo(() => buildScaleOption(scaleMgr, cp), [scaleMgr, cp]);
  const mgrGanttOption = useMemo(() => buildManagerGanttOption(scaleMgr, cp), [scaleMgr, cp]);

  if (loading && !scaleMgr) {
    return (
      <div className="space-y-4 anim-fade">
        <div className="skeleton h-[300px] rounded-2xl" />
        <div className="skeleton h-[260px] rounded-2xl" />
      </div>
    );
  }
  if (!scaleMgr) return null;

  return (
    <div className="space-y-5 anim-fade">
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

      {/* Institutional vs Retail Holder Structure (only shown when reported in DB) */}
      {scaleMgr.holder_structure && scaleMgr.holder_structure.rows.length > 0 && (() => {
        const hRows = scaleMgr.holder_structure!.rows;
        const latest = hRows[0];
        const inst = isValidNum(latest.inst_ratio) ? latest.inst_ratio : 0;
        const retail = isValidNum(latest.retail_ratio) ? latest.retail_ratio : 0;
        const internal = isValidNum(latest.internal_ratio) ? latest.internal_ratio : 0;
        const totalBar = Math.max(1, inst + retail);
        return (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-xs)]">
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <div className="flex items-center gap-2">
                <h3 className="text-[13px] font-bold text-[var(--ink-primary)]">持有人结构（机构 / 个人占比）</h3>
                {scaleMgr.holder_structure!.src_code !== scaleMgr.ts_code && (
                  <span className="text-[10.5px] text-[var(--ink-muted)]">主份额 {scaleMgr.holder_structure!.src_code}</span>
                )}
              </div>
              <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                更新于 {latest.end_date} · 共 {hRows.length} 期
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 mb-3 tabular-nums">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-3 py-2">
                <div className="text-[10.5px] text-[var(--ink-muted)]">机构持有</div>
                <div className="mt-0.5 text-[18px] font-extrabold text-[var(--accent-ink)]">
                  {isValidNum(latest.inst_ratio) ? `${latest.inst_ratio.toFixed(2)}%` : '—'}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-3 py-2">
                <div className="text-[10.5px] text-[var(--ink-muted)]">个人持有</div>
                <div className="mt-0.5 text-[18px] font-extrabold text-[var(--ink-primary)]">
                  {isValidNum(latest.retail_ratio) ? `${latest.retail_ratio.toFixed(2)}%` : '—'}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/65 px-3 py-2">
                <div className="text-[10.5px] text-[var(--ink-muted)]">内部持有</div>
                <div className="mt-0.5 text-[18px] font-extrabold text-[var(--ink-secondary)]">
                  {isValidNum(latest.internal_ratio) ? `${latest.internal_ratio.toFixed(2)}%` : '—'}
                </div>
              </div>
            </div>

            <div className="h-2.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)] flex">
              <div
                className="h-full transition-all duration-500"
                style={{ width: `${(inst / totalBar) * 100}%`, background: 'var(--accent)' }}
                title={`机构持有 ${inst.toFixed(2)}%`}
              />
              <div
                className="h-full transition-all duration-500"
                style={{ width: `${(retail / totalBar) * 100}%`, background: 'var(--ink-muted)', opacity: 0.4 }}
                title={`个人持有 ${retail.toFixed(2)}%`}
              />
            </div>

            {hRows.length > 1 && (
              <div className="mt-2.5 flex items-center justify-between text-[11px]">
                <span className="text-[var(--ink-muted)]">
                  {internal > 0.01 ? `注：内部持有占比 ${internal.toFixed(2)}%（半年报/年报口径）` : '半年报/年报定期披露口径'}
                </span>
                <button
                  type="button"
                  onClick={() => setShowHolderTbl((v) => !v)}
                  className="font-medium text-[var(--accent)] hover:underline"
                >
                  {showHolderTbl ? '收起历史期' : `展开历史 ${hRows.length} 期`}
                </button>
              </div>
            )}

            {showHolderTbl && hRows.length > 1 && (
              <div className="mt-2 max-h-[200px] overflow-auto rounded-xl border border-[var(--border)]">
                <table className="w-full text-[11.5px] tabular-nums">
                  <thead className="sticky top-0 bg-[var(--bg-subtle)] text-[var(--ink-muted)]">
                    <tr>
                      <th className="px-3 py-1.5 text-left font-semibold">报告期</th>
                      <th className="px-3 py-1.5 text-right font-semibold">机构持有(%)</th>
                      <th className="px-3 py-1.5 text-right font-semibold">个人持有(%)</th>
                      <th className="px-3 py-1.5 text-right font-semibold">内部持有(%)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {hRows.map((hr, i) => (
                      <tr key={`${hr.end_date}-${i}`} className="hover:bg-[var(--bg-hover)]">
                        <td className="px-3 py-1.5 font-mono-num text-[var(--ink-primary)]">{hr.end_date}</td>
                        <td className="px-3 py-1.5 text-right font-semibold text-[var(--accent-ink)]">
                          {isValidNum(hr.inst_ratio) ? `${hr.inst_ratio.toFixed(2)}%` : '—'}
                        </td>
                        <td className="px-3 py-1.5 text-right text-[var(--ink-primary)]">
                          {isValidNum(hr.retail_ratio) ? `${hr.retail_ratio.toFixed(2)}%` : '—'}
                        </td>
                        <td className="px-3 py-1.5 text-right text-[var(--ink-muted)]">
                          {isValidNum(hr.internal_ratio) ? `${hr.internal_ratio.toFixed(2)}%` : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        );
      })()}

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

        {scaleMgr.managers.length > 0 && (
          <div className="mt-4 divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border)]">
            {scaleMgr.managers.map((m, i) => {
              const isCur = !m.end_date && !scaleMgr.close_date;
              const open = expandedMgr === i;
              return (
                <div key={`${m.name}-${m.begin_date}-${i}`} className="px-3.5 py-2.5">
                  <div className="flex cursor-pointer items-center justify-between gap-3" onClick={() => setExpandedMgr(open ? null : i)}>
                    <div className="flex items-center gap-2 min-w-0">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenManager(m.person_key ?? null, m.name);
                        }}
                        className="inline-flex items-center gap-1 text-[13px] font-bold text-[var(--ink-primary)] transition-colors hover:text-[var(--accent)]"
                        title={`穿透查看 ${m.name} 在管及历任全部基金`}
                      >
                        <span>{m.name}</span>
                        <ArrowUpRight className="h-3.5 w-3.5 text-[var(--accent)]" />
                      </button>
                      {isCur && <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-ink)]">现任</span>}
                      {m.edu && <span className="text-[11px] text-[var(--ink-muted)]">{m.edu}</span>}
                      {m.gender && (
                        <span className="text-[11px] text-[var(--ink-faint)]">
                          {m.gender === 'F' ? '女' : m.gender === 'M' ? '男' : m.gender}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-[11.5px] tabular-nums text-[var(--ink-muted)] shrink-0">
                      {scaleMgr.is_money ? (
                        isValidNum(m.tenure_y7d_mean) && (
                          <span className="rounded-md bg-[var(--accent-soft)] px-1.5 py-0.5 text-[11px] font-semibold text-[var(--accent-ink)]">
                            任期7日年化均值 {fmtPct(m.tenure_y7d_mean, 2)}
                          </span>
                        )
                      ) : (
                        <>
                          {isValidNum(m.tenure_return) && (
                            <span
                              className="rounded-md bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[11px] font-bold"
                              style={{ color: toneColorVar(valueTone(m.tenure_return)) }}
                              title="该基金经理任职期间本基金复权净值(v2)累计回报"
                            >
                              任期回报 {fmtPct(m.tenure_return, 2, { signed: true })}
                            </span>
                          )}
                          {isValidNum(m.tenure_ann_return) && (
                            <span className="hidden sm:inline text-[11px] text-[var(--ink-secondary)]">
                              年化 {fmtPct(m.tenure_ann_return, 2, { signed: true })}
                            </span>
                          )}
                          {isValidNum(m.tenure_mdd) && (
                            <span className="hidden md:inline text-[11px] text-[var(--neg)]">
                              回撤 {fmtPct(m.tenure_mdd, 2)}
                            </span>
                          )}
                        </>
                      )}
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
    </div>
  );
}
