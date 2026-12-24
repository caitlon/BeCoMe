import * as React from "react";
import { FieldError } from "react-hook-form";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

interface FieldControl {
  id: string;
  name?: string;
  "aria-describedby"?: string;
  "aria-invalid": boolean;
  className: string;
}

interface FormFieldBodyProps {
  readonly label: string;
  readonly error?: FieldError;
  readonly id?: string;
  readonly name?: string;
  readonly className?: string;
  readonly children: (control: FieldControl) => React.ReactNode;
}

function FormFieldBody({ label, error, id, name, className, children }: FormFieldBodyProps) {
  const reactId = React.useId();
  const fieldId = id ?? name ?? reactId;
  const errorId = `${fieldId}-error`;

  return (
    <div className="space-y-2">
      <Label htmlFor={fieldId}>{label}</Label>
      {children({
        id: fieldId,
        name,
        "aria-describedby": error ? errorId : undefined,
        "aria-invalid": !!error,
        className: cn(error && "border-destructive", className),
      })}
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
}

function FormField({ label, error, id, className, name, ...props }: Readonly<FormFieldProps>) {
  return (
    <FormFieldBody label={label} error={error} id={id} name={name} className={className}>
      {(control) => <Input {...control} {...props} />}
    </FormFieldBody>
  );
}

interface FormTextareaProps
  extends React.ComponentProps<"textarea"> {
  readonly label: string;
  readonly error?: FieldError;
}

function FormTextarea({ label, error, id, className, name, ...props }: Readonly<FormTextareaProps>) {
  return (
    <FormFieldBody label={label} error={error} id={id} name={name} className={className}>
      {(control) => <Textarea {...control} {...props} />}
    </FormFieldBody>
  );
}

export { FormField, FormFieldBody, FormTextarea };
