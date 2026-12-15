import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { ECharts, EChartsCoreOption } from 'echarts';

interface EChartProps {
  option: EChartsCoreOption;
  height: number;
  className?: string;
  /** Connect multiple time-axis charts with synchronized crosshairs & tooltips (`echarts.connect`). */
  group?: string;
  onAxisHover?: (index: number | null) => void;
  /** Enable click-and-drag horizontal range selection on the chart grid (TradingView / Stocks style). */
  enableRangeDrag?: boolean;
  /** Active pinned range indices `[startIdx, endIdx]` (renders translucent selection band when set). */
  selectedRange?: [number, number] | null;
  onRangeChange?: (range: [number, number] | null) => void;
}

function resolvePixelToIndex(chart: ECharts, offsetX: number, offsetY: number): number | null {
  if (chart.isDisposed()) return null;
  try {
    const xVal = chart.convertFromPixel({ xAxisIndex: 0 }, offsetX);
    if (typeof xVal === 'number' && Number.isFinite(xVal)) {
      return Math.max(0, Math.round(xVal));
    }
  } catch {
    // fall through
  }
  try {
    const coord = chart.convertFromPixel({ gridIndex: 0 }, [offsetX, offsetY]);
    if (Array.isArray(coord) && typeof coord[0] === 'number' && Number.isFinite(coord[0])) {
      return Math.max(0, Math.round(coord[0]));
    }
  } catch {
    // fall through
  }
  try {
    const coord = chart.convertFromPixel({ seriesIndex: 0 }, [offsetX, offsetY]);
    if (Array.isArray(coord) && typeof coord[0] === 'number' && Number.isFinite(coord[0])) {
      return Math.max(0, Math.round(coord[0]));
    }
  } catch {
    return null;
  }
  return null;
}

