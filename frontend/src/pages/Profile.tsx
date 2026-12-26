import "@/i18n/english/profile";
import "@/i18n/english/auth";
import { useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import * as z from "zod";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { Loader2, AlertTriangle, Camera, Trash2, Download } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { PageSpinner } from "@/components/PageSpinner";
import { PageShell } from "@/components/layout/PageShell";
import { AssistantProfileSlot } from "@/components/assistant";
import { DeleteAccountDialog } from "@/components/modals/DeleteAccountDialog";
import { DeleteConfirmModal } from "@/components/modals/DeleteConfirmModal";
import {
  Form,
  FormField,
  FormProblem,
  PasswordInput,
  RequiredNote,
  SubmitButton,
  useRefusal,
  ValidationChecklist,
} from "@/components/forms";
import { useAuth } from "@/contexts/AuthContext";
import { api } from "@/lib/api";
import { isCurrentPasswordIncorrect } from "@/lib/errors";
import { describeError } from "@/lib/errorMessages";
import { downloadJson } from "@/lib/download";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useToast } from "@/hooks/use-toast";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { usePasswordChecklist } from "@/hooks/usePasswordChecklist";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import {
  buildPasswordSchema,
  NAME_REGEX,
  rejudgeConfirmation,
  requireMatchingPasswords,
} from "@/lib/validation";
import { fullName, initials } from "@/lib/names";

interface ProfileFormData {
  firstName: string;
  lastName: string;
}

interface PasswordFormData {
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
}

