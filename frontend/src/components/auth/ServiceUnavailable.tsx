import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle } from "lucide-react";
import { SubmitButton } from "@/components/forms/SubmitButton";
import { useFocusHandover } from "@/hooks/use-focus-handover";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { isBrowserOffline } from "@/lib/errors";

interface ServiceUnavailableProps {
  /** How many session checks have failed so far. */
  readonly failedChecks: number;
  /** Checks the session again and resolves to whether it found out. */
  readonly onRetry: () => Promise<boolean>;
}

/** The words for one failed check. They stay as they are when the connection changes after it. */
function FailedCheck({ again }: { readonly again: boolean }) {
  const { t } = useTranslation();
  const [offline] = useState(isBrowserOffline);
  const cause = again ? t("errors.serviceStillUnavailable") : t("errors.serviceUnavailable");

  return (
    <p className="text-muted-foreground max-w-sm">{offline ? t("errors.offline") : cause}</p>
  );
}

/**
 * Shown by ProtectedRoute instead of a redirect when the session probe fails
 * with a network/server error: the user's login state is simply unknown, so
 * bouncing them to /login could sign out someone who is actually logged in.
 */
export function ServiceUnavailable({ failedChecks, onRetry }: ServiceUnavailableProps) {
  const { t: tCommon } = useTranslation();
  const ref = useRef<HTMLElement>(null);
  useFocusHandover(ref);
  const [failuresAtFirst] = useState(failedChecks);
  // After a check that found out, this panel stays until the page has loaded, unless a later
  // check fails meanwhile.
  const [leavingAt, setLeavingAt] = useState<number | null>(null);
  const { isLoading, run: handleRetry } = useSubmitOnce(async () => {
    if (await onRetry()) setLeavingAt(failedChecks);
  });

  return (
    <main
      ref={ref}
      id="main-content"
      tabIndex={-1}
      className="min-h-screen flex flex-col items-center justify-center gap-4 p-6 text-center"
    >
      <AlertTriangle className="icon-lg text-muted-foreground" />
      {/* The alert holds the message alone, so that the button's change of label is not read
          with it. The key makes each failed check a new node in it, which is announced again. */}
      <div role="alert">
        <FailedCheck key={failedChecks} again={failedChecks > failuresAtFirst} />
      </div>
      <SubmitButton
        type="button"
        isLoading={isLoading || leavingAt === failedChecks}
        loadingText={tCommon("errors.retrying")}
        onClick={() => void handleRetry()}
      >
        {tCommon("errors.retry")}
      </SubmitButton>
    </main>
  );
}
