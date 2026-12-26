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
  "aria-describedby": describedBy,
  ...props
}: Readonly<PasswordInputProps>) {
  const { t } = useTranslation("common");
  const [showPassword, setShowPassword] = useState(false);

  return (
    <FormFieldBody
      label={label}
      error={error}
      id={id}
      name={name}
      className={className}
      describedBy={describedBy}
      hasEndButton
    >
      {(control) => (
        <div className="relative">
          <Input
            {...control}
            type={showPassword ? "text" : "password"}
            // A native `required` brings the browser's own message unless the form is a `Form`,
            // so outside one it is left out, unless the submit is disabled while the field is empty.
            aria-required={props.required ? undefined : true}
            className={cn("pr-10", control.className)}
            {...props}
          />
          <button
            type="button"
            onClick={() => setShowPassword(!showPassword)}
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded-sm p-1 text-muted-foreground ring-offset-background hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            aria-label={showPassword ? t("password.hide") : t("password.show")}
            aria-pressed={showPassword}
          >
            {showPassword ? (
              <EyeOff className="icon-sm" />
            ) : (
              <Eye className="icon-sm" />
            )}
          </button>
        </div>
      )}
    </FormFieldBody>
  );
}

export { PasswordInput };
