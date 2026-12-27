import { LABEL_ROW, LABEL_SIZE, MEASURES, MEASURE_STROKES, type Measure, type MeasureMark, type PlacedLabel } from "./measure-labels";

interface MeasureLinesProps {
  readonly marks: Record<Measure, MeasureMark>;
  readonly labels: Record<Measure, PlacedLabel>;
  /** Where each line ends below. */
  readonly bottom: Record<Measure, number>;
}

/** The three lines, each from the row of its name down, and the names. A line begins under a centred name. */
export function MeasureLines({ marks, labels, bottom }: MeasureLinesProps) {
  return (
    <>
      {MEASURES.map((measure) => (
        <line
          key={measure}
          data-testid={`${measure}-line`}
          x1={marks[measure].x}
          x2={marks[measure].x}
          y1={labels[measure].row * LABEL_ROW + (labels[measure].anchor === "middle" ? LABEL_SIZE + 4 : 2)}
          y2={bottom[measure]}
          {...MEASURE_STROKES[measure]}
        />
      ))}
      {MEASURES.map((measure) => (
        <text
          key={measure}
          data-testid={`${measure}-label`}
          x={labels[measure].x}
          y={labels[measure].row * LABEL_ROW + LABEL_SIZE}
          textAnchor={labels[measure].anchor}
          fontSize={LABEL_SIZE}
          paintOrder="stroke"
          strokeWidth="4"
          strokeLinejoin="round"
          className={measure === "best" ? "fill-foreground stroke-card font-medium" : "fill-foreground stroke-card"}
        >
          {marks[measure].text}
        </text>
      ))}
    </>
  );
}
