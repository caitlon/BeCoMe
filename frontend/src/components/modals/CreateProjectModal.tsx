import { useMemo, useId } from "react";
import { FieldError, useForm } from "react-hook-form";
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
import { FormField, FormTextarea } from "@/components/forms/FormField";
import { SubmitButton } from "@/components/forms/SubmitButton";
import { api } from "@/lib/api";
import { useErrorToast } from "@/hooks/use-error-toast";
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

// An empty input holds "", which Number() alone would read as 0.
const scaleBound = (required: string, outOfRange: string) =>
  z.preprocess(
    (value) => (value === "" ? undefined : value),
    z.coerce.number(required).min(-SCALE_BOUND_MAX, outOfRange).max(SCALE_BOUND_MAX, outOfRange)
  );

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
  readonly error?: Pick<FieldError, "message">;
}

function ScaleField({ id, label, hint, error, ...inputProps }: Readonly<ScaleFieldProps>) {
  const errorId = `${id}-error`;
  const hintId = `${id}-hint`;
  const describedBy = [error && errorId, hint && hintId].filter(Boolean).join(" ") || undefined;

  return (
    <div>
      <Label htmlFor={id} className="sr-only">{label}</Label>
      <Input
        id={id}
        {...inputProps}
        className={cn(error && "border-destructive")}
        aria-invalid={!!error}
        aria-describedby={describedBy}
      />
      <span className="text-xs text-muted-foreground mt-1 block" aria-hidden="true">
        {label}
      </span>
      {hint && (
        <p id={hintId} className="text-xs text-muted-foreground mt-1">
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} role="alert" className="text-xs text-destructive mt-1">
          {error.message}
        </p>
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
  const { toast } = useToast();
  const showError = useErrorToast();
  const scaleId = useId();
  const afterSuccess = useFocusAfter(focusAfter);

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
          scale_min: scaleBound(
            t("create.validation.numberRequired"),
            t("create.validation.numberOutOfRange")
          ),
          scale_max: scaleBound(
            t("create.validation.numberRequired"),
            t("create.validation.numberOutOfRange")
          ),
          scale_unit: z
            .string()
            .max(50, t("create.validation.unitMaxLength")),
        })
        .refine((data) => data.scale_max > data.scale_min, {
          error: t("create.validation.maxGreaterMin"),
          path: ["scale_max"],
        }),
    [t]
  );

  const {
    register,
    handleSubmit,
    reset,
    trigger,
    formState: { errors, isSubmitted, touchedFields },
  } = useForm<z.input<typeof createProjectSchema>, unknown, CreateProjectFormData>({
    resolver: zodResolver(createProjectSchema),
    mode: "onTouched",
    defaultValues: {
      scale_min: 0,
      scale_max: 100,
      scale_unit: "",
    },
  });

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
      showError(error, t("create.errorTitle"), t("toast.createFailed"));
    }
  });

  return (
    <Dialog open={open} onOpenChange={isLoading ? undefined : onOpenChange}>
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

        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
          <FormField
            label={`${t("create.name")} *`}
            placeholder={t("create.namePlaceholder")}
            error={errors.name}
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
            <div className="grid grid-cols-3 gap-3">
              <ScaleField
                id={`${scaleId}-min`}
                label={t("create.scaleMin")}
                type="number"
                step="any"
                placeholder={t("create.scaleMinPlaceholder")}
                error={errors.scale_min}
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
                type="number"
                step="any"
                placeholder={t("create.scaleMaxPlaceholder")}
                error={errors.scale_max}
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

          <div className="flex justify-end gap-3 pt-4">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={isLoading}
            >
              {t("create.cancel")}
            </Button>
            <SubmitButton isLoading={isLoading} loadingText={t("create.creating")}>
              {t("create.create")}
            </SubmitButton>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
