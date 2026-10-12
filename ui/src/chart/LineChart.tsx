/**
 * A single-axis line chart.
 *
 * Design decisions worth stating, because they are constraints rather than taste:
 *
 *  - **One y-axis, always.** Two scales on one plot invent a correlation that is not in the
 *    data. Series that need different scales become two charts.
 *  - **Slot colors are assigned by series identity, in fixed order**, never by rank, so
 *    filtering or reordering never repaints a line.
 *  - **Every point carries the artifact's own string.** The numeric `y` exists only to place
 *    the mark; the tooltip and the table beside the chart show the published text, so an
 *    exact value is never replaced by a rounded double on screen.
 *  - **Colors are the validated categorical slots** (see `chart/palette.ts`): adjacent CVD
 *    separation is checked, and light/dark are separately chosen steps, not an automatic flip.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { seriesColor } from "./palette";

export interface ChartPoint {
  /** The x label exactly as the artifact states it (usually an ISO date). */
  x: string;
  /** Mark position only. Never displayed. */
  y: number;
  /** The artifact's own text for this value — what the tooltip shows. */
  label: string;
  /** False when the artifact flags this reading as approximate. */
  exact?: boolean;
}

export interface ChartSeries {
  id: string;
  label: string;
  points: ChartPoint[];
}

export interface LineChartProps {
  title: string;
  series: ChartSeries[];
  /** Shown under the tick labels; states what the axis measures, in the artifact's words. */
  xCaption: string;
  yCaption: string;
  height?: number;
  /** Rendered in the tooltip footer, e.g. the artifact path. */
  provenance: string;
}

const MARGIN = { top: 16, right: 104, bottom: 44, left: 72 } as const;
const GRID_LINES = 5;

