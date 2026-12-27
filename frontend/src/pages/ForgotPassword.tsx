import "@/i18n/english/auth";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";

import {
  Form,
  FormField,
  FormProblem,
  SubmitButton,
  TurnstileField,
  TurnstileFieldHandle,
  takeTurnstileToken,
  useRefusal,
} from "@/components/forms";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { toSupportedLanguage } from "@/i18n";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import {
  isRateLimited,
  isTurnstileRefusal,
  isBrowserOffline,
  NetworkError,
  TurnstileUnfinishedError,
} from "@/lib/errors";
import { buildEmailSchema, visibleEmailError } from "@/lib/validation";

type ForgotPasswordFormData = {
  email: string;
};

const ForgotPassword = () => {
  const { t, i18n } = useTranslation("auth");
  const { t: tCommon } = useTranslation();

  const refusal = useRefusal((error) =>
    describeError(error, tCommon, tCommon("errors.turnstileRefused"))
  );
  const [submitted, setSubmitted] = useState(false);
  useDocumentTitle(
    submitted ? t("forgotPassword.successTitle") : tCommon("pageTitle.forgotPassword")
  );

  const turnstileRef = useRef<TurnstileFieldHandle>(null);

  const schema = useMemo(
    () =>
      z.object({
        email: buildEmailSchema(t),
      }),
    [t]
  );

  const { register, handleSubmit, formState } = useForm<ForgotPasswordFormData>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { errors, isSubmitted } = formState;

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: ForgotPasswordFormData) => {
    if (isBrowserOffline()) {
      refusal.refuse(new NetworkError());
      return;
    }
    try {
      const token = await takeTurnstileToken(turnstileRef.current);
      await api.forgotPassword(data.email, toSupportedLanguage(i18n.language), token);
      setSubmitted(true);
    } catch (error) {
      // A refused bot check and a 429 are the failures this screen must not hide.
      // Both are decided before the address is ever looked at (the bot check, then
      // the per-IP limiter), so saying them out loud reveals nothing about whether an
      // account exists — while the confirmation panel would claim a link is on its
      // way when nothing was sent, and unmount the widget, so the user could not even
      // earn a fresh challenge to retry with. The bot check runs before the limiter,
      // so after a 429 its token may already be spent too. A widget that handed over
      // no token belongs here as well: nothing was sent.
      if (
        error instanceof TurnstileUnfinishedError ||
        isTurnstileRefusal(error) ||
        isRateLimited(error)
      ) {
        turnstileRef.current?.reset();
        refusal.refuse(error);
        return;
      }
      // Everything else is swallowed on purpose: the screen must look identical
      // whether or not the address exists, mirroring the backend's 202-always answer.
      // That includes a 5xx or a dropped connection, since the registered-address
      // branch does writes the unknown-address one skips, so a server fault can be
      // specific to real accounts. For the same reason a page the person has left says
      // nothing of it (no `tellIfGone`): a success says nothing there either.
      // A browser that is offline is no such failure and is answered above, before anything
      // is sent: nothing reaches the server, so every address gets the same answer.
      setSubmitted(true);
    }
  });

  if (submitted) {
    return (
      <AuthLayout screen="sent" title={t("forgotPassword.successTitle")}>
        <p className="text-center text-sm text-muted-foreground">
          {t("forgotPassword.successMessage")}
        </p>
        <p className="text-center text-sm text-muted-foreground mt-6">
          <Link to="/login" className="text-foreground hover:underline">
            {t("forgotPassword.backToLogin")}
          </Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t("forgotPassword.title")}>
      <p className="text-sm text-muted-foreground mb-4">
        {t("forgotPassword.description")}
      </p>
      <Form
        state={formState}
        refusal={refusal}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
      >
        <FormField
          label={t("forgotPassword.email")}
          type="email"
          autoComplete="email"
          placeholder={t("forgotPassword.emailPlaceholder")}
          error={visibleEmailError(errors.email, isSubmitted)}
          required
          {...register("email")}
        />

        <TurnstileField action="password_reset" ref={turnstileRef} />

        <FormProblem />

        <SubmitButton
          className="w-full"
          isLoading={isLoading}
          loadingText={t("forgotPassword.submitting")}
        >
          {t("forgotPassword.submit")}
        </SubmitButton>
      </Form>

      <p className="text-center text-sm text-muted-foreground mt-6">
        <Link to="/login" className="text-foreground hover:underline">
          {t("forgotPassword.backToLogin")}
        </Link>
      </p>
    </AuthLayout>
  );
};

export default ForgotPassword;
