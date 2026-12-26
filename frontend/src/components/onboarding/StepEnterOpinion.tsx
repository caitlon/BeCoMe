import { useState } from "react";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { PenLine } from "lucide-react";
import { NumberField } from "@/components/forms/NumberField";
import { useNumberReader } from "@/components/forms/useNumberReader";
import { useMotionLoaded } from "@/components/Motion";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  centreWithin,
  numberWidth,
  placeFootLabels,
  scaleToX,
  trianglePoints,
  type TriangleScale,
} from "@/components/project/triangle-geometry";
import { useElementWidth } from "@/hooks/use-element-width";
import { fadeInUpAfter } from "@/lib/motion";
import { StepHeader } from "./StepHeader";

/** The scale of the preview, which the three fields share. */
const RANGE = { scaleMin: 0, scaleMax: 100 };

// The preview is drawn at its width in pixels, as the result charts are, so its letters keep
// their size. The least height holds the triangle and the two lines of text under its axis.
const MIN_HEIGHT = 120;
const NAME_SIZE = 11;
const VALUE_SIZE = 13;
const PEAK_Y = 24;
/** Where the name that runs up the axis ends: no number starts left of it. */
const NAME_EDGE = 18;

// Two longer numbers do not fit side by side in the drawing of a narrow screen.
const asDrawn = (value: number) => Math.round(value * 100) / 100;

