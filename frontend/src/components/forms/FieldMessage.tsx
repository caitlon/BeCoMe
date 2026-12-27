import * as React from "react";
import { useState } from "react";
import type { FieldError } from "react-hook-form";
import { CircleAlert } from "lucide-react";

import { cn } from "@/lib/utils";
import { useFormFeedback } from "./formContext";

/** A line that says what is wrong: an icon and the text in the colour of errors. */
function ErrorLine({ className, children, ...props }: Readonly<React.ComponentProps<"p">>) {
  return (
    <p {...props} className={cn("flex items-start gap-2 text-sm text-destructive", className)}>
      <CircleAlert className="mt-0.5 icon-sm shrink-0" />
      <span>{children}</span>
    </p>
  );
}

interface FieldMessageProps {
  /** What the field names in `aria-describedby`. */
  readonly id: string;
  /** Without a `type` for a field whose value has none until it is parsed. */
  readonly error: Partial<Pick<FieldError, "type" | "message">>;
}

function MountedMessage({ id, error, speaks }: Readonly<FieldMessageProps & { speaks: boolean }>) {
  const form = useFormFeedback();
  const [mountedWithForm] = useState(form?.mounting ?? false);
  const [bornOfSubmit] = useState(form?.justSubmitted ?? false);
  // A form that has just appeared says nothing. Later, what a submit found is read from the field
  // it moves the focus to, and a server's error has no other voice than this one.
  const announced = !mountedWithForm && (!bornOfSubmit || speaks || error.type === "server");

  return (
    <ErrorLine id={id} role={announced ? "alert" : undefined}>
      {error.message}
    </ErrorLine>
  );
}

function FieldMessage({ id, error }: Readonly<FieldMessageProps>) {
  const form = useFormFeedback();
  const speaks = form?.speaking === id;

  // Keyed by the text, so that another error at the same field speaks, and by the submit that
  // found the focus on the field, so that the same one speaks again.
  return (
    <MountedMessage
      key={`${speaks ? form.submitCount : ""}:${error.message}`}
      id={id}
      error={error}
      speaks={speaks}
    />
  );
}

export { ErrorLine, FieldMessage };
