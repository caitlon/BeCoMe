import { createContext, useContext, type ReactNode } from "react";

/** What a `Form` tells the messages inside it. */
interface FormFeedback {
  /** The server's answer to the last submit, while it stands. */
  readonly answer: ReactNode;
  /** Fields with an error, while the last submit was stopped by the form's own rules. */
  readonly stoppedFields: number;
  /** The first render of the form: what stands in it then answers nothing the person just did. */
  readonly mounting: boolean;
  /** This render brings in what a submit found. */
  readonly justSubmitted: boolean;
  /** The id of the error that speaks for a field which had the focus already. */
  readonly speaking: string | null;
  readonly submitCount: number;
  /** The submit button is busy, so the handler of this submit runs. */
  readonly noteBusy: () => void;
}

export const FormContext = createContext<FormFeedback | null>(null);

/** Null outside a `Form`. */
export const useFormFeedback = () => useContext(FormContext);
