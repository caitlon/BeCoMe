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
 * The server's answer to a submit, for the strip of a `Form`. There `describe` words it in every
 * render, so that it follows a switch of the language. Once the component that holds it has gone, an
 * answer is told in a toast instead, and `describe` is asked for the words `inToast`. A page that shows
 * some answer in another place, at a field or as a screen of its own, asks `tellIfGone` before that and
 * has `describe` word the answer too.
 */
function useRefusal(describe: (error: unknown, inToast?: boolean) => ReactNode) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const { toast } = useToast();
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /** True when nothing is left to show the answer on, and the toast has told it. */
  function tellIfGone(error: unknown) {
    if (mounted.current) return false;
    toast({ description: describe(error, true), variant: "destructive" });
    return true;
  }

  return {
    message: answer ? describe(answer.error) : null,
    tellIfGone,
    /** `untilSubmit` keeps an answer about what was typed through changes of it. */
    refuse(error: unknown, { untilSubmit = false }: { untilSubmit?: boolean } = {}) {
      if (tellIfGone(error)) return;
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
