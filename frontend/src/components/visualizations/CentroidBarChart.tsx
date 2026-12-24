import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import {
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  ReferenceLine,
  Tooltip,
  getNiceTickValues,
} from "recharts";
import {
  ChartContainer,
  type ChartConfig,
} from "@/components/ui/chart";
import type { Opinion, CalculationResult } from "@/types/api";

const CHART_COLORS: ChartConfig = {
  centroid: "hsl(var(--primary))",
  mean: "hsl(var(--chart-mean))",
  median: "hsl(var(--chart-median))",
  compromise: "hsl(var(--primary))",
};

const AXIS_COLOR = "hsl(var(--muted-foreground))";

interface CentroidBarChartProps {
  readonly opinions: Opinion[];
  readonly result: CalculationResult;
  readonly scaleMin: number;
  readonly scaleMax: number;
  readonly scaleUnit?: string;
}

interface ChartDataItem {
  x: number;
  y: number;
  centroid: number;
  lower: number;
  peak: number;
  upper: number;
  fullName: string;
  position: string;
}

function CustomTooltip({
  active,
  payload,
  tChart,
  tFuzzy,
}: {
  readonly active?: boolean;
  readonly payload?: Array<{ payload: ChartDataItem }>;
  readonly tChart: (key: string) => string;
  readonly tFuzzy: (key: string) => string;
}) {
  if (!active || !payload?.length) return null;

  const data = payload[0].payload;

  return (
    <div className="rounded-lg border border-border/50 bg-background px-3 py-2 text-xs shadow-xl" role="tooltip">
      <div className="font-medium">{data.fullName}</div>
      {data.position && (
        <div className="text-muted-foreground">{data.position}</div>
      )}
      <div className="mt-1.5 space-y-0.5 font-mono">
        <div>
          {tFuzzy("fuzzy.lower")}: {data.lower.toFixed(2)} | {tFuzzy("fuzzy.peak")}: {data.peak.toFixed(2)} | {tFuzzy("fuzzy.upper")}: {data.upper.toFixed(2)}
        </div>
        <div className="font-medium">
          {tChart("centroidChart.centroidValue")}: {data.centroid.toFixed(2)}
        </div>
      </div>
    </div>
  );
}

