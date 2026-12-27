import { useEffect, useRef } from "react";
import { Loader2 } from "lucide-react";

import { Button, ButtonProps } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useFormFeedback } from "./formContext";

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
  const pressed = button.getBoundingClientRect();
  const press = new AbortController();
  // A release over a frame of another origin never reaches this page. The bot check's frame stands
  // above the button, and it lets the pointer through while the form is marked.
  const { form } = button;
  form?.setAttribute("data-pressing", "");
  press.signal.addEventListener("abort", () => form?.removeAttribute("data-pressing"));
  // Capture listeners of the window: the press being handled is past them and cannot end itself.
  const options = { capture: true, signal: press.signal };
  window.addEventListener("mousedown", () => press.abort(), options);
  window.addEventListener("wheel", () => press.abort(), options);
  window.addEventListener(
    "mouseup",
    ({ target, clientX: x, clientY: y }) => {
      press.abort();
      // A release on the button has the browser's own click coming.
      if (button.contains(target as Node)) return;
      const now = button.getBoundingClientRect();
      // A button that stayed put was left by the pointer, or has something lying over it.
      if (now.x === pressed.x && now.y === pressed.y) return;
      if (x >= pressed.left && x <= pressed.right && y >= pressed.top && y <= pressed.bottom) {
        button.click();
      }
    },
    options
  );
  return press;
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
  const press = useRef<AbortController | null>(null);
  // A button that goes while it is held leaves nothing waiting for the release.
  useEffect(() => () => press.current?.abort(), []);
  const noteBusy = useFormFeedback()?.noteBusy;
  useEffect(() => {
    if (isLoading) noteBusy?.();
  }, [isLoading, noteBusy]);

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
        // With Ctrl a Mac opens the context menu instead, and no release follows.
        if (type === "submit" && event.button === 0 && !event.ctrlKey) {
          press.current = clickIfMovedAway(event.currentTarget);
        }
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
