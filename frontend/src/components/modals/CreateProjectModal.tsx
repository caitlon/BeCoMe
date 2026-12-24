import { useState, useMemo, useRef, useId } from "react";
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
import { FormField, FormTextarea, SubmitButton } from "@/components/forms";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

// Mirrors max_length on ProjectCreate.description in api/schemas/project.py.
export const DESCRIPTION_MAX_LENGTH = 2000;

type CreateProjectFormData = {
  name: string;
  description?: string;
  scale_min: number;
  scale_max: number;
  scale_unit: string;
};

// An empty input holds "", which Number() alone would read as 0.
const requiredNumber = (message: string) =>
  z.preprocess((value) => (value === "" ? undefined : value), z.coerce.number(message));

interface CreateProjectModalProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSuccess: () => void;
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
}: CreateProjectModalProps) {
  const { t } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const { toast } = useToast();
  const [isLoading, setIsLoading] = useState(false);
  const submittingRef = useRef(false);
  const scaleId = useId();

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
          scale_min: requiredNumber(t("create.validation.numberRequired")),
          scale_max: requiredNumber(t("create.validation.numberRequired")),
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
    formState: { errors },
  } = useForm<z.input<typeof createProjectSchema>, unknown, CreateProjectFormData>({
    resolver: zodResolver(createProjectSchema),
    mode: "onTouched",
    defaultValues: {
      scale_min: 0,
      scale_max: 100,
      scale_unit: "",
    },
  });

  const onSubmit = async (data: CreateProjectFormData) => {
    if (submittingRef.current) return; // ignore re-entrant submits (double-click)
    submittingRef.current = true;
    setIsLoading(true);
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
      onOpenChange(false);
      onSuccess();
    } catch (error) {
      toast({
        title: t("create.errorTitle"),
        description: describeError(error, tCommon, t("toast.createFailed")),
        variant: "destructive",
      });
    } finally {
      setIsLoading(false);
      submittingRef.current = false;
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">
            {t("create.title")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {t("create.dialogDescription")}
          </DialogDescription>
        </DialogHeader>

        {/* eslint-disable-next-line react-hooks/refs -- handleSubmit defers to the browser's submit event; submittingRef is only read/written once that event fires, never during render */}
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
                placeholder={t("create.scaleMinPlaceholder")}
                error={errors.scale_min}
                {...register("scale_min")}
              />
              <ScaleField
                id={`${scaleId}-max`}
                label={t("create.scaleMax")}
                type="number"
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
