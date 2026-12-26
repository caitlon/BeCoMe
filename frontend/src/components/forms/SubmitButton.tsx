import { Loader2 } from "lucide-react";

import { Button, ButtonProps } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface SubmitButtonProps extends ButtonProps {
  isLoading?: boolean;
  loadingText?: string;
}

function SubmitButton({
  isLoading,
  loadingText,
  children,
  disabled,
  className,
  type = "submit",
  onClick,
  onMouseDown,
  ...props
}: Readonly<SubmitButtonProps>) {
  // A disabled button cannot hold focus, so a keyboard user who pressed Enter on it would
  // fall back to <body> mid-request. While loading the button stays focusable and is marked
  // aria-disabled instead; the click handler swallows activation (a click, Enter or Space,
  // and a form's implicit submission all arrive as a click) so nothing is sent twice.
  return (
    <Button
      type={type}
      disabled={disabled}
      aria-busy={isLoading}
      aria-disabled={isLoading || undefined}
      className={cn("aria-disabled:pointer-events-none aria-disabled:opacity-50", className)}
      onMouseDown={(event) => {
        onMouseDown?.(event);
        // Leaving a field can put its error on the page and move this button from under the
        // pointer before the release, which loses the press. So the field keeps the focus.
        if (type === "submit" && event.button === 0) event.preventDefault();
      }}
      onClick={(event) => {
        if (isLoading) {
          event.preventDefault();
          return;
        }
        onClick?.(event);
      }}
      {...props}
    >
      {isLoading ? (
        <>
          <Loader2 className="mr-2 icon-sm animate-spin" />
          {loadingText || children}
        </>
      ) : (
        children
      )}
    </Button>
  );
}

export { SubmitButton };