export function LineChart({ title, series, xCaption, yCaption, height = 320, provenance }: LineChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(880);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);

  useEffect(() => {
    const element = containerRef.current;
    if (element === null) return;
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry !== undefined && entry.contentRect.width > 0) {
        setWidth(Math.max(320, entry.contentRect.width));
      }
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const pointsPerSeries = series.map((item) => item.points);
  const maxLength = Math.max(0, ...pointsPerSeries.map((points) => points.length));

  const { min, max } = useMemo(() => {
    let low = Number.POSITIVE_INFINITY;
    let high = Number.NEGATIVE_INFINITY;
    for (const points of pointsPerSeries) {
      for (const point of points) {
        if (!Number.isFinite(point.y)) continue;
        if (point.y < low) low = point.y;
        if (point.y > high) high = point.y;
      }
    }
    if (!Number.isFinite(low) || !Number.isFinite(high)) return { min: 0, max: 1 };
    if (low === high) return { min: low - 1, max: high + 1 };
    const pad = (high - low) * 0.06;
    return { min: low - pad, max: high + pad };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series]);

  const plotWidth = Math.max(1, width - MARGIN.left - MARGIN.right);
  const plotHeight = Math.max(1, height - MARGIN.top - MARGIN.bottom);

  const xAt = useCallback((index: number) => MARGIN.left + (maxLength <= 1 ? plotWidth / 2 : (index / (maxLength - 1)) * plotWidth), [maxLength, plotWidth]);
  const yAt = useCallback((value: number) => MARGIN.top + plotHeight - ((value - min) / (max - min)) * plotHeight, [max, min, plotHeight]);

  const ticks = useMemo(() => {
    const out: number[] = [];
    for (let index = 0; index <= GRID_LINES - 1; index += 1) {
      out.push(min + ((max - min) * index) / (GRID_LINES - 1));
    }
    return out;
  }, [max, min]);

  const handleMove = (event: React.MouseEvent<SVGSVGElement>) => {
    if (maxLength === 0) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - bounds.left;
    const ratio = (x - MARGIN.left) / plotWidth;
    const index = Math.round(ratio * (maxLength - 1));
    setHoverIndex(Math.min(maxLength - 1, Math.max(0, index)));
  };

  if (maxLength === 0) {
    return (
      <div className="chart" ref={containerRef}>
        <p className="state state--none">The artifact publishes no series for this chart.</p>
      </div>
    );
  }

  const xLabels = [0, Math.floor((maxLength - 1) / 2), maxLength - 1];

  return (
    <div className="chart" ref={containerRef}>
      <h4 className="chart__title">{title}</h4>
      <div className="chart__legend" role="list">
        {series.map((item, index) => (
          <span className="chart__legend-item" role="listitem" key={item.id}>
            <span className="chart__swatch" style={{ background: seriesColor(index) }} aria-hidden="true" />
            <span className="chart__legend-label">{item.label}</span>
          </span>
        ))}
      </div>

      <div className="chart__frame">
        <svg
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`${title}. ${yCaption} against ${xCaption}.`}
          onMouseMove={handleMove}
          onMouseLeave={() => setHoverIndex(null)}
        >
          {ticks.map((tick, index) => (
            <g key={index}>
              <line
                x1={MARGIN.left}
                x2={MARGIN.left + plotWidth}
                y1={yAt(tick)}
                y2={yAt(tick)}
                className="chart__grid"
              />
              <text x={MARGIN.left - 8} y={yAt(tick) + 4} className="chart__tick chart__tick--y">
                {formatAxis(tick)}
              </text>
            </g>
          ))}

          {min < 0 && max > 0 ? (
            <line x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={yAt(0)} y2={yAt(0)} className="chart__zero" />
          ) : null}

          {series.map((item, index) => (
            <polyline
              key={item.id}
              className="chart__line"
              style={{ stroke: seriesColor(index) }}
              points={item.points
                .map((point, pointIndex) => `${xAt(pointIndex)},${yAt(point.y)}`)
                .join(" ")}
              fill="none"
            />
          ))}

          {hoverIndex !== null ? (
            <line
              x1={xAt(hoverIndex)}
              x2={xAt(hoverIndex)}
              y1={MARGIN.top}
              y2={MARGIN.top + plotHeight}
              className="chart__crosshair"
            />
          ) : null}

          {series.map((item, index) => {
            const point = item.points[hoverIndex ?? -1];
            if (hoverIndex === null || point === undefined) return null;
            return (
              <circle
                key={item.id}
                cx={xAt(hoverIndex)}
                cy={yAt(point.y)}
                r={4}
                className="chart__dot"
                style={{ fill: seriesColor(index) }}
              />
            );
          })}

          {xLabels.map((index) => {
            const point = series[0]?.points[index];
            if (point === undefined) return null;
            return (
              <text key={index} x={xAt(index)} y={height - 14} className="chart__tick chart__tick--x">
                {point.x}
              </text>
            );
          })}

          <text x={MARGIN.left + plotWidth / 2} y={height - 2} className="chart__axis-caption">
            {xCaption}
          </text>

          {series.map((item, index) => {
            const last = item.points[item.points.length - 1];
            if (last === undefined) return null;
            return (
              <text
                key={item.id}
                x={MARGIN.left + plotWidth + 8}
                y={yAt(last.y) + 4}
                className="chart__direct-label"
              >
                <tspan className="chart__swatch-text" style={{ fill: seriesColor(index) }}>
                  ●
                </tspan>{" "}
                {item.label}
              </text>
            );
          })}
        </svg>

        {hoverIndex !== null ? (
          <div className="chart__tooltip" style={{ left: tooltipLeft(xAt(hoverIndex), width) }}>
            <div className="chart__tooltip-x">{series[0]?.points[hoverIndex]?.x ?? ""}</div>
            <table className="chart__tooltip-table">
              <tbody>
                {series.map((item, index) => {
                  const point = item.points[hoverIndex];
                  if (point === undefined) return null;
                  return (
                    <tr key={item.id}>
                      <th scope="row">
                        <span className="chart__swatch" style={{ background: seriesColor(index) }} aria-hidden="true" />
                        {item.label}
                      </th>
                      <td>
                        <code>{point.label}</code>
                        {point.exact === false ? <span className="chip chip--approx">≈</span> : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="chart__tooltip-source">{provenance}</div>
          </div>
        ) : null}
      </div>

      <p className="chart__caption">
        {yCaption} · {xCaption}. Hover for the artifact's own values; the table below carries the same numbers.
        <br />
        <span className="chart__provenance">{provenance}</span>
      </p>
    </div>
  );
}

function tooltipLeft(x: number, width: number): number {
  const clamped = Math.min(Math.max(x + 12, 8), Math.max(8, width - 260));
  return clamped;
}

/** Axis ticks are condensed for space; the tooltip and the tables always show the full text. */
function formatAxis(value: number): string {
  const magnitude = Math.abs(value);
  if (magnitude !== 0 && magnitude < 0.001) return value.toExponential(1);
  if (magnitude >= 100000) return value.toExponential(1);
  return value.toFixed(3);
}
