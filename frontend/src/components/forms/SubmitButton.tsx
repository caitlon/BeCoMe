import { Loader2 } from "lucide-react";

import { Button, ButtonProps } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface SubmitButtonProps extends ButtonProps {
  isLoading?: boolean;
  loadingText?: string;
}

/**
 * Leaving a field can put its error on the page before the mouse button is up, and a button that
 * has moved from under the pointer gets no click. So a release where the press was counts as one.
 * Keeping the focus in the field instead would draw focus rings after a mouse submit.
 */
function clickIfMovedAway(button: HTMLButtonElement) {
  const { left, right, top, bottom } = button.getBoundingClientRect();
  const press = new AbortController();
  // Capture listeners of the window: the press being handled is past them and cannot end itself.
  const options = { capture: true, signal: press.signal };
  window.addEventListener("mousedown", () => press.abort(), options);
  window.addEventListener(
    "mouseup",
    ({ target, clientX: x, clientY: y }) => {
      press.abort();
      // A release on the button has the browser's own click coming.
      if (button.contains(target as Node)) return;
      if (x >= left && x <= right && y >= top && y <= bottom) button.click();
    },
    options
  );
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
        if (type === "submit" && event.button === 0) clickIfMovedAway(event.currentTarget);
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
