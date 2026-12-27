import { useId, useImperativeHandle, useLayoutEffect, useRef, useState, type KeyboardEvent, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { Send, Square } from "lucide-react";
import { ErrorLine } from "@/components/forms";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

/** Mirrors AssistantChatRequest.message (api/schemas/assistant.py). */
export const MAX_QUESTION_LENGTH = 4000;

// What a keydown reports while an input method is handling the key.
const IME_KEY_CODE = 229;

export interface AssistantComposerProps {
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly onSend: () => void;
  readonly onCancel: () => void;
  /** A turn is in flight: the button becomes Stop, the box stays open for the next question. */
  readonly isPending: boolean;
  readonly textareaRef?: Ref<HTMLTextAreaElement>;
}

/**
 * The question box. Enter sends, Shift+Enter breaks the line, and an Enter that
 * confirms an IME candidate does neither: Safari reports that one after the
 * composition has ended, with `isComposing` already false, but with keyCode 229.
 * The box is never disabled, because the hook puts a refused question back into
 * it while the user may be typing. It grows with its text, and scrolls past six lines.
 * A text over the limit stays whole and is not sent. Send is marked `aria-disabled`, never
 * `disabled`, which would drop the focus to the page body.
 */
export function AssistantComposer({
  value,
  onChange,
  onSend,
  onCancel,
  isPending,
  textareaRef,
}: AssistantComposerProps) {
  const { t } = useTranslation("assistant");
  const { t: tCommon } = useTranslation("common");
  // Counted as the API counts what the hook sends: the trimmed draft, in code points.
  const length = Array.from(value.trim()).length;
  const tooLong = length > MAX_QUESTION_LENGTH;
  const canSend = length > 0 && !tooLong && !isPending;
  const errorId = useId();
  // A new key mounts the message anew, so it is announced again.
  const [refusals, setRefusals] = useState(0);
  const innerRef = useRef<HTMLTextAreaElement>(null);
  // The element is the handle: the parent focuses it, this component measures it.
  useImperativeHandle(textareaRef, () => innerRef.current as HTMLTextAreaElement, []);

  // After every change of the text, however it came (typing, a suggestion, a restored question).
  useLayoutEffect(() => {
    const element = innerRef.current;
    if (!element) return;
    element.style.height = "auto";
    // scrollHeight leaves the border out, and the box is border-box: without it the box
    // is 2px short and the scrollbar shows from the second line.
    const border = element.offsetHeight - element.clientHeight;
    element.style.height = `${element.scrollHeight + border}px`;
  }, [value]);

  function submit() {
    if (tooLong) setRefusals((count) => count + 1);
    else if (canSend) onSend();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === IME_KEY_CODE) {
      return;
    }
    event.preventDefault();
    submit();
  }

  return (
    <div className="border-t px-4 pb-3 pt-2.5">
      <div className="flex items-end gap-2">
        <Textarea
          ref={innerRef}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          rows={1}
          placeholder={t("composer.placeholder")}
          aria-label={t("composer.label")}
          aria-invalid={tooLong || undefined}
          aria-describedby={tooLong ? errorId : undefined}
          className={cn("max-h-[8.5rem] min-h-11 resize-none overflow-y-auto", tooLong && "border-destructive")}
        />
        {isPending ? (
          <Button
            type="button"
            size="icon"
            variant="outline"
            onClick={onCancel}
            aria-label={t("composer.stop")}
            title={t("composer.stop")}
          >
            <Square className="icon-sm" />
          </Button>
        ) : (
          <Button
            type="button"
            size="icon"
            aria-disabled={!canSend || undefined}
            aria-describedby={tooLong ? errorId : undefined}
            // A click on a text that is too long has to arrive, to announce the message again.
            className={cn("aria-disabled:opacity-50", !tooLong && "aria-disabled:pointer-events-none")}
            onClick={submit}
            aria-label={tCommon("send")}
            title={tCommon("send")}
          >
            <Send className="icon-sm" />
          </Button>
        )}
      </div>
      {tooLong && (
        <ErrorLine key={refusals} id={errorId} role="alert" className="mt-1.5 gap-1.5 text-xs">
          {t("composer.tooLong", { max: MAX_QUESTION_LENGTH })}
        </ErrorLine>
      )}
      <div className="mt-1.5 flex justify-between text-[11px] text-muted-foreground">
        <span>{t("composer.hint")}</span>
        <span className={cn("font-mono", tooLong && "text-destructive")}>
          {length} / {MAX_QUESTION_LENGTH}
        </span>
      </div>
    </div>
  );
}
