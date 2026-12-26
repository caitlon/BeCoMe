import * as React from "react";
import { useState } from "react";
import { CircleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useFormFeedback } from "./formContext";

function Strip({ answer, children }: Readonly<{ answer?: boolean; children: React.ReactNode }>) {
  const [mountedWithForm] = useState(useFormFeedback()?.mounting ?? false);

  return (
    <div
      role={answer && !mountedWithForm ? "alert" : undefined}
      className="flex items-start gap-2 rounded-md border border-destructive bg-destructive/10 p-3 text-sm text-foreground"
    >
      {/* The colour is the span's: forced colours then replace it, and the icon follows. */}
      <span className="mt-0.5 shrink-0 text-destructive">
        <CircleAlert className="icon-sm" />
      </span>
      <div>{children}</div>
    </div>
  );
}

/** What keeps a `Form` from going through. It stands right above the button. */
function FormProblem() {
  const form = useFormFeedback();
  const { t } = useTranslation();

  // Two keys, two elements: a role is never put on a strip that is on the page already.
  if (form?.answer) {
    return (
      <Strip key="answer" answer>
        {form.answer}
      </Strip>
    );
  }
  if (form?.stoppedFields) {
    return <Strip key="stopped">{t("form.stopped", { count: form.stoppedFields })}</Strip>;
  }
  return null;
}

export { FormProblem };
