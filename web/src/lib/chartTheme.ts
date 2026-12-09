export interface ChartPalette {
  dark: boolean;
  pos: string;
  posAreaTop: string;
  posAreaBottom: string;
  neg: string;
  negAreaTop: string;
  negAreaBottom: string;
  accent: string;
  accentAreaTop: string;
  accentAreaBottom: string;
  bmk: string;
  amber: string;
  inkPrimary: string;
  inkSecondary: string;
  inkMuted: string;
  grid: string;
  axis: string;
  zeroLine: string;
  crosshair: string;
  surface: string;
  tipBg: string;
  tipBorder: string;
  series: readonly string[];
  stack: readonly string[];
}

export function getChartPalette(dark: boolean): ChartPalette {
  if (dark) {
    return {
      dark: true,
      pos: '#F06156',
      posAreaTop: 'rgba(240, 97, 86, 0.24)',
      posAreaBottom: 'rgba(240, 97, 86, 0.0)',
      neg: '#34D399',
      negAreaTop: 'rgba(52, 211, 153, 0.22)',
      negAreaBottom: 'rgba(52, 211, 153, 0.0)',
      accent: '#60A5FA',
      accentAreaTop: 'rgba(96, 165, 250, 0.24)',
      accentAreaBottom: 'rgba(96, 165, 250, 0.0)',
      bmk: '#94A3B8',
      amber: '#FBBF24',
      inkPrimary: '#F1F5F9',
      inkSecondary: '#CBD5E1',
      inkMuted: '#64748B',
      grid: 'rgba(226, 232, 240, 0.065)',
      axis: '#64748B',
      zeroLine: 'rgba(226, 232, 240, 0.22)',
      crosshair: 'rgba(226, 232, 240, 0.28)',
      surface: '#11161F',
      tipBg: 'rgba(17, 22, 31, 0.96)',
      tipBorder: 'rgba(226, 232, 240, 0.14)',
      series: ['#60A5FA', '#FBBF24', '#34D399', '#F472B6', '#A78BFA'],
      stack: [
        '#60A5FA', '#34D399', '#FBBF24', '#A78BFA', '#F472B6',
        '#38BDF8', '#2DD4BF', '#FACC15', '#818CF8', '#FB7185',
        '#93C5FD', '#6EE7B7', '#64748B',
      ],
    };
  }
  return {
    dark: false,
    pos: '#C83228',
    posAreaTop: 'rgba(200, 50, 40, 0.16)',
    posAreaBottom: 'rgba(200, 50, 40, 0.0)',
    neg: '#0E7A56',
    negAreaTop: 'rgba(14, 122, 86, 0.15)',
    negAreaBottom: 'rgba(14, 122, 86, 0.0)',
    accent: '#1D4ED8',
    accentAreaTop: 'rgba(29, 78, 216, 0.15)',
    accentAreaBottom: 'rgba(29, 78, 216, 0.0)',
    bmk: '#64748B',
    amber: '#D97706',
    inkPrimary: '#0F172A',
    inkSecondary: '#475569',
    inkMuted: '#94A3B8',
    grid: 'rgba(15, 23, 42, 0.065)',
    axis: '#94A3B8',
    zeroLine: 'rgba(15, 23, 42, 0.20)',
    crosshair: 'rgba(15, 23, 42, 0.22)',
    surface: '#FFFFFF',
    tipBg: 'rgba(255, 255, 255, 0.97)',
    tipBorder: 'rgba(15, 23, 42, 0.10)',
    series: ['#1D4ED8', '#D97706', '#0E7A56', '#BE185D', '#6D28D9'],
    stack: [
      '#1D4ED8', '#0E7A56', '#D97706', '#6D28D9', '#BE185D',
      '#0284C7', '#0F766E', '#CA8A04', '#4F46E5', '#DB2777',
      '#2563EB', '#059669', '#94A3B8',
    ],
  };
}

export function baseTooltip(cp: ChartPalette) {
  return {
    backgroundColor: cp.tipBg,
    borderColor: cp.tipBorder,
    borderWidth: 1,
    padding: [9, 12],
    textStyle: {
      color: cp.inkPrimary,
      fontSize: 12,
      fontFamily: 'ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif',
    },
    extraCssText: `border-radius: 10px; box-shadow: ${
      cp.dark ? '0 10px 28px rgba(0,0,0,0.55)' : '0 8px 24px rgba(15,23,42,0.10)'
    }; font-variant-numeric: tabular-nums;`,
  };
}

export const MONO_AXIS_FONT = {
  fontSize: 10.5,
  fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
};
