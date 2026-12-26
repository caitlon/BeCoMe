import { textWidth } from "./measure-labels";

interface AxisLabelProps {
  readonly x: number;
  readonly y: number;
  /** The width of the drawing the text has to stay in. */
  readonly width: number;
  readonly text: string;
}

/** A number under an axis, centred on its place unless that would push it over the edge of the drawing. */
export function AxisLabel({ x, y, width, text }: AxisLabelProps) {
  const half = textWidth(text) / 2;
  let place: { x: number; textAnchor: "start" | "middle" | "end" } = { x, textAnchor: "middle" };
  if (x - half < 0) place = { x: 0, textAnchor: "start" };
  else if (x + half > width) place = { x: width, textAnchor: "end" };
  return (
    <text {...place} y={y} fontSize="12" className="fill-muted-foreground" data-testid="axis-label">
      {text}
    </text>
  );
}
