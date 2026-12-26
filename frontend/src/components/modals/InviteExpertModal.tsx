import { useState, useMemo } from "react";
import { flushSync } from "react-dom";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";
import { Check, Info } from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Form } from "@/components/forms/Form";
import { FormField } from "@/components/forms/FormField";
import { FormProblem } from "@/components/forms/FormProblem";
import { RequiredNote } from "@/components/forms/RequiredNote";
import { SubmitButton } from "@/components/forms/SubmitButton";
import { useRefusal } from "@/components/forms/useRefusal";
import { api } from "@/lib/api";
import { buildEmailSchema, visibleEmailError } from "@/lib/validation";
import { describeError } from "@/lib/errorMessages";
import { useSubmitOnce } from "@/hooks/use-submit-once";

type InviteFormData = {
  email: string;
};

interface InviteExpertModalProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly projectId?: string;
  readonly projectName?: string;
}

export function InviteExpertModal({
  open,
  onOpenChange,
  projectId,
  projectName,
}: InviteExpertModalProps) {
  const { t } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const refusal = useRefusal((error) => describeError(error, tCommon, t("invite.errorMessage")));
  const [isSuccess, setIsSuccess] = useState(false);

  const inviteSchema = useMemo(
    () =>
      z.object({
        email: buildEmailSchema(
          t,
          "invite.validation.emailInvalid",
          "invite.validation.emailRequired"
        ),
      }),
    [t]
  );

  const { register, handleSubmit, reset, setFocus, formState } = useForm<InviteFormData>({
    resolver: zodResolver(inviteSchema),
    mode: "onTouched",
    shouldFocusError: false,
  });
  const { errors, isSubmitted } = formState;

  const handleClose = () => {
    // The dialog stays mounted, and the answer to one opening is not the next one's.
    refusal.clear();
    onOpenChange(false);
    setTimeout(() => {
      setIsSuccess(false);
      reset();
    }, 200);
  };

  const { isLoading, run: invite } = useSubmitOnce(async (id: string, email: string) => {
    try {
      await api.inviteExpert(id, email);
      setIsSuccess(true);
    } catch (error) {
      refusal.refuse(error);
    }
  });

  const onSubmit = async (data: InviteFormData) => {
    if (!projectId) return;
    await invite(projectId, data.email);
  };

  const handleInviteAnother = () => {
    reset();
    // The field has to be in the page before it can take the focus.
    flushSync(() => setIsSuccess(false));
    setFocus("email");
  };

  if (isSuccess) {
    return (
      <Dialog open={open} onOpenChange={handleClose}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader className="text-center">
            <div className="w-12 h-12 rounded-full bg-success/10 flex items-center justify-center mx-auto mb-4">
              <Check className="icon-md text-success" />
            </div>
            <DialogTitle className="font-display text-xl font-normal">
              {t("invite.title")}
            </DialogTitle>
            <DialogDescription className="text-lg font-medium">
              {t("invite.successTitle")}
            </DialogDescription>
            <p className="text-sm text-muted-foreground">
              {t("invite.successDescription")}
            </p>
          </DialogHeader>

          <div className="flex justify-end gap-3">
            <Button variant="outline" onClick={handleInviteAnother}>
              {t("invite.inviteAnother")}
            </Button>
            <Button onClick={handleClose}>{t("invite.done")}</Button>
          </div>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Dialog open={open} onOpenChange={isLoading ? undefined : handleClose}>
      <DialogContent closeDisabled={isLoading} className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">
            {t("invite.title")}
          </DialogTitle>
          <DialogDescription className="text-sm text-muted-foreground">
            {t("invite.inviteTo")}{" "}
            <span className="font-medium text-foreground">{projectName}</span>
          </DialogDescription>
        </DialogHeader>

        <Form
          state={formState}
          refusal={refusal}
          onSubmit={handleSubmit(onSubmit)}
          className="space-y-4"
        >
          <RequiredNote />

          <FormField
            label={`${t("invite.email")} *`}
            type="email"
            placeholder={t("invite.emailPlaceholder")}
            error={visibleEmailError(errors.email, isSubmitted)}
            required
            {...register("email")}
          />

          <div className="flex items-start gap-2 text-xs text-muted-foreground bg-muted p-3 rounded-lg">
            <Info className="icon-sm shrink-0 mt-0.5" />
            <p>{t("invite.info")}</p>
          </div>

          <FormProblem />

          <div className="flex justify-end gap-3 pt-2">
            <Button type="button" variant="outline" onClick={handleClose} disabled={isLoading}>
              {t("invite.cancel")}
            </Button>
            <SubmitButton isLoading={isLoading} loadingText={t("invite.inviting")}>
              {t("invite.invite")}
            </SubmitButton>
          </div>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