export function StepEnterOpinion() {
  const { t } = useTranslation("onboarding");
  const [lower, setLower] = useState("30");
  const [peak, setPeak] = useState("50");
  const [upper, setUpper] = useState("70");

  const read = useNumberReader();
  // NaN for a text that is no number, and no triangle is drawn then.
  const numberOr = (text: string, ifEmpty: number) => {
    const { value, fault } = read(text);
    return fault === "empty" ? ifEmpty : value;
  };
  // Fallback values form a valid triangle (0, 50, 100) when inputs are empty
  const lowerNum = numberOr(lower, 0);
  const peakNum = numberOr(peak, 50);
  const upperNum = numberOr(upper, 100);

  const isValid =
    lowerNum >= RANGE.scaleMin &&
    lowerNum <= peakNum &&
    peakNum <= upperNum &&
    upperNum <= RANGE.scaleMax;

  const [previewRef, width] = useElementWidth<HTMLDivElement>(300);
  const height = Math.max(MIN_HEIGHT, Math.round((width * 13) / 30));
  const baseY = height - 38;
  const margin = Math.max(28, Math.round(width / 15));
  const scale: TriangleScale = { ...RANGE, x0: margin, width: width - 2 * margin };

  const lowerX = scaleToX(lowerNum, scale);
  const peakX = scaleToX(peakNum, scale);
  const upperX = scaleToX(upperNum, scale);

  const points = trianglePoints(lowerNum, peakNum, upperNum, baseY, PEAK_Y, scale);

  const bounds = [NAME_EDGE, width - 2] as const;
  const [lowerLabelX, upperLabelX] = placeFootLabels(
    [lowerX, upperX],
    [numberWidth(asDrawn(lowerNum), VALUE_SIZE), numberWidth(asDrawn(upperNum), VALUE_SIZE)],
    bounds,
    VALUE_SIZE / 2,
  );
  const peakLabelX = centreWithin(peakX, numberWidth(asDrawn(peakNum), VALUE_SIZE), bounds);
  const nameY = (16 + baseY) / 2;

  // As it is when the step opens: the preview is not drawn anew when the animations come.
  const [canMove] = useState(useMotionLoaded());

  const fields = [
    { name: "lower", value: lower, onChange: setLower },
    { name: "peak", value: peak, onChange: setPeak },
    { name: "upper", value: upper, onChange: setUpper },
  ];

  return (
    <div className="flex flex-col items-center px-6 py-8 low:py-2">
      <StepHeader
        icon={PenLine}
        titleKey="steps.enterOpinion.title"
        descriptionKey="steps.enterOpinion.description"
      />

      <motion.div
        {...fadeInUpAfter(0.2)}
        className="w-full max-w-lg"
      >
        <Card>
          <CardContent className="pt-6 space-y-6">
            <fieldset>
            <legend className="text-sm font-medium mb-2">{t("steps.enterOpinion.tryIt")}</legend>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              {fields.map(({ name, value, onChange }) => (
                <div key={name}>
                  <Label htmlFor={`${name}-input`} className="text-xs">
                    {t(`steps.enterOpinion.fields.${name}`)}
                  </Label>
                  <NumberField
                    id={`${name}-input`}
                    mayBeNegative={false}
                    value={value}
                    onChange={(e) => onChange(e.target.value)}
                    className="mt-1 font-mono"
                  />
                  <p className="text-xs text-muted-foreground mt-1">
                    {t(`steps.enterOpinion.fields.${name}Hint`)}
                  </p>
                </div>
              ))}
            </div>

            <p className="text-xs text-muted-foreground italic">
              {t("steps.enterOpinion.rule")}
            </p>
            </fieldset>

            {/* Triangle Preview */}
            <div className="bg-muted rounded-lg p-4">
              <div ref={previewRef} className="relative">
                <svg
                  viewBox={`0 0 ${width} ${height}`}
                  className="w-full"
                  aria-labelledby="triangle-preview-title"
                >
                  <title id="triangle-preview-title">
                    {t("steps.enterOpinion.previewTitle")}
                  </title>
                  {/* Axes */}
                  <line
                    x1={margin}
                    y1={baseY}
                    x2={width - margin}
                    y2={baseY}
                    stroke="currentColor"
                    strokeOpacity="0.2"
                  />
                  <line
                    x1={margin}
                    y1={baseY}
                    x2={margin}
                    y2="16"
                    stroke="currentColor"
                    strokeOpacity="0.2"
                  />

                  {/* Y axis label */}
                  <text
                    x="12"
                    y={nameY}
                    className="fill-muted-foreground"
                    fontSize={NAME_SIZE}
                    textAnchor="middle"
                    transform={`rotate(-90, 12, ${nameY})`}
                  >
                    {t("steps.enterOpinion.yAxisLabel")}
                  </text>

                  {/* X axis label */}
                  <text
                    x={width / 2}
                    y={height - 4}
                    className="fill-muted-foreground"
                    fontSize={NAME_SIZE}
                    textAnchor="middle"
                  >
                    {t("steps.enterOpinion.xAxisLabel")}
                  </text>

                  {isValid && (
                    <>
                      {/* Triangle */}
                      <motion.polygon
                        // An element that cannot move keeps its first shape, so each shape gets its own.
                        key={canMove ? undefined : points}
                        initial={canMove && { opacity: 0 }}
                        animate={{
                          opacity: 1,
                          points,
                        }}
                        transition={{ duration: 0.3 }}
                        fill="currentColor"
                        fillOpacity="0.1"
                        stroke="hsl(var(--primary))"
                        strokeWidth="2.5"
                      />

                      {/* Peak marker */}
                      <motion.circle
                        cx={peakX}
                        cy={PEAK_Y}
                        r="5"
                        fill="hsl(var(--primary))"
                        initial={{ scale: 0 }}
                        animate={{ scale: 1 }}
                        transition={{ delay: 0.2 }}
                      />

                      {/* Base markers: where the triangle sits on the axis */}
                      <motion.circle
                        cx={lowerX}
                        cy={baseY}
                        r="5"
                        fill="hsl(var(--primary))"
                        initial={{ scale: 0 }}
                        animate={{ scale: 1 }}
                        transition={{ delay: 0.2 }}
                      />
                      <motion.circle
                        cx={upperX}
                        cy={baseY}
                        r="5"
                        fill="hsl(var(--primary))"
                        initial={{ scale: 0 }}
                        animate={{ scale: 1 }}
                        transition={{ delay: 0.2 }}
                      />

                      {/* Value labels */}
                      <text
                        x={lowerLabelX}
                        y={height - 21}
                        className="fill-foreground"
                        fontSize={VALUE_SIZE}
                        fontWeight="bold"
                        textAnchor="middle"
                      >
                        {asDrawn(lowerNum)}
                      </text>
                      <text
                        x={peakLabelX}
                        y="15"
                        className="fill-primary"
                        fontSize={VALUE_SIZE}
                        fontWeight="bold"
                        textAnchor="middle"
                      >
                        {asDrawn(peakNum)}
                      </text>
                      <text
                        x={upperLabelX}
                        y={height - 21}
                        className="fill-foreground"
                        fontSize={VALUE_SIZE}
                        fontWeight="bold"
                        textAnchor="middle"
                      >
                        {asDrawn(upperNum)}
                      </text>
                    </>
                  )}
                </svg>
                {/* Not in the drawing: on a narrow screen the sentence needs more than one line. */}
                {!isValid && (
                  <p className="absolute inset-x-0 top-1/4 pl-6 text-center text-xs sm:text-base text-destructive">
                    {t("steps.enterOpinion.preview")}
                  </p>
                )}
              </div>
            </div>
          </CardContent>
        </Card>
      </motion.div>
    </div>
  );
}