function usePrefersReducedMotion(): boolean {
  if (typeof globalThis === "undefined" || typeof globalThis.matchMedia !== "function") {
    return false;
  }
  return globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Round ticks around the centroids. The first and the last one bound the axis, inside the scale.
 *
 * An opinion older than the guard on scale changes can lie outside the scale; the axis then reaches it.
 */
function axisTicks(centroids: number[], scaleMin: number, scaleMax: number): number[] {
  const min = centroids[0] ?? scaleMin;
  const max = centroids[centroids.length - 1] ?? scaleMax;
  const low = Math.min(scaleMin, min);
  const high = Math.max(scaleMax, max);
  const clamp = (value: number) => Math.min(Math.max(value, low), high);
  const padding = (max - min) * 0.15 || 5;
  const start = clamp(min - padding);
  const end = clamp(max + padding);
  const ticks = getNiceTickValues([start, end], 5, true, "snap125");
  // The library always returns five ticks, so some of them can lie wholly outside the data.
  const used = ticks.filter(
    (_, index) =>
      (index === 0 || ticks[index - 1] < end) &&
      (index === ticks.length - 1 || ticks[index + 1] > start),
  );
  return [...new Set(used.map(clamp))];
}

export function CentroidBarChart({
  opinions,
  result,
  scaleMin,
  scaleMax,
  scaleUnit,
}: CentroidBarChartProps) {
  const { t: tCommon } = useTranslation();
  const prefersReducedMotion = usePrefersReducedMotion();

  const chartData = useMemo(() => {
    const sorted = [...opinions].sort((a, b) => a.centroid - b.centroid);
    return sorted.map((op): ChartDataItem => ({
      x: Number.parseFloat(op.centroid.toFixed(2)),
      y: 1,
      centroid: Number.parseFloat(op.centroid.toFixed(2)),
      lower: op.lower_bound,
      peak: op.peak,
      upper: op.upper_bound,
      fullName: `${op.user_first_name} ${op.user_last_name ?? ""}`.trim(),
      position: op.position,
    }));
  }, [opinions]);

  const ticks = axisTicks(
    chartData.map((item) => item.x),
    scaleMin,
    scaleMax,
  );

  const meanC = result.arithmetic_mean.centroid;
  const medianC = result.median.centroid;
  const compromiseC = result.best_compromise.centroid;

  return (
    <figure aria-label={tCommon("a11y.centroidChartDesc")}>
      <p className="sr-only">
        {tCommon("centroidChart.srSummary", {
          count: chartData.length,
          min: chartData[0]?.centroid,
          max: chartData[chartData.length - 1]?.centroid,
          mean: meanC.toFixed(2),
          median: medianC.toFixed(2),
          compromise: compromiseC.toFixed(2),
        })}
      </p>
      <ChartContainer config={CHART_COLORS} className="h-[130px] w-full aspect-auto!">
        <ScatterChart
          margin={{ top: 12, right: 20, left: 20, bottom: 0 }}
          accessibilityLayer
        >
          <XAxis
            type="number"
            dataKey="x"
            domain={[ticks[0], ticks[ticks.length - 1]]}
            ticks={ticks}
            tick={{ fill: AXIS_COLOR }}
            tickLine={false}
            axisLine={{ stroke: AXIS_COLOR }}
            fontSize={11}
            height={scaleUnit ? 40 : 30}
            label={
              scaleUnit
                ? {
                    value: scaleUnit,
                    position: "insideBottomRight",
                    offset: 4,
                    fontSize: 11,
                    fill: AXIS_COLOR,
                  }
                : undefined
            }
          />

          <YAxis
            type="number"
            dataKey="y"
            hide
            domain={[0.4, 1.6]}
          />

          <Tooltip
            content={
              <CustomTooltip
                tChart={tCommon}
                tFuzzy={tCommon}
              />
            }
          />

          <ReferenceLine
            x={meanC}
            stroke="var(--color-mean)"
            strokeDasharray="6 3"
            strokeWidth={2}
          />

          <ReferenceLine
            x={medianC}
            stroke="var(--color-median)"
            strokeDasharray="6 3"
            strokeWidth={2}
          />

          <ReferenceLine
            x={compromiseC}
            stroke="var(--color-compromise)"
            strokeDasharray="6 3"
            strokeWidth={2}
          />

          <Scatter
            data={chartData}
            fill="var(--color-centroid)"
            fillOpacity={0.7}
            isAnimationActive={!prefersReducedMotion}
          />
        </ScatterChart>
      </ChartContainer>

      <div className="flex gap-x-5 gap-y-1 text-xs mt-2 justify-center flex-wrap" aria-hidden="true">
        <div className="flex items-center gap-1.5">
          <div className="w-2.5 h-2.5 rounded-full opacity-70" style={{ backgroundColor: "hsl(var(--primary))" }} />
          <span>{tCommon("centroidChart.centroidValue")}</span>
        </div>
        <div className="flex items-center gap-1.5">
          <div className="h-0.5 w-3" style={{ borderTop: "2px dashed hsl(var(--chart-mean))" }} />
          <span>{tCommon("centroidChart.meanLine")} ({meanC.toFixed(1)})</span>
        </div>
        <div className="flex items-center gap-1.5">
          <div className="h-0.5 w-3" style={{ borderTop: "2px dashed hsl(var(--chart-median))" }} />
          <span>{tCommon("centroidChart.medianLine")} ({medianC.toFixed(1)})</span>
        </div>
        <div className="flex items-center gap-1.5">
          <div className="h-0.5 w-3 border-t-2 border-dashed border-foreground" />
          <span>{tCommon("centroidChart.compromiseLine")} ({compromiseC.toFixed(1)})</span>
        </div>
      </div>
    </figure>
  );
}
