import { memo, useId } from 'react';
import type { SparklineItem } from '../types';

interface SparklineProps {
  data?: SparklineItem;
  loading?: boolean;
  width?: number;
  height?: number;
}

export const Sparkline = memo(function Sparkline({
  data,
  loading = false,
  width = 64,
  height = 24,
}: SparklineProps) {
  const gradId = useId();

  if (loading && !data) {
    return <div className="skeleton shrink-0" style={{ width, height: 18 }} />;
  }

  if (!data || data.pts.length < 2) {
    return (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="shrink-0 opacity-40" aria-hidden="true">
        <line
          x1={2}
          y1={height / 2}
          x2={width - 2}
          y2={height / 2}
          stroke="var(--ink-faint)"
          strokeWidth={1}
          strokeDasharray="2 2"
        />
      </svg>
    );
  }

  const pts = data.pts;
  let min = pts[0];
  let max = pts[0];
  for (let i = 1; i < pts.length; i++) {
    if (pts[i] < min) min = pts[i];
    if (pts[i] > max) max = pts[i];
  }
  const span = max - min;
  const padX = 2.5;
  const padY = 3;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const coords = pts.map((v, i) => {
    const x = padX + (i / (pts.length - 1)) * innerW;
    const y = span < 1e-9 ? height / 2 : padY + (1 - (v - min) / span) * innerH;
    return [x, y] as const;
  });

  const lineD = coords.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const areaD = `${lineD} L${coords[coords.length - 1][0].toFixed(1)},${(height - 1).toFixed(1)} L${coords[0][0].toFixed(1)},${(height - 1).toFixed(1)} Z`;
  const [lx, ly] = coords[coords.length - 1];
  const y0 = coords[0][1];

  const isMoney = data.kind === 'money';
  const chg = data.chg ?? 0;
  const stroke = isMoney
    ? 'var(--accent)'
    : chg > 1e-6
      ? 'var(--pos)'
      : chg < -1e-6
        ? 'var(--neg)'
        : 'var(--ink-faint)';

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="shrink-0 overflow-visible" aria-hidden="true">
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.20" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0.0" />
        </linearGradient>
      </defs>
      <line
        x1={padX}
        y1={y0}
        x2={width - padX}
        y2={y0}
        stroke="var(--border-strong)"
        strokeWidth={0.75}
        strokeDasharray="1.5 2"
      />
      <path d={areaD} fill={`url(#${gradId})`} />
      <path d={lineD} fill="none" stroke={stroke} strokeWidth={1.4} strokeLinecap="round" strokeLinejoin="round" />
      <circle cx={lx} cy={ly} r={1.8} fill={stroke} />
    </svg>
  );
});
