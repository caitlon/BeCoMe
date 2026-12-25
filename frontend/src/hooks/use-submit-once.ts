import { useRef, useState } from "react";

export function useSubmitOnce<Args extends unknown[]>(submit: (...args: Args) => Promise<void>) {
  const [isLoading, setIsLoading] = useState(false);
  // A ref, not state: state (react-hook-form's isSubmitting too) updates only after a render,
  // so it does not stop a second click in the same tick.
  const runningRef = useRef(false);

  const run = async (...args: Args) => {
    if (runningRef.current) return;
    runningRef.current = true;
    setIsLoading(true);
    try {
      await submit(...args);
    } finally {
      setIsLoading(false);
      runningRef.current = false;
    }
  };

  return { isLoading, run };
}
