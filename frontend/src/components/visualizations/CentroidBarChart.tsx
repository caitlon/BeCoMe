import { Fragment, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { getNiceTickValues } from "recharts";
import { useElementWidth } from "@/hooks/use-element-width";
import { fullName } from "@/lib/names";
import type { Opinion, CalculationResult } from "@/types/api";
import { AxisLabel } from "./AxisLabel";
import { LABEL_ROW, placeMeasureLabels } from "./measure-labels";
import { MeasureLines } from "./MeasureLines";

const INSET = 20;
const PLOT_HEIGHT = 44;
/** The dot is smaller than the button around it, which a finger can still hit. */
const TARGET = 24;
const DETAILS_WIDTH = 360;

interface CentroidBarChartProps {
  readonly opinions: Opinion[];
  readonly result: CalculationResult;
  readonly scaleMin: number;
  readonly scaleMax: number;
  readonly scaleUnit?: string;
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

interface OpinionDotsProps {
  readonly opinions: Opinion[];
  readonly label: string;
  readonly toX: (value: number) => number;
  readonly y: number;
  readonly width: number;
}

/**
 * The opinions as one stop of the Tab key. The arrow keys go from dot to dot, and each says its own values.
 *
 * The details lie inside the item of their dot, so the pointer can move onto them without closing them.
 */
function OpinionDots({ opinions, label, toX, y, width }: OpinionDotsProps) {
  const { t } = useTranslation();
  const [stop, setStop] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const list = useRef<HTMLUListElement>(null);

  const open = hovered ?? focused;
  useEffect(() => {
    if (!open) return;
    // Before the layers of the page: the first press closes the details and nothing else
    const close = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      setHovered(null);
      setFocused(null);
    };
    document.addEventListener("keydown", close, true);
    return () => document.removeEventListener("keydown", close, true);
  }, [open]);

  const last = opinions.length - 1;
  // By its opinion and not by its place: new answers move the dots while one of them has the focus
  const current = Math.max(0, opinions.findIndex((opinion) => opinion.id === stop));
  const move = (event: KeyboardEvent) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const next = {
      ArrowRight: Math.min(current + 1, last),
      ArrowUp: Math.min(current + 1, last),
      ArrowLeft: Math.max(current - 1, 0),
      ArrowDown: Math.max(current - 1, 0),
      Home: 0,
      End: last,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    list.current?.querySelectorAll("button")[next]?.focus();
  };

  const detailsWidth = Math.min(DETAILS_WIDTH, width);
  return (
    <ul ref={list} aria-label={label}>
      {opinions.map((opinion, index) => {
        const name = fullName(opinion.user_first_name, opinion.user_last_name);
        const values = [
          `${t("estimate.lower")}: ${opinion.lower_bound.toFixed(2)}`,
          `${t("estimate.peak")}: ${opinion.peak.toFixed(2)}`,
          `${t("estimate.upper")}: ${opinion.upper_bound.toFixed(2)}`,
        ];
        const centroid = `${t("centroidChart.centroidValue")}: ${opinion.centroid.toFixed(2)}`;
        const left = toX(opinion.centroid) - TARGET / 2;
        const detailsLeft = Math.max(0, Math.min(left + TARGET / 2 - detailsWidth / 2, width - detailsWidth));
        return (
          <li
            key={opinion.id}
            className="absolute hover:z-10 focus-within:z-10"
            style={{ left, top: y - TARGET / 2, width: TARGET, height: TARGET }}
            onMouseEnter={() => setHovered(opinion.id)}
            onMouseLeave={() => setHovered(null)}
          >
            <button
              type="button"
              tabIndex={index === current ? 0 : -1}
              className="flex size-full items-center justify-center rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => setFocused(opinion.id)}
              onFocus={() => {
                setStop(opinion.id);
                setFocused(opinion.id);
                setHovered(null);
              }}
              onBlur={() => setFocused(null)}
              onKeyDown={move}
            >
              {/* Text and not aria-label: the error tracker copies that attribute of a clicked element */}
              <span className="sr-only">{[name, opinion.position, centroid, ...values].filter(Boolean).join(", ")}</span>
              <span className="solid-mark size-2.5 rounded-full bg-primary/70" />
            </button>
            {open === opinion.id && (
              <div
                data-testid="opinion-details"
                aria-hidden="true"
                className="absolute bottom-full pb-1"
                style={{ left: detailsLeft - left, width: detailsWidth }}
                onMouseDown={(event) => event.preventDefault()}
              >
                <div className="rounded-lg border bg-background px-3 py-2 text-xs shadow-xl wrap-anywhere">
                  <div className="font-medium">{name}</div>
                  {opinion.position && <div className="text-muted-foreground">{opinion.position}</div>}
                  <div className="mt-1.5 space-y-0.5 font-mono">
                    <div>
                      {values.map((value, position) => (
                        <Fragment key={value}>
                          {position > 0 && " | "}
                          <span className="whitespace-nowrap">{value}</span>
                        </Fragment>
                      ))}
                    </div>
                    <div className="font-medium">{centroid}</div>
                  </div>
                </div>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function CentroidBarChart({
  opinions,
  result,
  scaleMin,
  scaleMax,
  scaleUnit,
}: CentroidBarChartProps) {
  const { t } = useTranslation();
  const { t: tProjects } = useTranslation("projects");
  const [ref, width] = useElementWidth<HTMLDivElement>(400);

  const sorted = [...opinions].sort((a, b) => a.centroid - b.centroid);
  const centroids = sorted.map((opinion) => Number.parseFloat(opinion.centroid.toFixed(2)));
  const ticks = axisTicks(centroids, scaleMin, scaleMax);
  const [start, end] = [ticks[0], ticks[ticks.length - 1]];
  const toX = (value: number) => INSET + ((value - start) / (end - start)) * (width - 2 * INSET);

  const mean = result.arithmetic_mean.centroid.toFixed(2);
  const median = result.median.centroid.toFixed(2);
  const compromise = result.best_compromise.centroid.toFixed(2);
  const marks = {
    mean: { x: toX(result.arithmetic_mean.centroid), text: `${t("fuzzy.mean")} ${mean}` },
    median: { x: toX(result.median.centroid), text: `${t("fuzzy.median")} ${median}` },
    best: { x: toX(result.best_compromise.centroid), text: `${t("fuzzy.best")} ${compromise}` },
  };
  const { labels, rows } = placeMeasureLabels(marks, width);
  const axisY = rows * LABEL_ROW + 4 + PLOT_HEIGHT;
  const height = axisY + (scaleUnit ? 36 : 20);

  return (
    <figure aria-label={t("a11y.centroidChartDesc")}>
      <p className="sr-only">
        {t("centroidChart.srSummary", {
          count: sorted.length,
          min: centroids[0],
          max: centroids[centroids.length - 1],
          mean,
          median,
          compromise,
        })}
      </p>
      <div ref={ref} className="relative">
        <svg viewBox={`0 0 ${width} ${height}`} className="w-full" aria-hidden="true">
          <line x1={INSET} x2={width - INSET} y1={axisY} y2={axisY} stroke="hsl(var(--muted-foreground))" />
          {ticks.map((tick) => (
            <AxisLabel key={tick} x={toX(tick)} y={axisY + 16} width={width} text={String(tick)} />
          ))}
          {scaleUnit && (
            <text x={width} y={axisY + 31} fontSize="12" textAnchor="end" className="fill-muted-foreground">
              {scaleUnit}
            </text>
          )}
          <MeasureLines marks={marks} labels={labels} bottom={{ mean: axisY, median: axisY, best: axisY }} />
        </svg>
        <OpinionDots
          opinions={sorted}
          label={tProjects("detail.experts")}
          toX={toX}
          y={axisY - PLOT_HEIGHT / 2}
          width={width}
        />
      </div>
      <div className="flex items-center justify-center gap-1.5 text-xs mt-2" aria-hidden="true">
        <div className="solid-mark w-2.5 h-2.5 rounded-full bg-primary/70" />
        <span>{t("centroidChart.centroidValue")}</span>
      </div>
    </figure>
  );
}
