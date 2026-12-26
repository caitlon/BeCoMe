import { useState } from "react";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { PenLine } from "lucide-react";
import { useMotionLoaded } from "@/components/Motion";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { scaleToX, trianglePoints, type TriangleScale } from "@/components/project/triangle-geometry";
import { fadeInUpAfter } from "@/lib/motion";
import { StepHeader } from "./StepHeader";

const SCALE: TriangleScale = { scaleMin: 0, scaleMax: 100, x0: 20, width: 260 };

const parseOrFallback = (value: string, fallback: number) => {
  const parsed = Number.parseFloat(value);
  return Number.isNaN(parsed) ? fallback : parsed;
};

export function StepEnterOpinion() {
  const { t } = useTranslation("onboarding");
  const [lower, setLower] = useState("30");
  const [peak, setPeak] = useState("50");
  const [upper, setUpper] = useState("70");

  // Fallback values form a valid triangle (0, 50, 100) when inputs are empty or not numeric
  const lowerNum = parseOrFallback(lower, 0);
  const peakNum = parseOrFallback(peak, 50);
  const upperNum = parseOrFallback(upper, 100);

  const isValid = lowerNum <= peakNum && peakNum <= upperNum;

  const lowerX = scaleToX(lowerNum, SCALE);
  const peakX = scaleToX(peakNum, SCALE);
  const upperX = scaleToX(upperNum, SCALE);

  const points = trianglePoints(lowerNum, peakNum, upperNum, 100, 25, SCALE);
  // As it is when the step opens: the preview is not drawn anew when the animations come.
  const [canMove] = useState(useMotionLoaded());

  const fields = [
    { name: "lower", value: lower, onChange: setLower },
    { name: "peak", value: peak, onChange: setPeak },
    { name: "upper", value: upper, onChange: setUpper },
  ];

  return (
    <div className="flex flex-col items-center px-6 py-8">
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

            <div className="grid grid-cols-3 gap-4">
              {fields.map(({ name, value, onChange }) => (
                <div key={name}>
                  <Label htmlFor={`${name}-input`} className="text-xs">
                    {t(`steps.enterOpinion.fields.${name}`)}
                  </Label>
                  <Input
                    id={`${name}-input`}
                    type="number"
                    value={value}
                    onChange={(e) => onChange(e.target.value)}
                    className="mt-1 font-mono"
                    min={SCALE.scaleMin}
                    max={SCALE.scaleMax}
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
              <svg
                viewBox="0 0 300 130"
                className="w-full"
                aria-labelledby="triangle-preview-title"
              >
                <title id="triangle-preview-title">
                  {t("steps.enterOpinion.previewTitle")}
                </title>
                {/* Axes */}
                <line
                  x1="20"
                  y1="100"
                  x2="280"
                  y2="100"
                  stroke="currentColor"
                  strokeOpacity="0.2"
                />
                <line
                  x1="20"
                  y1="100"
                  x2="20"
                  y2="20"
                  stroke="currentColor"
                  strokeOpacity="0.2"
                />

                {/* Y axis label */}
                <text
                  x="10"
                  y="60"
                  className="fill-muted-foreground"
                  fontSize="8"
                  textAnchor="middle"
                  transform="rotate(-90, 10, 60)"
                >
                  {t("steps.enterOpinion.yAxisLabel")}
                </text>

                {/* X axis label */}
                <text
                  x="150"
                  y="126"
                  className="fill-muted-foreground"
                  fontSize="8"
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
                      strokeWidth="2"
                    />

                    {/* Peak marker */}
                    <motion.circle
                      cx={peakX}
                      cy={25}
                      r="4"
                      fill="hsl(var(--primary))"
                      initial={{ scale: 0 }}
                      animate={{ scale: 1 }}
                      transition={{ delay: 0.2 }}
                    />

                    {/* Base markers: where the triangle sits on the axis */}
                    <motion.circle
                      cx={lowerX}
                      cy={100}
                      r="4"
                      fill="hsl(var(--primary))"
                      initial={{ scale: 0 }}
                      animate={{ scale: 1 }}
                      transition={{ delay: 0.2 }}
                    />
                    <motion.circle
                      cx={upperX}
                      cy={100}
                      r="4"
                      fill="hsl(var(--primary))"
                      initial={{ scale: 0 }}
                      animate={{ scale: 1 }}
                      transition={{ delay: 0.2 }}
                    />

                    {/* Value labels */}
                    <text
                      x={lowerX}
                      y="113"
                      className="fill-foreground"
                      fontSize="9"
                      fontWeight="bold"
                      textAnchor="middle"
                    >
                      {lowerNum}
                    </text>
                    <text
                      x={peakX}
                      y="18"
                      className="fill-primary"
                      fontSize="9"
                      fontWeight="bold"
                      textAnchor="middle"
                    >
                      {peakNum}
                    </text>
                    <text
                      x={upperX}
                      y="113"
                      className="fill-foreground"
                      fontSize="9"
                      fontWeight="bold"
                      textAnchor="middle"
                    >
                      {upperNum}
                    </text>
                  </>
                )}

                {!isValid && (
                  <text
                    x="150"
                    y="60"
                    className="fill-current text-destructive"
                    fontSize="12"
                    textAnchor="middle"
                  >
                    {t("steps.enterOpinion.preview")}
                  </text>
                )}
              </svg>
            </div>
          </CardContent>
        </Card>
      </motion.div>
    </div>
  );
}
