import { useEffect, useRef, useState, type ReactNode } from "react";

import {
  CSRF_INVALID_CODE,
  HttpError,
  isRateLimited,
  isTurnstileRefusal,
  TurnstileUnfinishedError,
} from "@/lib/errors";
import { useToast } from "@/hooks/use-toast";

interface Answer {
  readonly error: unknown;
  /** A change of what was typed makes it out of date. */
  readonly aboutInput: boolean;
}

// A 4xx answers what was typed, unless it is the rate limit, the bot check or a session that changed.
const isAboutInput = (error: unknown) =>
  error instanceof HttpError &&
  error.status < 500 &&
  error.code !== CSRF_INVALID_CODE &&
  !isRateLimited(error) &&
  !isTurnstileRefusal(error);

/**
 * The server's answer to a submit, for the strip of a `Form`. `describe` words it in every render,
 * so that it follows a switch of the language. An answer that comes after the form has gone is told
 * in a toast instead.
 */
function useRefusal(describe: (error: unknown) => ReactNode) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const { toast } = useToast();
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  return {
    message: answer ? describe(answer.error) : null,
    /** `untilSubmit` keeps an answer about what was typed through changes of it. */
    refuse(error: unknown, { untilSubmit = false }: { untilSubmit?: boolean } = {}) {
      if (!mounted.current) {
        toast({ description: describe(error), variant: "destructive" });
        return;
      }
      // The widget has an alert of its own for a check that failed.
      if (error instanceof TurnstileUnfinishedError && error.reason === "failed") return;
      setAnswer({ error, aboutInput: !untilSubmit && isAboutInput(error) });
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
