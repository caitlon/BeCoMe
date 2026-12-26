import * as React from "react";
import { FieldError } from "react-hook-form";
import { CircleAlert } from "lucide-react";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { FieldMessage } from "./FieldMessage";

/** The mark of an error inside its field, which the control keeps clear of with `pr-10`. */
function FieldIcon({ className }: Readonly<{ className?: string }>) {
  return (
    <span className={cn("pointer-events-none absolute right-3 top-3 text-destructive", className)}>
      <CircleAlert className="icon-sm" />
    </span>
  );
}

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
  /** What the caller adds to `aria-describedby`; the error is read before it. */
  readonly describedBy?: string;
  /** The control has a button at its end, and the icon of an error stands beside it. */
  readonly hasEndButton?: boolean;
  readonly children: (control: FieldControl) => React.ReactNode;
}

function FormFieldBody({
  label,
  error,
  id,
  name,
  className,
  describedBy,
  hasEndButton,
  children,
}: FormFieldBodyProps) {
  const reactId = React.useId();
  const fieldId = id ?? name ?? reactId;
  const errorId = `${fieldId}-error`;

  return (
    <div className="space-y-2">
      <Label htmlFor={fieldId}>{label}</Label>
      <div className="relative">
        {children({
          id: fieldId,
          name,
          "aria-describedby": [error && errorId, describedBy].filter(Boolean).join(" ") || undefined,
          "aria-invalid": !!error,
          className: cn(error && ["border-destructive", hasEndButton ? "pr-16" : "pr-10"], className),
        })}
        {error && <FieldIcon className={hasEndButton ? "right-10" : undefined} />}
      </div>
      {error && <FieldMessage id={errorId} error={error} />}
    </div>
  );
}

interface FormFieldProps extends React.ComponentProps<"input"> {
  readonly label: string;
  readonly error?: FieldError;
}

function FormField({
  label,
  error,
  id,
  className,
  name,
  "aria-describedby": describedBy,
  ...props
}: Readonly<FormFieldProps>) {
  return (
    <FormFieldBody
      label={label}
      error={error}
      id={id}
      name={name}
      className={className}
      describedBy={describedBy}
    >
      {(control) => <Input {...control} {...props} />}
    </FormFieldBody>
  );
}

interface FormTextareaProps extends React.ComponentProps<"textarea"> {
  readonly label: string;
  readonly error?: FieldError;
}

function FormTextarea({
  label,
  error,
  id,
  className,
  name,
  "aria-describedby": describedBy,
  ...props
}: Readonly<FormTextareaProps>) {
  return (
    <FormFieldBody
      label={label}
      error={error}
      id={id}
      name={name}
      className={className}
      describedBy={describedBy}
    >
      {(control) => <Textarea {...control} {...props} />}
    </FormFieldBody>
  );
}

export { FieldIcon, FormField, FormFieldBody, FormTextarea };
