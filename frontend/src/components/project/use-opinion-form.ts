import { useEffect, useMemo, useRef } from "react";
import { useForm, UseFormReturn } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslation } from "react-i18next";
import { z } from "zod";

import { NUMBER_FAULT_TEXTS } from "@/components/forms/numberFaultTexts";
import { useNumberReader } from "@/components/forms/useNumberReader";
import { Translate } from "@/lib/errorMessages";
import type { NumberReading } from "@/lib/readNumber";
import { Opinion, ProjectWithRole } from "@/types/api";
import { ESTIMATE_FIELDS, judgeEstimate, type EstimateField } from "./estimate";

// Mirrors max_length on the position field in api/schemas/opinion.py.
const POSITION_MAX_LENGTH = 255;

const FIELDS = ["position", ...ESTIMATE_FIELDS] as const;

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

      const numbers = { lower: Number.NaN, peak: Number.NaN, upper: Number.NaN };
      for (const name of ESTIMATE_FIELDS) {
        const reading = read(data[name]);
        numbers[name] = reading.value;
        if (reading.fault) fault(name, t(NUMBER_FAULT_TEXTS[reading.fault]));
      }

      const texts = {
        // Without the peak's number: a text that changes with it would be read out at every digit.
        abovePeak: t("detail.lowerAbovePeak"),
        belowPeak: t("detail.upperBelowPeak"),
        belowLower: t("detail.upperBelowLower"),
        offScale: t("toast.scaleRange", { min: scaleMin, max: scaleMax }),
      };
      const faults = judgeEstimate(numbers, scaleMin, scaleMax);
      for (const name of ESTIMATE_FIELDS) {
        const kind = faults[name];
        if (kind) fault(name, texts[kind]);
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
