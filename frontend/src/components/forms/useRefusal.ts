import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { describeError } from "@/lib/errorMessages";
import {
  HttpError,
  isRateLimited,
  isTurnstileRefusal,
  TurnstileUnfinishedError,
} from "@/lib/errors";

interface Answer {
  readonly message: ReactNode;
  /** A change of what was typed makes it out of date. */
  readonly aboutInput: boolean;
}

// A 4xx answers what was typed, unless it is the rate limit or the bot check.
const isAboutInput = (error: unknown) =>
  error instanceof HttpError &&
  error.status < 500 &&
  !isRateLimited(error) &&
  !isTurnstileRefusal(error);

/** The server's answer to a submit, for the strip of a `Form`. */
function useRefusal() {
  const { t: tCommon } = useTranslation();
  const [answer, setAnswer] = useState<Answer | null>(null);

  return {
    message: answer?.message ?? null,
    refuse(error: unknown, fallback: string) {
      // The widget has an alert of its own for a check that failed.
      if (error instanceof TurnstileUnfinishedError && error.reason === "failed") return;
      setAnswer({
        message: describeError(error, tCommon, fallback) || fallback,
        aboutInput: isAboutInput(error),
      });
    },
    say(message: ReactNode) {
      setAnswer({ message, aboutInput: false });
    },
    clear() {
      setAnswer(null);
    },
    noteChange() {
      setAnswer((current) => (current?.aboutInput ? null : current));
    },
  };
}

type Refusal = ReturnType<typeof useRefusal>;

export { useRefusal };
export type { Refusal };
