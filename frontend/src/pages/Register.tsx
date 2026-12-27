import "@/i18n/english/auth";
import { useId, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Trans, useTranslation } from "react-i18next";

import {
  Form,
  FormField,
  FormProblem,
  PasswordInput,
  RequiredNote,
  SubmitButton,
  TurnstileField,
  TurnstileFieldHandle,
  takeTurnstileToken,
  useRefusal,
  ValidationChecklist,
  Requirement,
} from "@/components/forms";
import { ResendVerification } from "@/components/auth/ResendVerification";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { usePasswordChecklist } from "@/hooks/usePasswordChecklist";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { toSupportedLanguage } from "@/i18n";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import {
  buildEmailSchema,
  buildPasswordSchema,
  NAME_REGEX,
  rejudgeConfirmation,
  requireMatchingPasswords,
} from "@/lib/validation";

type RegisterFormData = {
  email: string;
  password: string;
  confirmPassword: string;
  firstName: string;
  lastName: string;
};

const getEmailRequirements = (
  email: string,
  t: (key: string) => string
): Requirement[] => {
  // A dot with at least one character on each side, after the first "@". A regex
  // such as /@.+\..+/ backtracks quadratically on long input; this scan is linear.
  const at = email.indexOf("@");
  return [
    {
      label: t("emailRequirements.hasAt"),
      met: email.includes("@"),
    },
    {
      label: t("emailRequirements.hasDomain"),
      met: at >= 0 && email.slice(at + 2, -1).includes("."),
    },
    {
      label: t("emailRequirements.noSpaces"),
      met: !email.includes(" "),
    },
  ];
};

const Register = () => {
  const { t, i18n } = useTranslation("auth");
  const { t: tCommon } = useTranslation();
  const refusal = useRefusal((error) =>
    describeError(error, tCommon, t("register.errorMessage"))
  );

  // Carries the address and password the user just typed into the
  // check-your-inbox state, so the resend control there can call
  // api.resendVerification without asking the user to type the password
  // again, kept only in this component's state and never persisted.
  const [submitted, setSubmitted] = useState<{ email: string; password: string } | null>(
    null
  );

  useDocumentTitle(submitted ? t("register.checkInboxTitle") : tCommon("pageTitle.register"));

  const turnstileRef = useRef<TurnstileFieldHandle>(null);

  const registerSchema = useMemo(
    () =>
      requireMatchingPasswords(
        z.object({
          email: buildEmailSchema(t)
            .max(255, t("validation.emailMaxLength"))
            .refine((val) => /^[\x20-\x7E]*$/.test(val), {
              error: t("validation.emailAsciiOnly"),
            }),
          password: buildPasswordSchema(t),
          confirmPassword: z.string().min(1, t("validation.passwordRequired")),
          firstName: z
            .string()
            .min(1, t("validation.firstNameRequired"))
            .max(100, t("validation.firstNameMaxLength"))
            .regex(NAME_REGEX, t("validation.nameFormat")),
          lastName: z
            .string()
            .min(1, t("validation.lastNameRequired"))
            .max(100, t("validation.lastNameMaxLength"))
            .regex(NAME_REGEX, t("validation.nameFormat")),
        }),
        "password",
        t
      ),
    [t]
  );

  const form = useForm<RegisterFormData>({
    resolver: zodResolver(registerSchema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { register, handleSubmit, control, formState } = form;
  const { errors } = formState;

  const email = useWatch({ control, name: "email", defaultValue: "" });
  const password = useWatch({ control, name: "password", defaultValue: "" });
  const emailRequirements = getEmailRequirements(email, t);
  // Gone once every requirement is met, and the field must then not name it.
  const emailChecklistId = useId();
  const emailChecklistShown = !!email && !emailRequirements.every((req) => req.met);
  const passwordChecklist = usePasswordChecklist(password, t);

  const { isLoading, run: onSubmit } = useSubmitOnce(async (data: RegisterFormData) => {
    try {
      const token = await takeTurnstileToken(turnstileRef.current);
      await api.register(
        {
          email: data.email,
          password: data.password,
          first_name: data.firstName,
          last_name: data.lastName,
        },
        toSupportedLanguage(i18n.language),
        token
      );
      // 202 identically for a free, unverified, or already-verified address,
      // the "check your inbox" state is the whole flow's success state, there
      // is no user object and no session to move to /projects with.
      setSubmitted({ email: data.email, password: data.password });
    } catch (error) {
      // A token that went out died with the attempt; the next one needs a new one.
      turnstileRef.current?.reset();
      refusal.refuse(error);
    }
  });

  if (submitted) {
    return (
      <AuthLayout screen="check-inbox" title={t("register.checkInboxTitle")}>
        <p className="text-center text-sm text-muted-foreground">
          {t("register.checkInboxMessage", { email: submitted.email })}
        </p>
        <div className="mt-6">
          <ResendVerification email={submitted.email} password={submitted.password} />
        </div>
        <p className="text-center text-sm text-muted-foreground mt-6">
          <Link to="/login" className="text-foreground hover:underline">
            {t("register.backToLogin")}
          </Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t("register.title")}>
      <Form
        state={formState}
        refusal={refusal}
        onSubmit={handleSubmit(onSubmit)}
        className="space-y-4"
      >
        <RequiredNote />

        <div>
          <FormField
            label={`${t("register.email")} *`}
            type="email"
            autoComplete="email"
            placeholder={t("register.emailPlaceholder")}
            // Not `visibleEmailError`: every required field here says on being left that
            // it is missing.
            error={errors.email}
            aria-describedby={emailChecklistShown ? emailChecklistId : undefined}
            required
            {...register("email")}
          />
          <ValidationChecklist
            id={emailChecklistId}
            title={t("emailRequirements.title")}
            requirements={emailRequirements}
            show={emailChecklistShown}
          />
        </div>

        <div>
          <PasswordInput
            label={`${t("register.password")} *`}
            autoComplete="new-password"
            placeholder={t("register.passwordPlaceholder")}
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
          label={`${t("register.confirmPassword")} *`}
          type="password"
          autoComplete="new-password"
          placeholder={t("register.confirmPasswordPlaceholder")}
          error={errors.confirmPassword}
          required
          {...register("confirmPassword")}
        />

        <FormField
          label={`${t("register.firstName")} *`}
          autoComplete="given-name"
          placeholder={t("register.firstNamePlaceholder")}
          error={errors.firstName}
          required
          {...register("firstName")}
        />

        <FormField
          label={`${t("register.lastName")} *`}
          autoComplete="family-name"
          placeholder={t("register.lastNamePlaceholder")}
          error={errors.lastName}
          required
          {...register("lastName")}
        />

        <TurnstileField action="register" ref={turnstileRef} />

        <FormProblem />

        <SubmitButton
          className="w-full"
          isLoading={isLoading}
          loadingText={t("register.creatingAccount")}
        >
          {t("register.createAccount")}
        </SubmitButton>

        <p className="text-center text-sm text-muted-foreground">
          <Trans
            t={t}
            i18nKey="register.legalNotice"
            components={{
              terms: (
                <Link
                  to="/terms"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline underline-offset-4 hover:text-foreground"
                />
              ),
              privacy: (
                <Link
                  to="/privacy"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline underline-offset-4 hover:text-foreground"
                />
              ),
              sr: <span className="sr-only" />,
            }}
          />
        </p>
      </Form>

      <p className="text-center text-sm text-muted-foreground mt-6">
        {t("register.haveAccount")}{" "}
        <Link to="/login" className="text-foreground hover:underline">
          {t("register.signIn")}
        </Link>
      </p>
    </AuthLayout>
  );
};

export default Register;
