import "@/i18n/english/auth";
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";

import {
  Form,
  FormProblem,
  PasswordInput,
  SubmitButton,
  useRefusal,
} from "@/components/forms";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import { ForbiddenError, HttpError, isRateLimited } from "@/lib/errors";
import { toSupportedLanguage } from "@/i18n";

type VerifyEmailFormData = {
  password: string;
};

const VerifyEmail = () => {
  const { t, i18n } = useTranslation("auth");
  const { t: tCommon } = useTranslation();
  useDocumentTitle(tCommon("pageTitle.verifyEmail"));

  const [searchParams] = useSearchParams();
  const token = searchParams.get("token");
  const navigate = useNavigate();
  const { toast } = useToast();
  // A wrong password and an unusable link have their own places on the page, so their words here are
  // for the toast. A lockout has words of its own on this page: the link still works.
  const refusal = useRefusal((error) => {
    if (error instanceof ForbiddenError) return t("verifyEmail.wrongPassword");
    if (error instanceof HttpError && error.status === 400) return t("verifyEmail.invalidLink");
    if (isRateLimited(error)) return t("verifyEmail.lockedOut");
    return describeError(error, tCommon, t("verifyEmail.errorMessage"));
  });
  const [linkUnusable, setLinkUnusable] = useState(false);

  const schema = useMemo(
    () =>
      z.object({
        password: z.string().min(1, t("validation.passwordRequired")),
      }),
    [t]
  );

  const { register, handleSubmit, setError, formState } = useForm<VerifyEmailFormData>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { errors } = formState;

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: VerifyEmailFormData) => {
    /* v8 ignore next -- defensive fallback: the form (and so this handler)
       only renders once the missing-token early return below has already
       ruled out a null token */
    if (!token) return;
    try {
      // i18n.language can still carry a region ("cs-CZ") or point at a language
      // resources exist for on the wire but not in api/schemas' Literal["en",
      // "cs"]. toSupportedLanguage is the shared clamp; see its doc comment for
      // why init's supportedLngs alone does not remove the need for it.
      const language = toSupportedLanguage(i18n.language);
      await api.verifyEmail(token, data.password, language);
      toast({
        title: t("verifyEmail.successTitle"),
        description: t("verifyEmail.successMessage"),
      });
      navigate("/login");
    } catch (error) {
      // The three failure modes the backend distinguishes for this endpoint, each
      // needing its own recovery (see api/routes/auth.py:verify_email): a wrong
      // password keeps the link and form so the user can retry; an unusable link
      // (unknown, expired, already used, or already verified) cannot succeed on
      // retry, so the form is replaced; a lockout is temporary, so the form stays.
      if (refusal.tellIfGone(error)) return;
      if (error instanceof ForbiddenError) {
        setError("password", { type: "server" });
      } else if (error instanceof HttpError && error.status === 400) {
        setLinkUnusable(true);
      } else {
        refusal.refuse(error);
      }
    }
  });

  if (!token) {
    return (
      <AuthLayout title={t("verifyEmail.title")}>
        <p className="text-center text-sm text-muted-foreground">
          {t("verifyEmail.missingToken")}
        </p>
        <p className="text-center text-sm text-muted-foreground mt-6">
          <Link to="/login" className="text-foreground hover:underline">
            {t("verifyEmail.goToLogin")}
          </Link>
        </p>
      </AuthLayout>
    );
  }

  if (linkUnusable) {
    return (
      <AuthLayout screen="invalid-link" title={t("verifyEmail.title")}>
        <p role="alert" className="text-center text-sm text-destructive">
          {t("verifyEmail.invalidLink")}
        </p>
        <p className="text-center text-sm text-muted-foreground mt-6">
          <Link to="/login" className="text-foreground hover:underline">
            {t("verifyEmail.goToLogin")}
          </Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t("verifyEmail.title")}>
      <Form
        state={formState}
        refusal={refusal}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
      >
        <PasswordInput
          label={t("verifyEmail.password")}
          autoComplete="current-password"
          placeholder={t("verifyEmail.passwordPlaceholder")}
          error={
            errors.password?.type === "server"
              ? { ...errors.password, message: t("verifyEmail.wrongPassword") }
              : errors.password
          }
          required
          {...register("password")}
        />

        <FormProblem />

        {/* The lockout state deliberately leaves the button enabled: it is the one
            failure the user recovers from by doing exactly what the message says,
            and disabling the control would leave a page reload as the only way
            back. An early retry just gets another 429, which costs nothing. */}
        <SubmitButton
          className="w-full"
          isLoading={isLoading}
          loadingText={t("verifyEmail.submitting")}
        >
          {t("verifyEmail.submit")}
        </SubmitButton>
      </Form>
    </AuthLayout>
  );
};

export default VerifyEmail;
