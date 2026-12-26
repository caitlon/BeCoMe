import { useEffect, useMemo, useRef } from "react";
import { useForm, UseFormReturn } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslation } from "react-i18next";
import { z } from "zod";

import { useNumberReader } from "@/components/forms/useNumberReader";
import { Translate } from "@/lib/errorMessages";
import type { NumberFault, NumberReading } from "@/lib/readNumber";
import { Opinion, ProjectWithRole } from "@/types/api";

// Mirrors max_length on the position field in api/schemas/opinion.py.
const POSITION_MAX_LENGTH = 255;

export const ESTIMATE_FIELDS = ["lower", "peak", "upper"] as const;
export type EstimateField = (typeof ESTIMATE_FIELDS)[number];
const FIELDS = ["position", ...ESTIMATE_FIELDS] as const;

const FAULT_TEXTS: Record<NumberFault, string> = {
  empty: "create.validation.numberRequired",
  notANumber: "detail.notANumber",
  maybeThousands: "detail.maybeThousands",
};

const buildOpinionSchema = (
  t: Translate,
  scaleMin: number,
  scaleMax: number,
  read: (text: string) => NumberReading,
) =>
  z
    .object({
      position: z
        .string()
        .trim()
        .min(1, t("detail.hintPositionRequired"))
        .max(POSITION_MAX_LENGTH, t("detail.hintPositionTooLong", { max: POSITION_MAX_LENGTH })),
      lower: z.string().trim(),
      peak: z.string().trim(),
      upper: z.string().trim(),
    })
    // The three stay strings until every rule has run: a rule between two numbers is then judged
    // while the third field is still empty.
    .superRefine((data, ctx) => {
      const fault = (path: EstimateField, message: string) =>
        ctx.addIssue({ code: "custom", path: [path], message });

      // NaN where a field holds no number: it is then neither off the scale nor out of order.
      const numbers: Record<EstimateField, number> = { lower: NaN, peak: NaN, upper: NaN };
      for (const name of ESTIMATE_FIELDS) {
        const reading = read(data[name]);
        numbers[name] = reading.value;
        if (reading.fault) fault(name, t(FAULT_TEXTS[reading.fault]));
      }

      const { lower, peak, upper } = numbers;
      const isOffScale = (value: number) => value < scaleMin || value > scaleMax;
      // Nothing is said of the order against a peak off the scale: no bound could be put right.
      if (!isOffScale(peak)) {
        // Without the peak's number: a text that changes with it would be read out at every digit.
        if (lower > peak) fault("lower", t("detail.lowerAbovePeak"));
        if (peak > upper) fault("upper", t("detail.upperBelowPeak"));
      }
      // After the order: a field shows the first of its faults.
      const offScale = t("toast.scaleRange", { min: scaleMin, max: scaleMax });
      for (const name of ESTIMATE_FIELDS) {
        if (isOffScale(numbers[name])) fault(name, offScale);
      }
    })
    .transform(({ position, lower, peak, upper }) => ({
      position,
      lower: read(lower).value,
      peak: read(peak).value,
      upper: read(upper).value,
    }));

type OpinionSchema = ReturnType<typeof buildOpinionSchema>;

type OpinionFormInput = z.input<OpinionSchema>;
export type OpinionFormOutput = z.output<OpinionSchema>;
export type OpinionFormReturn = UseFormReturn<OpinionFormInput, unknown, OpinionFormOutput>;

const toFormValues = (opinion: Opinion | undefined): OpinionFormInput => ({
  position: opinion?.position ?? "",
  lower: opinion ? String(opinion.lower_bound) : "",
  peak: opinion ? String(opinion.peak) : "",
  upper: opinion ? String(opinion.upper_bound) : "",
});

/**
 * Form state for the opinion editor. Lives in the page container because the
 * desktop grid and the mobile tabs are separate subtrees: crossing the layout
 * breakpoint remounts the form component, and keeping the state here preserves
 * in-progress edits across that swap.
 */
export function useOpinionForm(
  project: ProjectWithRole | null,
  myOpinion: Opinion | undefined
): OpinionFormReturn {
  const { t } = useTranslation("projects");
  const read = useNumberReader();

  const schema = useMemo(
    () => buildOpinionSchema(t, project?.scale_min ?? 0, project?.scale_max ?? 0, read),
    [t, project?.scale_min, project?.scale_max, read]
  );

  const form = useForm<OpinionFormInput, unknown, OpinionFormOutput>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    shouldFocusError: false,
    defaultValues: toFormValues(myOpinion),
  });

  const { reset, trigger, getFieldState, getValues } = form;
  useEffect(() => {
    reset(toFormValues(myOpinion));
    // Primitive deps: opinions are re-fetched as new objects with equal values,
    // and resetting on identity change would clobber in-progress edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reset, myOpinion?.position, myOpinion?.lower_bound, myOpinion?.peak, myOpinion?.upper_bound]);

  // The same text may be a number in one language and not in the other.
  const judgedBy = useRef(read);
  const hasScale = project !== null;
  useEffect(() => {
    if (judgedBy.current === read) return;
    judgedBy.current = read;
    // Every number is off the scale of a project that has not come yet.
    if (!hasScale) return;
    const stale = FIELDS.filter(
      (name) => getFieldState(name).error || (name !== "position" && getValues(name)),
    );
    if (stale.length) void trigger(stale);
  }, [read, hasScale, trigger, getFieldState, getValues]);

  return form;
}
