import { useErrorToast } from "@/hooks/use-error-toast";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";

interface AuthSubmitMessages {
  successTitle: string;
  successDescription: string;
  errorTitle: string;
  errorFallback: string;
}

export function useAuthSubmit(messages: AuthSubmitMessages) {
  const { toast } = useToast();
  const showError = useErrorToast();

  const { isLoading, run: execute } = useSubmitOnce(
    async (action: () => Promise<void>, onError?: (error: unknown) => boolean) => {
      try {
        await action();
        toast({
          title: messages.successTitle,
          description: messages.successDescription,
        });
        // No redirect here: login() flips the session to authenticated, and
        // GuestRoute then replaces /login with the page the visitor came from (or
        // /projects), so Back never reopens the form.
      } catch (error) {
        // onError lets a caller claim an error it already rendered its own state
        // for (e.g. an unverified-account 403), so the generic toast below does
        // not pile a redundant message on top of it.
        const handled = onError?.(error) ?? false;
        if (!handled) {
          showError(error, messages.errorTitle, messages.errorFallback);
        }
      }
    }
  );

  return { isLoading, execute };
}
