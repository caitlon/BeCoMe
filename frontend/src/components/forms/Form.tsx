import * as React from "react";
import { useCallback, useDeferredValue, useEffect, useRef, useState } from "react";
import type { FieldValues, FormState } from "react-hook-form";

import { FormContext } from "./formContext";
import type { Refusal } from "./useRefusal";

interface FormProps extends Omit<React.ComponentProps<"form">, "ref" | "noValidate" | "onChange"> {
  /** `formState` of a `useForm` that has `shouldFocusError: false`: the focus is this form's. */
  readonly state: Pick<
    FormState<FieldValues>,
    "errors" | "isSubmitted" | "isSubmitSuccessful" | "submitCount"
  >;
  readonly refusal: Refusal;
}

/**
 * A form whose messages are the app's own: it says what stands above the button (`FormProblem`),
 * which errors are announced (`FieldMessage`) and where the focus goes after a stopped submit. Its
 * button is a `SubmitButton` with `isLoading`, which tells it that a submit was not stopped.
 */
function Form({ state, refusal, onSubmit, children, ...props }: Readonly<FormProps>) {
  // All four are read in every render: react-hook-form tells a form only of what it has read.
  const { errors, isSubmitted, isSubmitSuccessful, submitCount } = state;
  const problems = Object.values(errors);
  // react-hook-form raises the count only once the handler has finished, and by then a field changed
  // while the request was out may have an error. A stopped submit never ran it: no button was busy.
  const [handlerRan, setHandlerRan] = useState(false);
  const noteBusy = useCallback(() => setHandlerRan(true), []);
  // A server's error stands at its field beside the others, and no count of the form's own would
  // then match what is marked.
  const stoppedFields =
    isSubmitted &&
    !isSubmitSuccessful &&
    !handlerRan &&
    !problems.some((problem) => problem?.type === "server")
      ? problems.length
      : 0;
  const mounting = useDeferredValue(false, true);
  // The errors and the raised count arrive in one update, and the deferred count lags behind in it.
  const submitArrives = submitCount > useDeferredValue(submitCount);

  const formRef = useRef<HTMLFormElement>(null);
  const handledCount = useRef(submitCount);
  const [speaker, setSpeaker] = useState<{ id: string; submitCount: number } | null>(null);

  // react-hook-form would focus a field before its error is on the page, and a screen reader would
  // hear the field without it. So the focus moves here, once the errors are there.
  useEffect(() => {
    if (handledCount.current === submitCount) return;
    handledCount.current = submitCount;
    // A reset brings the count round again, and what spoke at that count must not speak once more.
    setSpeaker(null);
    if (stoppedFields === 0) return;
    const field = formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]');
    if (!field) return;
    if (field !== document.activeElement) {
      field.focus();
      return;
    }
    // No focus event comes for a field that has the focus, so its error speaks instead.
    const id = field.getAttribute("aria-describedby")?.split(" ")[0];
    if (id) setSpeaker({ id, submitCount });
  }, [submitCount, stoppedFields]);

  return (
    <form
      {...props}
      ref={formRef}
      noValidate
      onSubmit={(event) => {
        refusal.clear();
        setHandlerRan(false);
        onSubmit?.(event);
      }}
      onChange={() => refusal.noteChange()}
    >
      <FormContext
        value={{
          answer: refusal.message,
          stoppedFields,
          mounting,
          justSubmitted: submitArrives,
          speaking: speaker?.submitCount === submitCount ? speaker.id : null,
          submitCount,
          noteBusy,
        }}
      >
        {children}
      </FormContext>
    </form>
  );
}

export { Form };
