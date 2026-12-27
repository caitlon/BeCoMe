import { useMemo, useId } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { FieldMessage } from "@/components/forms/FieldMessage";
import { Form } from "@/components/forms/Form";
import { FieldIcon, FormField, FormTextarea } from "@/components/forms/FormField";
import { FormProblem } from "@/components/forms/FormProblem";
import { NumberField } from "@/components/forms/NumberField";
import { NUMBER_FAULT_TEXTS } from "@/components/forms/numberFaultTexts";
import { RequiredNote } from "@/components/forms/RequiredNote";
import { SubmitButton } from "@/components/forms/SubmitButton";
import { useNumberReader } from "@/components/forms/useNumberReader";
import { useRefusal } from "@/components/forms/useRefusal";
import { api } from "@/lib/api";
import { describeError, type Translate } from "@/lib/errorMessages";
import type { NumberReading } from "@/lib/readNumber";
import { useFocusAfter } from "@/hooks/use-focus-after";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

// Mirrors max_length on ProjectCreate.description in api/schemas/project.py.
export const DESCRIPTION_MAX_LENGTH = 2000;
// Mirrors MAX_ABS_FUZZY_VALUE in api/schemas/validators.py.
export const SCALE_BOUND_MAX = 1e15;

type CreateProjectFormData = {
  name: string;
  description?: string;
  scale_min: number;
  scale_max: number;
  scale_unit: string;
};

const scaleBound = (t: Translate, read: (text: string) => NumberReading) => {
  const outOfRange = t("create.validation.numberOutOfRange");
  return z
    .string()
    .transform((text, ctx) => {
      const { value, fault } = read(text);
      if (!fault) return value;
      ctx.addIssue({ code: "custom", message: t(NUMBER_FAULT_TEXTS[fault]) });
      return z.NEVER;
    })
    .pipe(z.number().min(-SCALE_BOUND_MAX, outOfRange).max(SCALE_BOUND_MAX, outOfRange));
};

interface CreateProjectModalProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSuccess: () => void;
  /** Gets the focus after success: what opened the dialog may leave once the project is listed. */
  readonly focusAfter?: () => HTMLElement | null;
}

interface ScaleFieldProps extends React.ComponentProps<"input"> {
  readonly id: string;
  readonly label: string;
  readonly hint?: string;
  readonly error?: React.ComponentProps<typeof FieldMessage>["error"];
  /** A bound of the scale, which may be below zero. */
  readonly isNumber?: boolean;
}

function ScaleField({ id, label, hint, error, isNumber, ...inputProps }: Readonly<ScaleFieldProps>) {
  const errorId = `${id}-error`;
  const hintId = `${id}-hint`;
  const describedBy = [error && errorId, hint && hintId].filter(Boolean).join(" ") || undefined;
  const control = {
    id,
    ...inputProps,
    className: cn(error && "border-destructive pr-10"),
    "aria-invalid": !!error,
    "aria-describedby": describedBy,
  };

  return (
    <div className="relative">
      <Label htmlFor={id} className="sr-only">{label}</Label>
      {isNumber ? <NumberField {...control} mayBeNegative /> : <Input {...control} />}
      <span className="text-xs text-muted-foreground mt-1 block" aria-hidden="true">
        {label}{inputProps.required && " *"}
      </span>
      {/* Over the end of the input: the label above is off screen and takes no room. */}
      {error && <FieldIcon />}
      {hint && (
        <p id={hintId} className="text-xs text-muted-foreground mt-1">
          {hint}
        </p>
      )}
      {error && (
        <div className="mt-1">
          <FieldMessage id={errorId} error={error} />
        </div>
      )}
    </div>
  );
}

