import * as React from "react";
import { FieldError } from "react-hook-form";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

interface FormFieldWrapperProps {
  readonly label: string;
  readonly error?: FieldError;
  readonly description?: string;
  readonly fieldId: string;
  readonly children: React.ReactNode;
}

function getDescribedBy(error: FieldError | undefined, errorId: string, description: string | undefined, descriptionId: string): string | undefined {
  if (error) return errorId;
  if (description) return descriptionId;
  return undefined;
}

function FormFieldWrapper({ label, error, description, fieldId, children }: FormFieldWrapperProps) {
  const errorId = `${fieldId}-error`;
  const descriptionId = `${fieldId}-description`;

  return (
    <div className="space-y-2">
      <Label htmlFor={fieldId}>{label}</Label>
      {children}
      {description && !error && (
        <p id={descriptionId} className="text-xs text-muted-foreground">
          {description}
        </p>
      )}
      {error && (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error.message}
        </p>
      )}
    </div>
  );
}

interface FormFieldProps extends React.ComponentProps<"input"> {
  readonly label: string;
  readonly error?: FieldError;
  readonly description?: string;
}

function FormField({ label, error, description, id, className, name, ...props }: Readonly<FormFieldProps>) {
  const reactId = React.useId();
  const fieldId = id ?? name ?? reactId;
  const errorId = `${fieldId}-error`;
  const descriptionId = `${fieldId}-description`;

  return (
    <FormFieldWrapper label={label} error={error} description={description} fieldId={fieldId}>
      <Input
        id={fieldId}
        name={name}
        aria-describedby={getDescribedBy(error, errorId, description, descriptionId)}
        aria-invalid={!!error}
        className={cn(error && "border-destructive", className)}
        {...props}
      />
    </FormFieldWrapper>
  );
}

interface FormTextareaProps
  extends React.ComponentProps<"textarea"> {
  readonly label: string;
  readonly error?: FieldError;
  readonly description?: string;
}

function FormTextarea({ label, error, description, id, className, name, ...props }: Readonly<FormTextareaProps>) {
  const reactId = React.useId();
  const fieldId = id ?? name ?? reactId;
  const errorId = `${fieldId}-error`;
  const descriptionId = `${fieldId}-description`;

  return (
    <FormFieldWrapper label={label} error={error} description={description} fieldId={fieldId}>
      <Textarea
        id={fieldId}
        name={name}
        aria-describedby={getDescribedBy(error, errorId, description, descriptionId)}
        aria-invalid={!!error}
        className={cn(error && "border-destructive", className)}
        {...props}
      />
    </FormFieldWrapper>
  );
}

export { FormField, FormTextarea };
