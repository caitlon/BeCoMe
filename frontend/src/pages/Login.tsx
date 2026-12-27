import "@/i18n/english/auth";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";

import {
  Form,
  FormField,
  FormProblem,
  PasswordInput,
  SubmitButton,
  TurnstileField,
  TurnstileFieldHandle,
  takeTurnstileToken,
  useRefusal,
} from "@/components/forms";
import { ResendVerification } from "@/components/auth/ResendVerification";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useAuth } from "@/contexts/AuthContext";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { describeError } from "@/lib/errorMessages";
import { ForbiddenError, isTurnstileRefusal } from "@/lib/errors";
import { buildEmailSchema, visibleEmailError } from "@/lib/validation";

type LoginFormData = {
  email: string;
  password: string;
};

// Two unrelated refusals answer 403 on this route, and only one of them is about the account. A
// bot check refused while Cloudflare's siteverify is unreachable refuses every sign-in, so claiming
// it here would tell every user that their long-verified account is unconfirmed, and send them to a
// resend flow that is guarded by the same check. A refused bot check is itself a ForbiddenError, so
// it has to be ruled out by name. A test covers this. Everything else 403 is an unverified account,
// including a 403 with no code at all, which is what an API deployed before the code existed answers.
const isUnverified = (error: unknown) =>
  error instanceof ForbiddenError && !isTurnstileRefusal(error);

const Login = () => {
  const { t } = useTranslation("auth");
  const { t: tCommon } = useTranslation();
  const { login } = useAuth();
  const { toast } = useToast();
  const refusal = useRefusal((error) =>
    isUnverified(error)
      ? t("login.notVerifiedTitle")
      : describeError(error, tCommon, t("login.errorMessage"))
  );

  // The page that usually follows a sign-in, fetched while the form is being filled in. A failure is
  // left to the router's lazy page, which asks for the chunk again (lib/lazy-page.ts).
  useEffect(() => {
    import("./Projects").catch(() => {});
  }, []);

  // Set on a 403 (account not verified yet); carries the credentials the user
  // just typed so the resend control below does not have to ask again.
  const [notVerified, setNotVerified] = useState<{ email: string; password: string } | null>(
    null
  );

  useDocumentTitle(notVerified ? t("login.notVerifiedTitle") : tCommon("pageTitle.login"));

  const turnstileRef = useRef<TurnstileFieldHandle>(null);

  const loginSchema = useMemo(
    () =>
      z.object({
        email: buildEmailSchema(t),
        password: z.string().min(1, t("validation.passwordRequired")),
      }),
    [t]
  );

  const { register, handleSubmit, formState } = useForm<LoginFormData>({
    resolver: zodResolver(loginSchema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { errors, isSubmitted } = formState;

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: LoginFormData) => {
    try {
      const token = await takeTurnstileToken(turnstileRef.current);
      await login(data.email, data.password, token);
      toast({ title: t("login.successTitle"), description: t("login.successMessage") });
      // No redirect here: login() flips the session to authenticated, and
      // GuestRoute then replaces /login with the page the visitor came from (or
      // /projects), so Back never reopens the form.
    } catch (error) {
      // A token that went out was spent on the attempt that just failed. Without a fresh
      // one every retry on this page would be refused for a reason that has nothing
      // to do with the credentials the user is correcting.
      turnstileRef.current?.reset();
      if (refusal.tellIfGone(error)) return;
      if (isUnverified(error)) {
        // Not a login failure to explain with the generic answer: it has its own recovery path
        // (resend below), so render that instead. A refused bot check is left to the form's
        // answer, and the widget has just been reset, so there is a fresh challenge to try with.
        setNotVerified({ email: data.email, password: data.password });
        return;
      }
      refusal.refuse(error);
    }
  });

  if (notVerified) {
    return (
      <AuthLayout screen="not-verified" title={t("login.notVerifiedTitle")}>
        <p className="text-center text-sm text-muted-foreground">
          {t("login.notVerifiedMessage")}
        </p>
        <div className="mt-6">
          <ResendVerification email={notVerified.email} password={notVerified.password} />
        </div>
        <p className="text-center text-sm mt-6">
          <button
            type="button"
            className="text-foreground hover:underline"
            onClick={() => setNotVerified(null)}
          >
            {t("login.backToSignIn")}
          </button>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t("login.title")}>
      <Form
        state={formState}
        refusal={refusal}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
      >
        <FormField
          label={t("login.email")}
          type="email"
          autoComplete="email"
          placeholder={t("login.emailPlaceholder")}
          error={visibleEmailError(errors.email, isSubmitted)}
          required
          {...register("email")}
        />

        <PasswordInput
          label={t("login.password")}
          autoComplete="current-password"
          placeholder={t("login.passwordPlaceholder")}
          error={errors.password}
          required
          {...register("password")}
        />

        <div className="text-right -mt-2">
          <Link
            to="/forgot-password"
            className="text-sm text-muted-foreground hover:underline"
          >
            {t("login.forgotPassword")}
          </Link>
        </div>

        <TurnstileField action="login" ref={turnstileRef} />

        <FormProblem />

        <SubmitButton
          className="w-full"
          isLoading={isLoading}
          loadingText={t("login.signingIn")}
        >
          {t("login.signIn")}
        </SubmitButton>
      </Form>

      <p className="text-center text-sm text-muted-foreground mt-6">
        {t("login.noAccount")}{" "}
        <Link to="/register" className="text-foreground hover:underline">
          {t("login.createOne")}
        </Link>
      </p>
    </AuthLayout>
  );
};

export default Login;
