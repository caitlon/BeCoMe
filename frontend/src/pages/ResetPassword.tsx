import "@/i18n/english/auth";
import { useMemo } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";

import {
  Form,
  FormField,
  FormProblem,
  PasswordInput,
  SubmitButton,
  useRefusal,
  ValidationChecklist,
} from "@/components/forms";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { usePasswordChecklist } from "@/hooks/usePasswordChecklist";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";
import { useAuth } from "@/contexts/AuthContext";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import { HttpError } from "@/lib/errors";
import {
  buildPasswordSchema,
  rejudgeConfirmation,
  requireMatchingPasswords,
} from "@/lib/validation";

type ResetPasswordFormData = {
  password: string;
  confirmPassword: string;
};

// The API answers an invalid, expired or already used token with one opaque 400. Blaming the
// link for anything else sends the user off to request a new one for nothing.
const isBadLink = (error: unknown) => error instanceof HttpError && error.status === 400;

const ResetPassword = () => {
  const { t } = useTranslation("auth");
  const { t: tCommon } = useTranslation();
  useDocumentTitle(tCommon("pageTitle.resetPassword"));

  const [searchParams] = useSearchParams();
  const token = searchParams.get("token");
  const navigate = useNavigate();
  const { refreshUser } = useAuth();
  const { toast } = useToast();
  const refusal = useRefusal((error, inToast) => {
    if (!isBadLink(error)) return describeError(error, tCommon, t("resetPassword.errorMessage"));
    // No link in a toast: in the dark theme its white on red stays under 4.5:1.
    if (inToast) return t("resetPassword.errorInvalidToken");
    return (
      <>
        {t("resetPassword.errorInvalidToken")}{" "}
        <Link to="/forgot-password" className="underline underline-offset-4">
          {t("resetPassword.requestNewLink")}
        </Link>
      </>
    );
  });

  const schema = useMemo(
    () =>
      requireMatchingPasswords(
        z.object({
          password: buildPasswordSchema(t),
          confirmPassword: z.string().min(1, t("validation.passwordRequired")),
        }),
        "password",
        t
      ),
    [t]
  );

  const form = useForm<ResetPasswordFormData>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { register, handleSubmit, control, formState } = form;
  const { errors } = formState;

  const password = useWatch({ control, name: "password", defaultValue: "" });
  const passwordChecklist = usePasswordChecklist(password, t);

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: ResetPasswordFormData) => {
    if (!token) return;
    try {
      await api.resetPassword(token, data.password);
      toast({
        title: t("resetPassword.successTitle"),
        description: t("resetPassword.successMessage"),
      });
      // The server ended every session of this user; /login is a guest route and
      // would bounce a client that still reads as signed in.
      await refreshUser();
      navigate("/login");
    } catch (error) {
      // A bad link stays bad whatever is typed next, so that answer waits for the next submit.
      refusal.refuse(error, { untilSubmit: isBadLink(error) });
    }
  });

  if (!token) {
    return (
      <AuthLayout title={t("resetPassword.title")}>
        <p className="text-center text-sm text-muted-foreground">
          {t("resetPassword.missingToken")}
        </p>
        <p className="text-center text-sm text-muted-foreground mt-6">
          <Link
            to="/forgot-password"
            className="text-foreground hover:underline"
          >
            {t("resetPassword.requestNewLink")}
          </Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t("resetPassword.title")}>
      <Form
        state={formState}
        refusal={refusal}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
      >
        <div>
          <PasswordInput
            label={t("resetPassword.password")}
            autoComplete="new-password"
            placeholder={t("resetPassword.passwordPlaceholder")}
            error={errors.password}
            aria-describedby={passwordChecklist.shown ? passwordChecklist.id : undefined}
            required
            {...register("password", rejudgeConfirmation(form))}
          />
          <ValidationChecklist
            id={passwordChecklist.id}
            title={t("passwordRequirements.title")}
            requirements={passwordChecklist.requirements}
            show={passwordChecklist.shown}
          />
        </div>

        <FormField
          label={t("resetPassword.confirmPassword")}
          type="password"
          autoComplete="new-password"
          placeholder={t("resetPassword.confirmPasswordPlaceholder")}
          error={errors.confirmPassword}
          required
          {...register("confirmPassword")}
        />

        <FormProblem />

        <SubmitButton
          className="w-full"
          isLoading={isLoading}
          loadingText={t("resetPassword.submitting")}
        >
          {t("resetPassword.submit")}
        </SubmitButton>
      </Form>
    </AuthLayout>
  );
};

export default ResetPassword;
