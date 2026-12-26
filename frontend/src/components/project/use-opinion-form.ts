import { useEffect, useMemo, useState } from "react";
import { useForm, UseFormReturn } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslation } from "react-i18next";
import { z } from "zod";

import { Translate } from "@/lib/errorMessages";
import { Opinion, ProjectWithRole } from "@/types/api";

// Mirrors max_length on the position field in api/schemas/opinion.py.
const POSITION_MAX_LENGTH = 255;

export const ESTIMATE_FIELDS = ["lower", "peak", "upper"] as const;
export type EstimateField = (typeof ESTIMATE_FIELDS)[number];

/**
 * The number fields on the page. Only they know that what is typed in one is no number, such as
 * "-" or "1e": its value is then empty.
 */
type EstimateInputs = Map<EstimateField, HTMLInputElement | null>;

const buildOpinionSchema = (
  t: Translate,
  scaleMin: number,
  scaleMax: number,
  inputs: EstimateInputs,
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

      const numbers: Partial<Record<EstimateField, number>> = {};
      for (const name of ESTIMATE_FIELDS) {
        const value = Number(data[name]);
        if (inputs.get(name)?.validity?.badInput || !Number.isFinite(value)) {
          fault(name, t("detail.notANumber"));
        } else if (!data[name]) {
          fault(name, t("create.validation.numberRequired"));
        } else {
          numbers[name] = value;
        }
      }

      const { lower, peak, upper } = numbers;
      const offScale = t("toast.scaleRange", { min: scaleMin, max: scaleMax });
      if (peak !== undefined && (peak < scaleMin || peak > scaleMax)) {
        // Nothing is said of the order against it: no bound could be put right.
        fault("peak", offScale);
      } else if (peak !== undefined) {
        if (lower !== undefined && lower > peak) {
          fault("lower", t("detail.lowerAbovePeak", { peak }));
        }
        if (upper !== undefined && upper < peak) {
          fault("upper", t("detail.upperBelowPeak", { peak }));
        }
      }
      if (lower !== undefined && lower < scaleMin) fault("lower", offScale);
      if (upper !== undefined && upper > scaleMax) fault("upper", offScale);
    })
    .transform(({ position, lower, peak, upper }) => ({
      position,
      lower: Number(lower),
      peak: Number(peak),
      upper: Number(upper),
    }));

type OpinionSchema = ReturnType<typeof buildOpinionSchema>;

type OpinionFormInput = z.input<OpinionSchema>;
export type OpinionFormOutput = z.output<OpinionSchema>;
export type OpinionFormReturn = UseFormReturn<OpinionFormInput, unknown, OpinionFormOutput> & {
  /** The form puts its number fields here as it draws them. */
  readonly estimates: EstimateInputs;
};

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
  // A registry that renders nothing: kept in state only so that it outlives the form's remounts.
  const [estimates] = useState<EstimateInputs>(() => new Map());

  const schema = useMemo(
    () => buildOpinionSchema(t, project?.scale_min ?? 0, project?.scale_max ?? 0, estimates),
    [t, project?.scale_min, project?.scale_max, estimates]
  );

  const form = useForm<OpinionFormInput, unknown, OpinionFormOutput>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    shouldFocusError: false,
    defaultValues: toFormValues(myOpinion),
  });

  const { reset } = form;
  useEffect(() => {
    const values = toFormValues(myOpinion);
    reset(values);
    // React leaves a field alone whose value does not change, and with it a "-" that is typed in.
    for (const name of ESTIMATE_FIELDS) {
      const input = estimates.get(name);
      if (input && !values[name]) input.value = "";
    }
    // Primitive deps: opinions are re-fetched as new objects with equal values,
    // and resetting on identity change would clobber in-progress edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    reset,
    estimates,
    myOpinion?.position,
    myOpinion?.lower_bound,
    myOpinion?.peak,
    myOpinion?.upper_bound,
  ]);

  return Object.assign(form, { estimates });
}
