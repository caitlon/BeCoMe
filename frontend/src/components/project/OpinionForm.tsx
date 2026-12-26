import { useId } from "react";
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
import { scaleToX, trianglePoints } from "./triangle-geometry";
import { OpinionFormOutput, OpinionFormReturn } from "./use-opinion-form";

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
  name: "lower" | "peak" | "upper";
  label: string;
  placeholder?: string;
  fieldId: string;
}

const NumericField = ({ form, name, label, placeholder, fieldId }: NumericFieldProps) => {
  const error = form.formState.errors[name];
  const errorId = `${fieldId}-error`;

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
              placeholder={placeholder}
              // The padding also moves the spinner of the browser clear of the icon. It is tighter
              // than in a wide field: more would cut "1234.75" off in Firefox at 1024px.
              className={cn("font-mono", error && "border-destructive pr-8")}
              aria-invalid={!!error}
              aria-describedby={error ? errorId : undefined}
              {...field}
              onChange={(event) => {
                field.onChange(event);
                // The "lower <= peak <= upper" rule attaches its error to `peak`, so editing
                // any sibling must re-check the group, or a corrected value leaves a
                // stale cross-field error behind. Re-validate only the SIBLINGS already allowed
                // to show errors (touched, or every field once submitted), never the field being
                // typed into: form.trigger([name]) validates eagerly and would bypass
                // mode:"onTouched", flashing an error mid-keystroke. RHF still revalidates the
                // edited field itself through its own onTouched/reValidate path.
                const { touchedFields, isSubmitted } = form.formState;
                const group = (["lower", "peak", "upper"] as const).filter(
                  (candidate) => candidate !== name && (isSubmitted || touchedFields[candidate]),
                );
                if (group.length) void form.trigger(group);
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
                placeholder={String(project.scale_min)}
                fieldId={`${fieldIdPrefix}-lower`}
              />
              <NumericField
                form={form}
                name="peak"
                label={tFuzzy("fuzzy.peakDesc")}
                fieldId={`${fieldIdPrefix}-peak`}
              />
              <NumericField
                form={form}
                name="upper"
                label={tFuzzy("fuzzy.upperDesc")}
                placeholder={String(project.scale_max)}
                fieldId={`${fieldIdPrefix}-upper`}
              />
            </div>
            <p className="text-xs text-muted-foreground mt-2">
              {t("detail.range")}: {project.scale_min}-{project.scale_max} {project.scale_unit}
            </p>
          </fieldset>

          {lower && peak && upper && isPreviewValid && (
            <div className="bg-muted rounded p-4">
              <svg viewBox="0 0 200 60" className="w-full h-12" aria-labelledby={previewTitleId}>
                <title id={previewTitleId}>
                  {tFuzzy("a11y.opinionPreviewDesc", { lower: lowerNum, peak: peakNum, upper: upperNum })}
                </title>
                <line
                  x1="10"
                  y1="50"
                  x2="190"
                  y2="50"
                  stroke="currentColor"
                  strokeOpacity="0.2"
                />
                <polygon
                  points={trianglePoints(lowerNum, peakNum, upperNum, 50, 10, previewScale)}
                  fill="currentColor"
                  fillOpacity="0.1"
                  stroke="currentColor"
                  strokeWidth="1.5"
                />
                <text
                  x={scaleToX(lowerNum, previewScale)}
                  y="58"
                  className="fill-muted-foreground"
                  fontSize="8"
                  textAnchor="middle"
                >
                  {lowerNum}
                </text>
                <text
                  x={scaleToX(peakNum, previewScale)}
                  y="8"
                  className="fill-muted-foreground"
                  fontSize="8"
                  textAnchor="middle"
                >
                  {peakNum}
                </text>
                <text
                  x={scaleToX(upperNum, previewScale)}
                  y="58"
                  className="fill-muted-foreground"
                  fontSize="8"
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
