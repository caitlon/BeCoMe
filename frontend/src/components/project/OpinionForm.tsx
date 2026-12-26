import { useEffect, useId } from "react";
import { Controller, useWatch } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { CircleAlert } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { FieldMessage } from "@/components/forms/FieldMessage";
import { Form } from "@/components/forms/Form";
import { FormField } from "@/components/forms/FormField";
import { FormProblem } from "@/components/forms/FormProblem";
import { SubmitButton } from "@/components/forms/SubmitButton";
import type { Refusal } from "@/components/forms/useRefusal";
import { cn } from "@/lib/utils";
import { ProjectWithRole, Opinion } from "@/types/api";
import {
  centreWithin,
  numberWidth,
  placeFootLabels,
  scaleToX,
  trianglePoints,
} from "./triangle-geometry";
import {
  ESTIMATE_FIELDS,
  type EstimateField,
  type OpinionFormOutput,
  type OpinionFormReturn,
} from "./use-opinion-form";

/**
 * The preview is a drawing of 200 units, a little under one pixel each on a screen of 320px:
 * letters of 11 keep 10px.
 */
const PREVIEW_BOUNDS = [0, 200] as const;
const PREVIEW_FONT = 11;

interface OpinionFormProps {
  form: OpinionFormReturn;
  project: ProjectWithRole;
  myOpinion?: Opinion;
  isSaving: boolean;
  /** The server's answer to a save. The page holds it: this form is mounted anew with the layout. */
  refusal: Refusal;
  onSubmit: (values: OpinionFormOutput) => Promise<void>;
  onDelete: () => void;
}

interface NumericFieldProps {
  form: OpinionFormReturn;
  name: EstimateField;
  label: string;
  fieldId: string;
  /** The line that gives the range of the scale, read after the error. */
  rangeId: string;
}

const NumericField = ({ form, name, label, fieldId, rangeId }: NumericFieldProps) => {
  const error = form.formState.errors[name];
  const errorId = `${fieldId}-error`;
  // A field may speak once it was left, after a submit, and while it speaks already.
  const maySpeak = (field: EstimateField) => {
    const { touchedFields, isSubmitted, errors } = form.formState;
    return Boolean(isSubmitted || touchedFields[field] || errors[field]);
  };
  // A field mounted anew, with the layout or the tab, is empty where it held no number, and its
  // message would then be about text that is gone.
  useEffect(() => {
    if (form.getFieldState(name).error) void form.trigger(name);
  }, [form, name]);

  return (
    <div className="space-y-2">
      <Label htmlFor={fieldId} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <div className="relative">
        <Controller
          control={form.control}
          name={name}
          render={({ field }) => (
            <Input
              id={fieldId}
              type="number"
              required
              // The padding also moves the spinner of the browser clear of the icon. It is tighter
              // than in a wide field: more would cut "1234.75" off in Firefox at 1024px.
              className={cn("font-mono", error && "border-destructive pr-8")}
              aria-invalid={!!error}
              aria-describedby={[error && errorId, rangeId].filter(Boolean).join(" ")}
              {...field}
              ref={(input) => {
                field.ref(input);
                form.estimates.set(name, input);
              }}
              onChange={(event) => {
                field.onChange(event);
                // A rule between two numbers stands at one field and is settled at another, so
                // every standing error is judged anew. Only those: a first report comes when a
                // field is left, not while the number it is compared with is half typed.
                const group = ESTIMATE_FIELDS.filter((other) => form.formState.errors[other]);
                if (group.length) void form.trigger(group);
              }}
              // React reports no change of a field whose value stays empty, as "-" leaves it.
              onInput={(event) => {
                if (event.currentTarget.value === "" && maySpeak(name)) void form.trigger(name);
              }}
              onBlur={() => {
                field.onBlur();
                // Now a filled field may speak too, one never touched, as a saved bound that the
                // new peak passes. An empty one is not asked for yet.
                void form.trigger(
                  ESTIMATE_FIELDS.filter(
                    (other) => other === name || maySpeak(other) || form.getValues(other),
                  ),
                );
              }}
            />
          )}
        />
        {error && (
          <span className="pointer-events-none absolute right-2 top-3 text-destructive">
            <CircleAlert className="icon-sm" />
          </span>
        )}
      </div>
      {error && <FieldMessage id={errorId} error={error} />}
    </div>
  );
};

