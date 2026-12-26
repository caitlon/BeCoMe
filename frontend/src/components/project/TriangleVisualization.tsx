import { useId } from "react";
import { useTranslation } from "react-i18next";
import { ProjectWithRole, Opinion, CalculationResult, FuzzyNumber } from "@/types/api";
import { AxisLabel } from "@/components/visualizations/AxisLabel";
import { LABEL_ROW, MEASURE_STROKES, placeMeasureLabels } from "@/components/visualizations/measure-labels";
import { MeasureLines } from "@/components/visualizations/MeasureLines";
import { useElementWidth } from "@/hooks/use-element-width";
import { resultChartScale, scaleToX, trianglePoints } from "./triangle-geometry";

interface TriangleVisualizationProps {
  result: CalculationResult;
  project: ProjectWithRole;
  showIndividual: boolean;
  opinions: Opinion[];
}

export const TriangleVisualization = ({
  result,
  project,
  showIndividual,
  opinions,
}: TriangleVisualizationProps) => {
  const { t: tCommon } = useTranslation();
  const titleId = useId();
  const descId = useId();
  const [ref, width] = useElementWidth<HTMLDivElement>(400);

  const scale = resultChartScale(project, width);
  const numbers = { mean: result.arithmetic_mean, median: result.median, best: result.best_compromise };
  const mark = (name: string, number: FuzzyNumber) => ({
    x: scaleToX(number.peak, scale),
    text: `${name} ${number.centroid.toFixed(2)}`,
  });
  const marks = {
    mean: mark(tCommon("fuzzy.mean"), numbers.mean),
    median: mark(tCommon("fuzzy.median"), numbers.median),
    best: mark(tCommon("fuzzy.best"), numbers.best),
  };
  const { labels, rows } = placeMeasureLabels(marks, width);

  // A little lower than the best compromise, so that the three stay apart when they coincide
  const peakY = { best: rows * LABEL_ROW + 8, mean: rows * LABEL_ROW + 18, median: rows * LABEL_ROW + 18 };
  const baseY = peakY.best + Math.max(110, Math.min(width / 3, 220));
  const height = baseY + 20;
  const centroidX = scaleToX(result.best_compromise.centroid, scale);

  const describe = (name: string, number: FuzzyNumber) =>
    `${name}: ${tCommon("fuzzy.lower")} ${number.lower.toFixed(2)}, ${tCommon("fuzzy.peak")} ${number.peak.toFixed(2)}, ` +
    `${tCommon("fuzzy.upper")} ${number.upper.toFixed(2)}, ${tCommon("fuzzy.centroid")} ${number.centroid.toFixed(2)}.`;

  return (
    <div ref={ref}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
        role="img"
        aria-labelledby={titleId}
        aria-describedby={descId}
      >
        <title id={titleId}>{tCommon("a11y.resultsChartDesc")}</title>
        <desc id={descId}>
          {[
            describe(tCommon("fuzzy.mean"), numbers.mean),
            describe(tCommon("fuzzy.median"), numbers.median),
            describe(tCommon("fuzzy.best"), numbers.best),
          ].join(" ")}
        </desc>
        <line x1={scale.x0} y1={baseY} x2={scale.x0 + scale.width} y2={baseY} stroke="hsl(var(--input))" />
        <line x1={scale.x0} y1={baseY} x2={scale.x0} y2={peakY.best} stroke="hsl(var(--input))" />
        <AxisLabel x={scale.x0} y={baseY + 16} width={width} text={String(project.scale_min)} />
        <AxisLabel
          x={scale.x0 + scale.width}
          y={baseY + 16}
          width={width}
          text={`${project.scale_max}${project.scale_unit ? ` ${project.scale_unit}` : ""}`}
        />

        {showIndividual &&
          opinions.map((op) => (
            <polygon
              key={op.id}
              data-testid="opinion-triangle"
              points={trianglePoints(op.lower_bound, op.peak, op.upper_bound, baseY, peakY.best + 28, scale)}
              fill="hsl(var(--muted-foreground))"
              fillOpacity="0.05"
              stroke="hsl(var(--muted-foreground))"
              strokeOpacity="0.7"
              strokeWidth="1"
            />
          ))}

        {(["mean", "median", "best"] as const).map((measure) => (
          <polygon
            key={measure}
            data-testid={`${measure}-triangle`}
            points={trianglePoints(
              numbers[measure].lower,
              numbers[measure].peak,
              numbers[measure].upper,
              baseY,
              peakY[measure],
              scale,
            )}
            {...MEASURE_STROKES[measure]}
            fill={MEASURE_STROKES[measure].stroke}
            fillOpacity="0.1"
          />
        ))}

        <line
          x1={centroidX}
          y1={baseY}
          x2={centroidX}
          y2={baseY - 40}
          stroke="currentColor"
          strokeWidth="1"
          strokeDasharray="2,2"
        />
        <circle cx={centroidX} cy={baseY - 45} r="3" fill="currentColor" />
        <MeasureLines marks={marks} labels={labels} bottom={peakY} />
      </svg>
    </div>
  );
};
