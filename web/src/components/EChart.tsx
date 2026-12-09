import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { ECharts, EChartsCoreOption } from 'echarts';

interface EChartProps {
  option: EChartsCoreOption;
  height: number;
  className?: string;
  onAxisHover?: (index: number | null) => void;
}

export function EChart({ option, height, className = '', onAxisHover }: EChartProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<ECharts | null>(null);
  const hoverCbRef = useRef(onAxisHover);
  hoverCbRef.current = onAxisHover;

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, {
      renderer: 'canvas',
      devicePixelRatio: Math.min(window.devicePixelRatio || 1, 2),
    });
    instRef.current = chart;

    const handleAxis = (ev: unknown) => {
      const cb = hoverCbRef.current;
      if (!cb) return;
      const e = ev as { axesInfo?: { value?: number | string }[] };
      const v = e?.axesInfo?.[0]?.value;
      if (typeof v === 'number' && Number.isFinite(v)) {
        cb(v);
      }
    };
    const handleOut = () => {
      hoverCbRef.current?.(null);
    };

    chart.on('updateAxisPointer', handleAxis);
    chart.on('globalout', handleOut);

    const ro = new ResizeObserver(() => {
      if (instRef.current && !instRef.current.isDisposed()) {
        instRef.current.resize();
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.off('updateAxisPointer', handleAxis);
      chart.off('globalout', handleOut);
      chart.dispose();
      instRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = instRef.current;
    if (!chart || chart.isDisposed()) return;
    chart.setOption(option, { notMerge: true, lazyUpdate: false });
  }, [option]);

  return (
    <div
      ref={hostRef}
      style={{ height, width: '100%' }}
      className={className}
      onMouseLeave={() => hoverCbRef.current?.(null)}
    />
  );
}