export const OpinionForm = ({
  form,
  project,
  myOpinion,
  isSaving,
  refusal,
  onSubmit,
  onDelete,
}: OpinionFormProps) => {
  const { t } = useTranslation("projects");
  const { t: tFuzzy } = useTranslation();
  const previewTitleId = useId();
  const hintId = useId();
  const fieldIdPrefix = useId();
  const rangeId = `${fieldIdPrefix}-range`;

  const { lower, peak, upper } = useWatch({ control: form.control });
  const positionError = form.formState.errors.position;

  const lowerNum = Number.parseFloat(lower ?? "") || 0;
  const peakNum = Number.parseFloat(peak ?? "") || 0;
  const upperNum = Number.parseFloat(upper ?? "") || 0;
  const isPreviewValid =
    lowerNum <= peakNum &&
    peakNum <= upperNum &&
    lowerNum >= project.scale_min &&
    upperNum <= project.scale_max;
  const hasChanges = !myOpinion || form.formState.isDirty;

  const hintMessage = hasChanges ? null : t("detail.hintNoChanges");

  const previewScale = {
    scaleMin: project.scale_min,
    scaleMax: project.scale_max,
    x0: 10,
    width: 180,
  };
  const [lowerLabelX, upperLabelX] = placeFootLabels(
    [scaleToX(lowerNum, previewScale), scaleToX(upperNum, previewScale)],
    [numberWidth(lowerNum, PREVIEW_FONT), numberWidth(upperNum, PREVIEW_FONT)],
    PREVIEW_BOUNDS,
    4,
  );
  const peakLabelX = centreWithin(
    scaleToX(peakNum, previewScale),
    numberWidth(peakNum, PREVIEW_FONT),
    PREVIEW_BOUNDS,
  );

  return (
    <Card className="border-2 border-primary/20" aria-busy={isSaving}>
      <CardHeader>
        {/* Focusable: the page sends the focus here once the opinion is deleted. */}
        <CardTitle id="your-opinion" tabIndex={-1} className="text-lg outline-hidden">
          {t("detail.yourOpinion")}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <Form
          state={form.formState}
          refusal={refusal}
          onSubmit={form.handleSubmit(onSubmit)}
          className="space-y-4"
        >
          <Controller
            control={form.control}
            name="position"
            render={({ field }) => (
              <FormField
                id={`${fieldIdPrefix}-position`}
                label={t("detail.position")}
                error={positionError}
                required
                placeholder={t("detail.positionPlaceholder")}
                {...field}
              />
            )}
          />

          <fieldset>
            <legend className="text-sm font-medium leading-none mb-2">{t("detail.yourEstimate")}</legend>
            {/* One under the other where three columns would cut a number off beside its icon. */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <NumericField
                form={form}
                name="lower"
                label={tFuzzy("fuzzy.lowerDesc")}
                fieldId={`${fieldIdPrefix}-lower`}
                rangeId={rangeId}
              />
              <NumericField
                form={form}
                name="peak"
                label={tFuzzy("fuzzy.peakDesc")}
                fieldId={`${fieldIdPrefix}-peak`}
                rangeId={rangeId}
              />
              <NumericField
                form={form}
                name="upper"
                label={tFuzzy("fuzzy.upperDesc")}
                fieldId={`${fieldIdPrefix}-upper`}
                rangeId={rangeId}
              />
            </div>
            <p id={rangeId} className="text-xs text-muted-foreground mt-2 wrap-anywhere">
              {t("detail.range")}: {project.scale_min}-{project.scale_max} {project.scale_unit}
            </p>
          </fieldset>

          {lower && peak && upper && isPreviewValid && (
            <div className="bg-muted rounded p-4">
              <svg viewBox="0 0 200 74" className="w-full h-20" aria-labelledby={previewTitleId}>
                <title id={previewTitleId}>
                  {tFuzzy("a11y.opinionPreviewDesc", { lower: lowerNum, peak: peakNum, upper: upperNum })}
                </title>
                <line
                  x1="10"
                  y1="56"
                  x2="190"
                  y2="56"
                  stroke="currentColor"
                  strokeOpacity="0.2"
                />
                <polygon
                  points={trianglePoints(lowerNum, peakNum, upperNum, 56, 16, previewScale)}
                  fill="currentColor"
                  fillOpacity="0.1"
                  stroke="currentColor"
                  strokeWidth="1.5"
                />
                <text
                  x={lowerLabelX}
                  y="69"
                  className="fill-muted-foreground"
                  fontSize={PREVIEW_FONT}
                  textAnchor="middle"
                >
                  {lowerNum}
                </text>
                <text
                  x={peakLabelX}
                  y="12"
                  className="fill-muted-foreground"
                  fontSize={PREVIEW_FONT}
                  textAnchor="middle"
                >
                  {peakNum}
                </text>
                <text
                  x={upperLabelX}
                  y="69"
                  className="fill-muted-foreground"
                  fontSize={PREVIEW_FONT}
                  textAnchor="middle"
                >
                  {upperNum}
                </text>
              </svg>
            </div>
          )}

          <FormProblem />

          <div className="flex flex-col gap-2">
            <div className="flex gap-3">
              <SubmitButton
                isLoading={isSaving}
                // Not disabled for "no changes": a save ends there with the focus on this button.
                aria-disabled={isSaving || !hasChanges || undefined}
                onClick={(event) => {
                  if (!hasChanges) event.preventDefault();
                }}
                className="flex-1"
                aria-describedby={hintMessage ? hintId : undefined}
              >
                {myOpinion ? t("detail.updateOpinion") : t("detail.saveOpinion")}
              </SubmitButton>
            </div>
            {hintMessage && (
              <p id={hintId} className="text-xs text-muted-foreground">
                {hintMessage}
              </p>
            )}
          </div>

          {myOpinion && (
            <button
              type="button"
              onClick={onDelete}
              className="text-sm text-destructive hover:underline"
            >
              {t("detail.deleteOpinion")}
            </button>
          )}
        </Form>
      </CardContent>
    </Card>
  );
};
