import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  SubmitButton,
  TurnstileField,
  TurnstileFieldHandle,
  takeTurnstileToken,
} from "@/components/forms";
import { toSupportedLanguage } from "@/i18n";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import { TurnstileUnfinishedError } from "@/lib/errors";

interface ResendVerificationProps {
  readonly email: string;
  readonly password: string;
}

type ResendStatus = "idle" | "success" | "error";

/**
 * Resend affordance for a fresh activation link. Only ever rendered where the
 * caller has just collected the account's password (the check-your-inbox
 * state right after registration, or a login blocked by an unverified
 * account). See api.resendVerification, which requires that password too.
 */
export function ResendVerification({ email, password }: ResendVerificationProps) {
  const { t, i18n } = useTranslation("auth");
  const { t: tCommon } = useTranslation();
  const [isLoading, setIsLoading] = useState(false);
  const [status, setStatus] = useState<ResendStatus>("idle");

  const [unfinished, setUnfinished] = useState<TurnstileUnfinishedError | null>(null);

  const turnstileRef = useRef<TurnstileFieldHandle>(null);

  const handleResend = async () => {
    setIsLoading(true);
    try {
      const token = await takeTurnstileToken(turnstileRef.current);
      await api.resendVerification(email, password, toSupportedLanguage(i18n.language), token);
      setStatus("success");
    } catch (error) {
      setUnfinished(error instanceof TurnstileUnfinishedError ? error : null);
      setStatus("error");
    } finally {
      setIsLoading(false);
      // Unlike the three auth pages, this control stays on screen whatever happened:
      // after a failure for the retry it invites, after a success so a second link can
      // be asked for. A request that went out spent its token either way, so both paths
      // have to earn a fresh one or the next send is refused for a reason nobody can act on.
      turnstileRef.current?.reset();
    }
  };

  return (
    <div className="space-y-2 text-center">
      <TurnstileField action="resend_verification" ref={turnstileRef} />
      <SubmitButton
        type="button"
        variant="outline"
        className="w-full"
        isLoading={isLoading}
        loadingText={t("resendVerification.sending")}
        onClick={handleResend}
      >
        {t("resendVerification.action")}
      </SubmitButton>
      {status === "success" && (
        <output className="block text-sm text-success">
          {t("resendVerification.success")}
        </output>
      )}
      {status === "error" && (
        <p role="alert" className="text-sm text-destructive">
          {unfinished
            ? describeError(unfinished, tCommon, t("resendVerification.error"))
            : t("resendVerification.error")}
        </p>
      )}
    </div>
  );
}