const Profile = () => {
  const { t } = useTranslation("profile");
  const { t: tCommon } = useTranslation();
  const { t: tAuth } = useTranslation("auth");
  const { user, refreshUser, setCurrentUser, logout } = useAuth();
  useDocumentTitle(tCommon("pageTitle.profile"));
  const { toast } = useToast();
  const showError = useErrorToast();
  const navigate = useNavigate();

  // Profile form
  const profileSchema = useMemo(
    () =>
      z.object({
        firstName: z
          .string()
          .min(1, tAuth("validation.firstNameRequired"))
          .max(100, tAuth("validation.firstNameMaxLength"))
          .regex(NAME_REGEX, tAuth("validation.nameFormat")),
        // Optional on this form: the API accepts a user with no surname.
        lastName: z
          .string()
          .max(100, tAuth("validation.lastNameMaxLength"))
          .regex(NAME_REGEX, tAuth("validation.nameFormat"))
          .or(z.literal("")),
      }),
    [tAuth]
  );

  const profileForm = useForm<ProfileFormData>({
    resolver: zodResolver(profileSchema),
    mode: "onTouched",
    shouldFocusError: false,
    defaultValues: {
      firstName: user?.first_name ?? "",
      lastName: user?.last_name ?? "",
    },
  });

  const profileRefusal = useRefusal((error) =>
    describeError(error, tCommon, t("toast.updateFailed"))
  );

  // Password form
  const passwordSchema = useMemo(
    () =>
      requireMatchingPasswords(
        z.object({
          currentPassword: z.string().min(1, tAuth("validation.passwordRequired")),
          newPassword: buildPasswordSchema(tAuth),
          confirmPassword: z.string().min(1, tAuth("validation.passwordRequired")),
        }),
        "newPassword",
        tAuth
      ),
    [tAuth]
  );

  const passwordForm = useForm<PasswordFormData>({
    resolver: zodResolver(passwordSchema),
    mode: "onTouched",
    shouldFocusError: false,
    defaultValues: { currentPassword: "", newPassword: "", confirmPassword: "" },
  });

  const passwordRefusal = useRefusal((error) =>
    describeError(error, tCommon, t("toast.passwordFailed"))
  );

  const newPassword = useWatch({
    control: passwordForm.control,
    name: "newPassword",
    defaultValue: "",
  });
  const passwordChecklist = usePasswordChecklist(newPassword, tAuth);

  // Delete account
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);

  // Data export (GDPR Article 20)
  const [isExporting, setIsExporting] = useState(false);

  // Photo upload
  const [isUploadingPhoto, setIsUploadingPhoto] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadButtonRef = useRef<HTMLButtonElement>(null);
  const [photoModalOpen, setPhotoModalOpen] = useState(false);

  const MAX_FILE_SIZE = 5 * 1024 * 1024; // 5 MB

  const handlePhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    /* v8 ignore next */
    if (!file) return;

    // Client-side size validation for immediate feedback
    if (file.size > MAX_FILE_SIZE) {
      toast({
        title: t("toast.error"),
        description: t("toast.photoTooLarge"),
        variant: "destructive",
      });
      /* v8 ignore next */
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }

    setIsUploadingPhoto(true);
    try {
      const { id, photo_url } = await api.uploadPhoto(file);
      setCurrentUser({ id, photo_url });
      toast({ title: t("toast.photoUpdated") });
    } catch (error) {
      showError(error, t("toast.error"), t("toast.photoFailed"));
    } finally {
      setIsUploadingPhoto(false);
      /* v8 ignore next */
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleDeletePhoto = async () => {
    /* v8 ignore next -- defensive guard: only a signed-in page asks */
    if (!user) return;
    try {
      await api.deletePhoto();
      setCurrentUser({ id: user.id, photo_url: null });
      setPhotoModalOpen(false);
      toast({ title: t("toast.photoDeleted") });
    } catch {
      toast({
        title: t("toast.error"),
        description: t("toast.photoDeleteFailed"),
        variant: "destructive",
      });
    }
  };

  const { isLoading: isSavingProfile, run: saveProfile } = useSubmitOnce(
    async (data: ProfileFormData) => {
      try {
        const saved = await api.updateCurrentUser({
          first_name: data.firstName,
          last_name: data.lastName || undefined,
        });
        // Only what this form writes: the answer can be older than a photo changed meanwhile.
        setCurrentUser({ id: saved.id, first_name: saved.first_name, last_name: saved.last_name });
        // The page is not mounted anew, so the form has to be given what the server kept. A field
        // edited since the save was pressed keeps the newer text.
        const kept = { firstName: saved.first_name, lastName: saved.last_name ?? "" };
        for (const field of ["firstName", "lastName"] as const) {
          if (profileForm.getValues(field) === data[field]) {
            profileForm.resetField(field, { defaultValue: kept[field] });
          }
        }
        toast({ title: t("toast.profileUpdated") });
      } catch (error) {
        profileRefusal.refuse(error);
      }
    }
  );

  const { isLoading: isChangingPassword, run: changePassword } = useSubmitOnce(
    async (data: PasswordFormData) => {
      try {
        await api.changePassword({
          current_password: data.currentPassword,
          new_password: data.newPassword,
        });
        passwordForm.reset();
        toast({
          title: t("toast.passwordUpdated"),
          description: t("toast.passwordUpdatedSignedOut"),
        });
        // The change revoked every session, this one included. Probing it now sends the
        // user to sign in quietly, instead of on their next request with "Session expired".
        await refreshUser();
      } catch (error) {
        // A wrong current password stands at its field, which a page that has gone cannot show.
        if (passwordRefusal.tellIfGone(error)) return;
        if (isCurrentPasswordIncorrect(error)) {
          passwordForm.setError("currentPassword", { type: "server" });
        } else {
          passwordRefusal.refuse(error);
        }
      }
    }
  );

  const handleExportData = async () => {
    setIsExporting(true);
    try {
      const data = await api.exportData();
      const today = new Date().toISOString().slice(0, 10);
      downloadJson(data, `become-data-export-${today}.json`);
      toast({ title: t("dataExport.success") });
    } catch (error) {
      showError(error, t("toast.error"), t("dataExport.error"));
    } finally {
      setIsExporting(false);
    }
  };

  const handleAccountDeleted = async () => {
    try {
      await logout();
    } catch {
      // The account no longer exists once we reach here, so there is nothing
      // left to retry sign-out for. Continue to the success flow regardless.
      // Letting this reject would surface as "Account deletion failed" to a
      // user whose account was, in fact, already deleted.
    }
    navigate("/");
    toast({ title: t("toast.accountDeleted") });
  };

  if (!user) {
    return (
      <PageShell variant="centered">
        <PageSpinner />
      </PageShell>
    );
  }

  return (
    <PageShell>
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="max-w-lg mx-auto space-y-8"
        >
          {/* Profile Header */}
          <div className="text-center">
            <div className="relative inline-block mb-4">
              <Avatar className="h-24 w-24">
                {user.photo_url && <AvatarImage src={user.photo_url} alt={user.first_name} />}
                <AvatarFallback className="text-2xl">{initials(user.first_name, user.last_name)}</AvatarFallback>
              </Avatar>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/gif,image/webp"
                className="hidden"
                aria-label={t("photo.label")}
                onChange={handlePhotoUpload}
              />
              <div className="absolute -bottom-2 left-1/2 -translate-x-1/2 flex gap-1">
                <Button
                  ref={uploadButtonRef}
                  size="icon"
                  variant="secondary"
                  // Not disabled while uploading, which would drop the focus.
                  className="h-8 w-8 rounded-full aria-disabled:pointer-events-none aria-disabled:opacity-50"
                  onClick={() => {
                    if (!isUploadingPhoto) fileInputRef.current?.click();
                  }}
                  aria-disabled={isUploadingPhoto || undefined}
                  aria-label={t("photo.upload")}
                >
                  {isUploadingPhoto ? (
                    <Loader2 className="icon-sm animate-spin" />
                  ) : (
                    <Camera className="icon-sm" />
                  )}
                </Button>
                {user.photo_url && (
                  <Button
                    size="icon"
                    variant="destructive"
                    className="h-8 w-8 rounded-full aria-disabled:pointer-events-none aria-disabled:opacity-50"
                    // A deletion can be answered before an upload that the server took first,
                    // and the page would then show a photo the server no longer holds.
                    onClick={() => {
                      if (!isUploadingPhoto) setPhotoModalOpen(true);
                    }}
                    aria-disabled={isUploadingPhoto || undefined}
                    aria-label={t("photo.delete")}
                  >
                    <Trash2 className="icon-sm" />
                  </Button>
                )}
              </div>
            </div>
            <h1 className="text-app-title wrap-anywhere">
              {fullName(user.first_name, user.last_name)}
            </h1>
            <p className="text-muted-foreground wrap-anywhere">{user.email}</p>
          </div>

          {/* Edit Profile */}
          <Card>
            <CardHeader>
              <CardTitle>{t("editProfile.title")}</CardTitle>
            </CardHeader>
            <CardContent>
              <Form
                state={profileForm.formState}
                refusal={profileRefusal}
                onSubmit={profileForm.handleSubmit(saveProfile)}
                className="space-y-4"
              >
                <RequiredNote />

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <FormField
                    label={`${t("editProfile.firstName")} *`}
                    autoComplete="given-name"
                    error={profileForm.formState.errors.firstName}
                    required
                    {...profileForm.register("firstName")}
                  />
                  <FormField
                    label={t("editProfile.lastName")}
                    autoComplete="family-name"
                    error={profileForm.formState.errors.lastName}
                    {...profileForm.register("lastName")}
                  />
                </div>

                <FormProblem />

                <SubmitButton
                  className="w-full"
                  isLoading={isSavingProfile}
                  loadingText={t("editProfile.saving")}
                >
                  {t("editProfile.save")}
                </SubmitButton>
              </Form>
            </CardContent>
          </Card>

          {/* Change Password */}
          <Card>
            <CardHeader>
              <CardTitle>{t("changePassword.title")}</CardTitle>
            </CardHeader>
            <CardContent>
              <Form
                state={passwordForm.formState}
                refusal={passwordRefusal}
                onSubmit={passwordForm.handleSubmit(changePassword)}
                className="space-y-4"
              >
                <PasswordInput
                  label={t("changePassword.currentPassword")}
                  autoComplete="current-password"
                  error={
                    passwordForm.formState.errors.currentPassword?.type === "server"
                      ? {
                          ...passwordForm.formState.errors.currentPassword,
                          message: t("changePassword.currentIncorrect"),
                        }
                      : passwordForm.formState.errors.currentPassword
                  }
                  required
                  {...passwordForm.register("currentPassword")}
                />

                <div>
                  <PasswordInput
                    label={t("changePassword.newPassword")}
                    autoComplete="new-password"
                    error={passwordForm.formState.errors.newPassword}
                    aria-describedby={passwordChecklist.shown ? passwordChecklist.id : undefined}
                    required
                    {...passwordForm.register("newPassword", rejudgeConfirmation(passwordForm))}
                  />
                  <ValidationChecklist
                    id={passwordChecklist.id}
                    title={tAuth("passwordRequirements.title")}
                    requirements={passwordChecklist.requirements}
                    show={passwordChecklist.shown}
                  />
                </div>

                <FormField
                  label={t("changePassword.confirmPassword")}
                  type="password"
                  autoComplete="new-password"
                  error={passwordForm.formState.errors.confirmPassword}
                  required
                  {...passwordForm.register("confirmPassword")}
                />

                <FormProblem />

                <SubmitButton
                  className="w-full"
                  isLoading={isChangingPassword}
                  loadingText={t("changePassword.updating")}
                >
                  {t("changePassword.update")}
                </SubmitButton>
              </Form>
            </CardContent>
          </Card>

          {/* Assistant privacy (a lazy slot: empty in a build without the assistant) */}
          <AssistantProfileSlot />

          {/* Data Export (GDPR Article 20) */}
          <Card>
            <CardHeader>
              <CardTitle>{t("dataExport.title")}</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm text-muted-foreground mb-4">
                {t("dataExport.description")}
              </p>
              <SubmitButton
                type="button"
                variant="outline"
                isLoading={isExporting}
                loadingText={t("dataExport.downloading")}
                onClick={handleExportData}
              >
                <Download className="mr-2 icon-sm" />
                {t("dataExport.button")}
              </SubmitButton>
            </CardContent>
          </Card>

          {/* Danger Zone */}
          <Card className="border-destructive/50">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-destructive">
                <AlertTriangle className="icon-md" />
                {t("dangerZone.title")}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm text-muted-foreground mb-4">
                {t("dangerZone.warning")}
              </p>
              <Button
                variant="destructive"
                onClick={() => setDeleteModalOpen(true)}
              >
                {t("dangerZone.deleteButton")}
              </Button>
            </CardContent>
          </Card>
        </motion.div>

      <DeleteConfirmModal
        open={photoModalOpen}
        onOpenChange={setPhotoModalOpen}
        title={t("photo.deleteQuestion.title")}
        description={t("photo.deleteQuestion.description")}
        onConfirm={handleDeletePhoto}
        focusAfter={() => uploadButtonRef.current}
      />

      <DeleteAccountDialog
        open={deleteModalOpen}
        onOpenChange={setDeleteModalOpen}
        currentUserId={user.id}
        onConfirmed={handleAccountDeleted}
      />
    </PageShell>
  );
};

export default Profile;
