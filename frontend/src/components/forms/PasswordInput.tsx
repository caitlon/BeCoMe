import * as React from "react";
import { useState } from "react";
import { FieldError } from "react-hook-form";
import { Eye, EyeOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { FormFieldBody } from "./FormField";

interface PasswordInputProps
  extends Omit<React.ComponentProps<"input">, "type"> {
  label: string;
  error?: FieldError;
}

function PasswordInput({
  label,
  error,
  id,
  className,
  name,
  "aria-describedby": extraDescribedBy,
  ...props
}: Readonly<PasswordInputProps>) {
  const { t } = useTranslation("common");
  const [showPassword, setShowPassword] = useState(false);

  return (
    <FormFieldBody label={label} error={error} id={id} name={name} className={className}>
      {(control) => (
        <div className="relative">
          <Input
            id={control.id}
            name={control.name}
            type={showPassword ? "text" : "password"}
            aria-describedby={
              [control["aria-describedby"], extraDescribedBy].filter(Boolean).join(" ") ||
              undefined
            }
            aria-required="true"
            aria-invalid={control["aria-invalid"]}
            className={cn("pr-10", control.className)}
            {...props}
          />
          <button
            type="button"
            onClick={() => setShowPassword(!showPassword)}
            className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            aria-label={showPassword ? t("password.hide") : t("password.show")}
            aria-pressed={showPassword}
          >
            {showPassword ? (
              <EyeOff className="h-4 w-4" />
            ) : (
              <Eye className="h-4 w-4" />
            )}
          </button>
        </div>
      )}
    </FormFieldBody>
  );
}

export { PasswordInput };
