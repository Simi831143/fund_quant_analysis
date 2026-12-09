// Refined institutional series colors calibrated for high contrast in Light & Dark modes
export const SERIES_COLORS_LIGHT = ['#1D4ED8', '#D97706', '#0E7A56', '#BE185D', '#6D28D9'] as const;
export const SERIES_COLORS_DARK = ['#60A5FA', '#FBBF24', '#34D399', '#F472B6', '#A78BFA'] as const;

export const STACK_COLORS_LIGHT = [
  '#1D4ED8', '#0E7A56', '#D97706', '#6D28D9', '#BE185D',
  '#0284C7', '#0F766E', '#CA8A04', '#4F46E5', '#DB2777',
  '#2563EB', '#059669', '#94A3B8',
] as const;

export const STACK_COLORS_DARK = [
  '#60A5FA', '#34D399', '#FBBF24', '#A78BFA', '#F472B6',
  '#38BDF8', '#2DD4BF', '#FACC15', '#818CF8', '#FB7185',
  '#93C5FD', '#6EE7B7', '#64748B',
] as const;

export function getSeriesColors(dark: boolean): readonly string[] {
  return dark ? SERIES_COLORS_DARK : SERIES_COLORS_LIGHT;
}

export const QUICK_WINDOWS = [
  { key: '1m', label: '1月' },
  { key: '3m', label: '3月' },
  { key: '6m', label: '6月' },
  { key: 'ytd', label: '今年' },
  { key: '1y', label: '1年' },
  { key: '3y', label: '3年' },
  { key: '5y', label: '5年' },
  { key: 'inception', label: '成立来' },
] as const;

export const CHART_RANGES = [
  { key: '1m', label: '1M', title: '近1月' },
  { key: '3m', label: '3M', title: '近3月' },
  { key: '6m', label: '6M', title: '近6月' },
  { key: 'ytd', label: 'YTD', title: '今年以来' },
  { key: '1y', label: '1Y', title: '近1年' },
  { key: '3y', label: '3Y', title: '近3年' },
  { key: '5y', label: '5Y', title: '近5年' },
  { key: 'all', label: 'ALL', title: '全部历史' },
] as const;

export const COMPARE_RANGES = [
  { key: '近6月', label: '6M' },
  { key: '今年以来', label: 'YTD' },
  { key: '近1年', label: '1Y' },
  { key: '近3年', label: '3Y' },
  { key: '近5年', label: '5Y' },
  { key: '共同区间', label: '共同区间' },
  { key: '自定义', label: '自定义' },
] as const;

export const WIN_SHORT_CN: Record<string, string> = {
  '1w': '1周', '1m': '1月', '3m': '3月', '6m': '6月',
  ytd: '今年', '1y': '1年', '2y': '2年', '3y': '3年',
  '5y': '5年', inception: '成立来',
};

export function isValidNum(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v);
}

export function fmtPct(v: number | null | undefined, digits = 2, opts?: { signed?: boolean; alreadyPct?: boolean }): string {
  if (!isValidNum(v)) return '—';
  const pct = opts?.alreadyPct ? v : v * 100;
  const sign = opts?.signed && pct > 1e-9 ? '+' : '';
  return `${sign}${pct.toFixed(digits)}%`;
}

export function fmtRatio(v: number | null | undefined, digits = 2): string {
  if (!isValidNum(v)) return '—';
  return v.toFixed(digits);
}

export function fmtNav(v: number | null | undefined, digits = 4): string {
  if (!isValidNum(v)) return '—';
  return v.toFixed(digits);
}

export function fmtYi(yuan: number | null | undefined, digits = 2): string {
  if (!isValidNum(yuan)) return '—';
  const yi = yuan / 1e8;
  if (Math.abs(yi) >= 1000) return `${yi.toLocaleString('zh-CN', { maximumFractionDigits: 1, minimumFractionDigits: 1 })} 亿`;
  if (Math.abs(yi) >= 100) return `${yi.toFixed(1)} 亿`;
  return `${yi.toFixed(digits)} 亿`;
}

export function fmtYiCompact(yuan: number | null | undefined): string {
  if (!isValidNum(yuan)) return '—';
  const yi = yuan / 1e8;
  if (yi >= 1000) return `${yi.toLocaleString('en-US', { maximumFractionDigits: 0 })}亿`;
  if (yi >= 10) return `${yi.toFixed(1)}亿`;
  return `${yi.toFixed(2)}亿`;
}

export function fmtInt(v: number | null | undefined): string {
  if (!isValidNum(v)) return '—';
  return Math.round(v).toLocaleString('en-US');
}

export function fmtRank(rank: number | null | undefined, count: number | null | undefined, pct?: number | null): string {
  if (!isValidNum(rank) || !isValidNum(count) || count <= 0) return '—';
  const p = isValidNum(pct) ? ` · 前${(pct * 100).toFixed(1)}%` : '';
  return `${Math.round(rank)}/${Math.round(count)}${p}`;
}

export function shortFundType(ft: string | null | undefined): string {
  if (!ft) return '未知';
  return ft.replace('短期理财债券型', '理财债').replace('货币市场型', '货币型');
}

export function truncateName(name: string | null | undefined, maxLen = 10): string {
  const s = (name ?? '').trim();
  if (!s || s.length <= maxLen) return s;
  let cut = s.slice(0, maxLen);
  for (const [open, close] of [['(', ')'], ['（', '）']] as const) {
    const pos = cut.lastIndexOf(open);
    if (pos >= 2 && !cut.slice(pos).includes(close)) {
      cut = cut.slice(0, pos);
    }
  }
  cut = cut.replace(/[\s(（\-·—_/、，,]+$/, '');
  return (cut || s.slice(0, maxLen)) + '…';
}

export function valueTone(v: number | null | undefined): 'pos' | 'neg' | 'zero' | 'muted' {
  if (!isValidNum(v)) return 'muted';
  if (v > 1e-9) return 'pos';
  if (v < -1e-9) return 'neg';
  return 'zero';
}

export function toneColorVar(tone: 'pos' | 'neg' | 'zero' | 'muted' | 'accent'): string {
  if (tone === 'pos') return 'var(--pos)';
  if (tone === 'neg') return 'var(--neg)';
  if (tone === 'accent') return 'var(--accent)';
  if (tone === 'muted') return 'var(--ink-faint)';
  return 'var(--ink-primary)';
}

export function shareSuffix(name: string | null | undefined): string {
  const s = (name ?? '').trim();
  const m = s.match(/[-]([A-Za-z0-9]{1,3})$/);
  if (m) return m[1];
  const m2 = s.match(/([ACEHYIDB])$/);
  if (m2 && s.length >= 4 && /[\u4e00-\u9fa5）)]$/.test(s.slice(0, -1))) return m2[1];
  return '';
}

export function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function downloadCsv(filename: string, headers: string[], rows: (string | number | null | undefined)[][]): void {
  const esc = (v: unknown) => {
    const s = v === null || v === undefined ? '' : String(v);
    if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
    return s;
  };
  const lines = [headers.map(esc).join(','), ...rows.map((r) => r.map(esc).join(','))];
  const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