export function CreateProjectModal({
  open,
  onOpenChange,
  onSuccess,
  focusAfter,
}: CreateProjectModalProps) {
  const { t } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const { toast } = useToast();
  const refusal = useRefusal((error) => describeError(error, tCommon, t("toast.createFailed")));
  const scaleId = useId();
  const afterSuccess = useFocusAfter(focusAfter);
  const read = useNumberReader();

  const createProjectSchema = useMemo(
    () =>
      z
        .object({
          name: z
            .string()
            .trim()
            .min(1, t("create.validation.nameRequired"))
            .max(255, t("create.validation.nameMaxLength")),
          description: z
            .string()
            .max(
              DESCRIPTION_MAX_LENGTH,
              t("create.validation.descriptionMaxLength", { max: DESCRIPTION_MAX_LENGTH })
            )
            .optional(),
          scale_min: scaleBound(t, read),
          scale_max: scaleBound(t, read),
          scale_unit: z
            .string()
            .max(50, t("create.validation.unitMaxLength")),
        })
        .refine((data) => data.scale_max > data.scale_min, {
          error: t("create.validation.maxGreaterMin"),
          path: ["scale_max"],
        }),
    [t, read]
  );

  const { register, handleSubmit, reset, trigger, formState } = useForm<z.input<typeof createProjectSchema>, unknown, CreateProjectFormData>({
    resolver: zodResolver(createProjectSchema),
    mode: "onTouched",
    shouldFocusError: false,
    defaultValues: {
      scale_min: "0",
      scale_max: "100",
      scale_unit: "",
    },
  });

  const { errors, isSubmitted, touchedFields } = formState;

  // The dialog stays mounted: the next opening keeps what was typed, not the answer or the errors.
  const changeOpen = (next: boolean) => {
    if (!next) {
      refusal.clear();
      reset(undefined, { keepValues: true });
    }
    onOpenChange(next);
  };

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: CreateProjectFormData) => {
    try {
      await api.createProject({
        name: data.name,
        description: data.description,
        scale_min: data.scale_min,
        scale_max: data.scale_max,
        scale_unit: data.scale_unit,
      });
      toast({ title: t("create.successTitle") });
      reset();
      afterSuccess.aim();
      onOpenChange(false);
      onSuccess();
    } catch (error) {
      refusal.refuse(error);
    }
  });

  return (
    <Dialog open={open} onOpenChange={isLoading ? undefined : changeOpen}>
      <DialogContent
        closeDisabled={isLoading}
        className="sm:max-w-md"
        onCloseAutoFocus={afterSuccess.onCloseAutoFocus}
      >
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">
            {t("create.title")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {t("create.dialogDescription")}
          </DialogDescription>
        </DialogHeader>

        <Form
          state={formState}
          refusal={refusal}
          onSubmit={handleSubmit(onSubmit)}
          className="space-y-4"
        >
          <RequiredNote />

          <FormField
            label={`${t("create.name")} *`}
            placeholder={t("create.namePlaceholder")}
            error={errors.name}
            required
            {...register("name")}
          />

          <FormTextarea
            label={t("create.description")}
            placeholder={t("create.descriptionPlaceholder")}
            rows={3}
            error={errors.description}
            {...register("description")}
          />

          <fieldset className="space-y-2">
            <legend className="text-sm font-medium leading-none">{t("create.scaleSettings")}</legend>
            {/* Narrower than this, a column has no room for a number beside the icon of its error. */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <ScaleField
                id={`${scaleId}-min`}
                label={t("create.scaleMin")}
                isNumber
                placeholder={t("create.scaleMinPlaceholder")}
                error={errors.scale_min}
                required
                {...register("scale_min", {
                  // The "max > min" error stands under Maximum, so a corrected Minimum has to
                  // check it again, once Maximum may show errors at all.
                  onChange: () => {
                    if (isSubmitted || touchedFields.scale_max) void trigger("scale_max");
                  },
                })}
              />
              <ScaleField
                id={`${scaleId}-max`}
                label={t("create.scaleMax")}
                isNumber
                placeholder={t("create.scaleMaxPlaceholder")}
                error={errors.scale_max}
                required
                {...register("scale_max")}
              />
              <ScaleField
                id={`${scaleId}-unit`}
                label={t("create.scaleUnit")}
                hint={t("create.scaleUnitHint")}
                placeholder={t("create.scaleUnitPlaceholder")}
                error={errors.scale_unit}
                {...register("scale_unit")}
              />
            </div>
          </fieldset>

          <FormProblem />

          <div className="flex justify-end gap-3 pt-4">
            <Button
              type="button"
              variant="outline"
              onClick={() => changeOpen(false)}
              disabled={isLoading}
            >
              {t("create.cancel")}
            </Button>
            <SubmitButton isLoading={isLoading} loadingText={t("create.creating")}>
              {t("create.create")}
            </SubmitButton>
          </div>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
