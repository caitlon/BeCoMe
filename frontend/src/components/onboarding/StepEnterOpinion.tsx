import { useId, useState } from "react";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { PenLine } from "lucide-react";
import { FieldMessage } from "@/components/forms/FieldMessage";
import { FieldIcon } from "@/components/forms/FormField";
import { NumberField } from "@/components/forms/NumberField";
import { NUMBER_FAULT_TEXTS } from "@/components/forms/numberFaultTexts";
import { useNumberReader } from "@/components/forms/useNumberReader";
import { useMotionLoaded } from "@/components/Motion";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { ESTIMATE_FIELDS, judgeEstimate, type EstimateField } from "@/components/project/estimate";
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
import type { NumberFault } from "@/lib/readNumber";
import { cn } from "@/lib/utils";
import { StepHeader } from "./StepHeader";

/** The scale of the preview, which the three fields share. */
const RANGE = { scaleMin: 0, scaleMax: 100 };

/** What is wrong with a field: its text is no number, or its number breaks the rule under the fields. */
type Faults = Partial<Record<EstimateField, NumberFault | "rule">>;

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
  const { t: tCommon } = useTranslation();
  const [texts, setTexts] = useState({ lower: "30", peak: "50", upper: "70" });
  // The faults on the page. One is told only when a field is left, never at a keystroke: "100" is
  // not wrong at its first digit.
  const [told, setTold] = useState<Faults>({});
  const id = useId();
  const ruleId = `${id}-rule`;
  const questionId = `${id}-question`;

  const read = useNumberReader();
  const judge = (typed: typeof texts) => {
    const numbers = { lower: Number.NaN, peak: Number.NaN, upper: Number.NaN };
    const faults: Faults = {};
    for (const name of ESTIMATE_FIELDS) {
      const { value, fault } = read(typed[name]);
      numbers[name] = value;
      // An emptied field is no fault here: it is not marked and says nothing.
      if (fault !== "empty") faults[name] = fault;
    }
    const broken = judgeEstimate(numbers, RANGE.scaleMin, RANGE.scaleMax);
    for (const name of ESTIMATE_FIELDS) if (broken[name]) faults[name] = "rule";
    return { numbers, faults };
  };

  const { numbers, faults } = judge(texts);
  const { lower: lowerNum, peak: peakNum, upper: upperNum } = numbers;
  const isWrong = ESTIMATE_FIELDS.some((name) => faults[name]);
  const isDrawn = !isWrong && Object.values(numbers).every(Number.isFinite);

  // The same text may be a number in one language and not in the other.
  const [judgedBy, setJudgedBy] = useState(() => read);
  if (judgedBy !== read) {
    setJudgedBy(() => read);
    setTold(faults);
  }

  const isTold = (fault: NumberFault | "rule") => ESTIMATE_FIELDS.some((name) => told[name] === fault);
  // One message for each different text, however many fields it is about.
  const unreadShown = (["notANumber", "maybeThousands"] as const).filter(isTold);
  const rule = t("steps.enterOpinion.rule");

  const change = (name: EstimateField, text: string) => {
    const next = { ...texts, [name]: text };
    const now = judge(next).faults;
    setTexts(next);
    // A fault that has become another one waits until the field is left, as a new one does.
    const kept: Faults = {};
    for (const field of ESTIMATE_FIELDS) if (told[field] === now[field]) kept[field] = told[field];
    setTold(kept);
  };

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
            <fieldset aria-describedby={questionId}>
            <legend className="text-sm font-medium mb-2">{t("steps.enterOpinion.tryIt")}</legend>
            <p id={questionId} className="text-xs text-muted-foreground mb-2">
              {tCommon("estimate.question")}
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-2">
              {ESTIMATE_FIELDS.map((name) => {
                const fault = told[name];
                return (
                  <div key={name}>
                    <Label htmlFor={`${name}-input`} className="text-xs">
                      {tCommon(`estimate.${name}`)}
                    </Label>
                    <div className="relative mt-1">
                      <NumberField
                        id={`${name}-input`}
                        mayBeNegative={false}
                        value={texts[name]}
                        onChange={(e) => change(name, e.target.value)}
                        onBlur={() => setTold(faults)}
                        className={cn("font-mono", fault && "border-destructive pr-8")}
                        aria-invalid={!!fault}
                        aria-describedby={[fault && fault !== "rule" && `${id}-${fault}`, ruleId].filter(Boolean).join(" ")}
                      />
                      {fault && <FieldIcon className="right-2" />}
                    </div>
                  </div>
                );
              })}
            </div>

            {unreadShown.length > 0 && (
              <div className="mt-2 space-y-1">
                {unreadShown.map((fault) => (
                  <FieldMessage
                    key={fault}
                    id={`${id}-${fault}`}
                    error={{ message: t(NUMBER_FAULT_TEXTS[fault]) }}
                  />
                ))}
              </div>
            )}
            {isTold("rule") ? (
              <FieldMessage id={ruleId} error={{ message: rule }} />
            ) : (
              <p id={ruleId} className="text-xs text-muted-foreground italic">
                {rule}
              </p>
            )}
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

                  {isDrawn && (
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
                {!isDrawn && (
                  <p
                    className={cn(
                      "absolute inset-x-0 top-1/4 pl-6 text-center text-xs sm:text-base",
                      isWrong ? "text-destructive" : "text-muted-foreground",
                    )}
                  >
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
