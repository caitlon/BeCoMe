import { useId } from "react";
import { useTranslation } from "react-i18next";
import { ProjectWithRole, Opinion, CalculationResult } from "@/types/api";
import { AxisLabel } from "@/components/visualizations/AxisLabel";
import { LABEL_ROW, placeMeasureLabels } from "@/components/visualizations/measure-labels";
import { MeasureLines } from "@/components/visualizations/MeasureLines";
import { useElementWidth } from "@/hooks/use-element-width";
import { resultChartScale, scaleToX } from "./triangle-geometry";

interface OpinionLandscapeProps {
  result: CalculationResult;
  project: ProjectWithRole;
  opinions: Opinion[];
}

export const OpinionLandscape = ({ result, project, opinions }: OpinionLandscapeProps) => {
  const { t } = useTranslation("projects");
  const { t: tFuzzy } = useTranslation();
  const titleId = useId();
  const descId = useId();
  const [ref, width] = useElementWidth<HTMLDivElement>(400);

  const scale = resultChartScale(project, width);
  const mean = result.arithmetic_mean.centroid;
  const median = result.median.centroid;
  const best = result.best_compromise.centroid;
  const meanText = `${tFuzzy("fuzzy.mean")} ${mean.toFixed(2)}`;
  const medianText = `${tFuzzy("fuzzy.median")} ${median.toFixed(2)}`;
  const marks = {
    mean: { x: scaleToX(mean, scale), text: meanText },
    median: { x: scaleToX(median, scale), text: medianText },
    best: {
      x: scaleToX(best, scale),
      text: `${tFuzzy("fuzzy.best")} ${best.toFixed(2)} ± ${result.max_error.toFixed(2)}`,
    },
  };
  const { labels, rows } = placeMeasureLabels(marks, width);
  const axisY = rows * LABEL_ROW + 24;
  const height = axisY + 32;

  const centroids = opinions.map((op) => op.centroid);
  const spread = opinions.length > 0
    ? tFuzzy("landscapeChart.srSummary", {
        count: opinions.length,
        min: Math.min(...centroids).toFixed(2),
        max: Math.max(...centroids).toFixed(2),
        compromise: best.toFixed(2),
      })
    : tFuzzy("landscapeChart.srSummaryEmpty", {
        compromise: best.toFixed(2),
      });

  return (
    <div ref={ref}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
        role="img"
        aria-labelledby={titleId}
        aria-describedby={descId}
      >
        <title id={titleId}>{tFuzzy("a11y.landscapeChartDesc")}</title>
        <desc id={descId}>{`${spread} ${meanText}. ${medianText}.`}</desc>

        <line x1={scale.x0} y1={axisY} x2={scale.x0 + scale.width} y2={axisY} stroke="hsl(var(--input))" />
        <AxisLabel x={scale.x0} y={axisY + 28} width={width} text={String(project.scale_min)} />
        <AxisLabel x={scale.x0 + scale.width} y={axisY + 28} width={width} text={String(project.scale_max)} />

        {opinions.map((op) => (
          <circle
            key={op.id}
            data-testid="opinion-dot"
            cx={scaleToX(op.centroid, scale)}
            cy={axisY}
            r="4.5"
            fill="hsl(var(--muted-foreground))"
            fillOpacity="0.7"
          />
        ))}

        <MeasureLines
          marks={marks}
          labels={labels}
          bottom={{ mean: axisY + 10, median: axisY + 10, best: axisY + 14 }}
        />
        <circle data-testid="landscape-best-marker" cx={marks.best.x} cy={axisY} r="5" fill="hsl(var(--primary))" />
      </svg>

      <div className="flex items-center justify-center gap-1.5 text-xs mt-2">
        <div className="solid-mark w-2 h-2 rounded-full bg-muted-foreground/70" />
        <span>{t("detail.expert")}</span>
      </div>
    </div>
  );
};