export function EChart({
  option,
  height,
  className = '',
  group,
  onAxisHover,
  enableRangeDrag = false,
  selectedRange = null,
  onRangeChange,
}: EChartProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<ECharts | null>(null);
  const hoverCbRef = useRef(onAxisHover);
  const rangeCbRef = useRef(onRangeChange);
  const enableDragRef = useRef(enableRangeDrag);
  const selectedRangeRef = useRef(selectedRange);
  hoverCbRef.current = onAxisHover;
  rangeCbRef.current = onRangeChange;
  enableDragRef.current = enableRangeDrag;
  selectedRangeRef.current = selectedRange;

  const optGrid = (option as { grid?: { top?: number; bottom?: number; left?: number; right?: number } }).grid;
  const bandTop = typeof optGrid?.top === 'number' ? optGrid.top : 18;
  const bandBottom = typeof optGrid?.bottom === 'number' ? optGrid.bottom : 28;
  const gridLeftPad = typeof optGrid?.left === 'number' ? optGrid.left : 48;
  const gridRightPad = typeof optGrid?.right === 'number' ? optGrid.right : 16;

  const geomRef = useRef({ bandTop, bandBottom, gridLeftPad, gridRightPad });
  geomRef.current = { bandTop, bandBottom, gridLeftPad, gridRightPad };

  const dragRef = useRef<{
    active: boolean;
    moved: boolean;
    startX: number;
    startIdx: number;
    gridLeft: number;
    gridRight: number;
  } | null>(null);
  const [dragBand, setDragBand] = useState<{ left: number; width: number } | null>(null);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, {
      renderer: 'canvas',
      devicePixelRatio: Math.min(window.devicePixelRatio || 1, 2),
    });
    instRef.current = chart;
    if (group) {
      chart.group = group;
      echarts.connect(group);
    }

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

    // Native ZRender drag listeners work identically for mouse, pointer, trackpad & touch
    const zr = chart.getZr();
    const onZrDown = (ev: { offsetX?: number; offsetY?: number; event?: unknown }) => {
      if (!enableDragRef.current || chart.isDisposed()) return;
      const rawEv = ev.event as MouseEvent | undefined;
      if (rawEv && typeof rawEv.button === 'number' && rawEv.button !== 0) return;
      const x = ev.offsetX;
      const y = ev.offsetY;
      if (typeof x !== 'number' || typeof y !== 'number') return;
      const w = chart.getWidth();
      const h = chart.getHeight();
      const g = geomRef.current;
      // Ignore legend strip (top) and dataZoom slider (bottom)
      if (y < g.bandTop - 6 || y > h - g.bandBottom + 6) return;
      const gridLeft = Math.max(0, g.gridLeftPad);
      const gridRight = Math.max(gridLeft + 10, w - g.gridRightPad);
      if (x < gridLeft - 6 || x > gridRight + 6) return;
      const clampedX = Math.max(gridLeft, Math.min(gridRight, x));
      const idx = resolvePixelToIndex(chart, clampedX, y);
      if (idx === null) return;
      dragRef.current = {
        active: true,
        moved: false,
        startX: clampedX,
        startIdx: idx,
        gridLeft,
        gridRight,
      };
    };

    const onZrMove = (ev: { offsetX?: number; offsetY?: number }) => {
      const d = dragRef.current;
      if (!d || !d.active || chart.isDisposed()) return;
      if (typeof ev.offsetX !== 'number' || typeof ev.offsetY !== 'number') return;
      const x = Math.max(d.gridLeft, Math.min(d.gridRight, ev.offsetX));
      if (Math.abs(x - d.startX) >= 6) {
        d.moved = true;
      }
      if (!d.moved) return;
      const idx = resolvePixelToIndex(chart, x, ev.offsetY);
      if (idx !== null) {
        setDragBand({ left: Math.min(d.startX, x), width: Math.abs(x - d.startX) });
        const lo = Math.min(d.startIdx, idx);
        const hi = Math.max(d.startIdx, idx);
        if (hi > lo) {
          rangeCbRef.current?.([lo, hi]);
        }
      }
    };

    const finishDrag = () => {
      const d = dragRef.current;
      if (!d) return;
      dragRef.current = null;
      setDragBand(null);
      if (!d.moved && selectedRangeRef.current) {
        rangeCbRef.current?.(null);
      }
    };

    zr.on('mousedown', onZrDown);
    zr.on('mousemove', onZrMove);
    zr.on('mouseup', finishDrag);
    window.addEventListener('pointerup', finishDrag);
    window.addEventListener('mouseup', finishDrag);

    const ro = new ResizeObserver(() => {
      if (instRef.current && !instRef.current.isDisposed()) {
        instRef.current.resize();
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      zr.off('mousedown', onZrDown);
      zr.off('mousemove', onZrMove);
      zr.off('mouseup', finishDrag);
      window.removeEventListener('pointerup', finishDrag);
      window.removeEventListener('mouseup', finishDrag);
      chart.off('updateAxisPointer', handleAxis);
      chart.off('globalout', handleOut);
      chart.dispose();
      instRef.current = null;
    };
  }, [group]);

  useEffect(() => {
    const chart = instRef.current;
    if (!chart || chart.isDisposed()) return;
    chart.setOption(option, { notMerge: true, lazyUpdate: false });
  }, [option]);

  // Compute pinned range overlay coordinates cleanly via ECharts pixel conversion
  const pinnedBand = (() => {
    if (dragBand) return dragBand;
    if (!selectedRange || !instRef.current || instRef.current.isDisposed()) return null;
    const [a, b] = selectedRange;
    try {
      const pA = instRef.current.convertToPixel({ xAxisIndex: 0 }, a);
      const pB = instRef.current.convertToPixel({ xAxisIndex: 0 }, b);
      if (typeof pA === 'number' && typeof pB === 'number' && Number.isFinite(pA) && Number.isFinite(pB)) {
        const left = Math.min(pA, pB);
        const width = Math.max(2, Math.abs(pB - pA));
        return { left, width };
      }
    } catch {
      return null;
    }
    return null;
  })();

  return (
    <div
      data-range-drag={enableRangeDrag ? 'on' : 'off'}
      className={`relative select-none ${enableRangeDrag ? 'cursor-crosshair' : ''} ${className}`}
      style={{ height, width: '100%' }}
      onMouseLeave={() => {
        if (!dragRef.current?.active) hoverCbRef.current?.(null);
      }}
    >
      <div ref={hostRef} style={{ height, width: '100%' }} />
      {pinnedBand && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute border-x border-[var(--accent)]/65 bg-[var(--accent)]/[0.12] transition-none"
          style={{
            top: bandTop,
            bottom: bandBottom,
            left: pinnedBand.left,
            width: pinnedBand.width,
          }}
        />
      )}
    </div>
  );
}
