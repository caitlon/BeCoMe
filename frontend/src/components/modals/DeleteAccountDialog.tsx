import { useCallback, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, Loader2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { DialogHeader } from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { ErrorLine, PasswordInput, SubmitButton } from "@/components/forms";
import { readAllProjects } from "@/lib/all-projects";
import { api } from "@/lib/api";
import { describeError } from "@/lib/errorMessages";
import { isCurrentPasswordIncorrect } from "@/lib/errors";
import { logger } from "@/lib/logger";
import { fullName } from "@/lib/names";
import type { Member, ProjectDisposition, ProjectWithRole } from "@/types/api";

const DELETE_VALUE = "delete";
const TRANSFER_PREFIX = "transfer:";

/** What is sent for the projects, or null while one of them has no answer. */
function buildDispositions(
  projects: readonly ProjectWithRole[],
  choices: Readonly<Record<string, string>>,
): ProjectDisposition[] | null {
  const dispositions: ProjectDisposition[] = [];
  for (const { id } of projects) {
    const choice = choices[id];
    if (choice === DELETE_VALUE) {
      dispositions.push({ project_id: id, action: "delete" });
    } else if (choice?.startsWith(TRANSFER_PREFIX)) {
      dispositions.push({
        project_id: id,
        action: "transfer",
        new_admin_id: choice.slice(TRANSFER_PREFIX.length),
      });
    } else {
      return null;
    }
  }
  return dispositions;
}

interface DeleteAccountDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly currentUserId: string;
  readonly onConfirmed: () => Promise<void>;
}

/**
 * Account-deletion dialog. Each project the user still owns must be handled first:
 * deleted, or transferred to another member (GDPR Art. 17 right to erasure), and the
 * current password confirms the request, as it does for a password change. Every opening
 * starts with no project answered and an empty password, and nothing is sent until each
 * project has an answer. Enter in the password field submits the form. A deletion that is
 * sent cannot be taken back, so the dialog stays open until its answer.
 */
export function DeleteAccountDialog({
  open,
  onOpenChange,
  currentUserId,
  onConfirmed,
}: DeleteAccountDialogProps) {
  const { t } = useTranslation("profile");
  const { t: tCommon } = useTranslation("common");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [ownedProjects, setOwnedProjects] = useState<ProjectWithRole[]>([]);
  const [membersByProject, setMembersByProject] = useState<Record<string, Member[]>>({});
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [password, setPassword] = useState("");
  const passwordHintId = useId();
  const projectNameId = useId();
  const descriptionId = useId();
  const opinionsId = useId();
  const noUndoId = useId();
  const [submitting, setSubmitting] = useState(false);
  const [failedMessage, setFailedMessage] = useState<string | null>(null);
  const [passwordRefusal, setPasswordRefusal] = useState(false);

  // The signal ends the load: whatever it still brings belongs to an opening that is over.
  const loadOwnedProjects = useCallback(async (signal: AbortSignal) => {
    setLoading(true);
    setLoadError(false);
    setFailedMessage(null);
    setPasswordRefusal(false);
    // A choice made earlier can name a member who has since left, so each opening starts clean.
    setChoices({});
    setOwnedProjects([]);
    try {
      const projects = await readAllProjects();
      if (signal.aborted) return;
      const owned = projects.filter((p) => p.role === "admin");
      const entries = await Promise.all(
        owned.map(async (p) => {
          // The example project cannot take invitations, so every member besides its admin is
          // a demo account, which the API never accepts as a new admin: offer only deletion.
          if (p.is_example) return [p.id, []] as const;
          return [
            p.id,
            (await api.getMembers(p.id)).filter((m) => m.user_id !== currentUserId),
          ] as const;
        })
      );
      if (signal.aborted) return;
      setOwnedProjects(owned);
      setMembersByProject(Object.fromEntries(entries));
    } catch (err) {
      if (signal.aborted) return;
      logger.error("Failed to load owned projects for deletion", { error: String(err) });
      setLoadError(true);
    }
    setLoading(false);
  }, [currentUserId]);

  useEffect(() => {
    if (!open) {
      // The password does not outlive the opening: the page keeps this dialog mounted.
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clear the password on close, load projects on open
      setPassword("");
      return undefined;
    }
    const opening = new AbortController();
    void loadOwnedProjects(opening.signal);
    return () => opening.abort();
  }, [open, loadOwnedProjects]);

  const dispositions = buildDispositions(ownedProjects, choices);

  const handleConfirm = async (answers: ProjectDisposition[]) => {
    setSubmitting(true);
    setFailedMessage(null);
    setPasswordRefusal(false);
    try {
      await api.deleteAccount(password, answers);
      await onConfirmed();
    } catch (err) {
      logger.error("Account deletion failed", { error: String(err) });
      if (isCurrentPasswordIncorrect(err)) {
        setPasswordRefusal(true);
      } else {
        setFailedMessage(describeError(err, tCommon, t("deleteAccount.failed")));
      }
      setSubmitting(false);
    }
  };

  const handleSubmit = (event: React.SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (loading || loadError || submitting || password === "" || dispositions === null) return;
    void handleConfirm(dispositions);
  };

  const passwordError = passwordRefusal
    ? { type: "server", message: t("changePassword.currentIncorrect") }
    : undefined;

  return (
    <AlertDialog open={open} onOpenChange={submitting ? undefined : onOpenChange}>
      <AlertDialogContent
        closeDisabled={submitting}
        className="sm:max-w-lg"
        aria-describedby={`${descriptionId} ${opinionsId} ${noUndoId}`}
      >
        <DialogHeader>
          <AlertDialogTitle className="flex items-center gap-2 text-destructive">
            <AlertTriangle className="icon-md" />
            {t("deleteModal.title")}
          </AlertDialogTitle>
          <AlertDialogDescription id={descriptionId} className="text-muted-foreground">
            {ownedProjects.length > 0 ? t("deleteAccount.ownedIntro") : t("deleteModal.description")}
          </AlertDialogDescription>
          <p id={opinionsId} className="text-sm text-muted-foreground">
            {t("deleteAccount.opinionsRemoved")}
          </p>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="grid gap-4">
          <div className="py-2">
            {loading ? (
              <output
                className="flex justify-center py-6"
                aria-label={tCommon("a11y.loading")}
              >
                <Loader2 className="icon-md animate-spin text-muted-foreground" />
              </output>
            ) : (
              <>
                {ownedProjects.length > 0 && (
                  <div className="space-y-3 mb-4">
                    {ownedProjects.map((p) => (
                      <div
                        key={p.id}
                        className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-3"
                      >
                        <span id={`${projectNameId}-${p.id}`} className="text-sm font-medium wrap-anywhere">
                          {p.name}
                        </span>
                        <Select
                          value={choices[p.id] ?? ""}
                          onValueChange={(v) => setChoices((c) => ({ ...c, [p.id]: v }))}
                          disabled={submitting}
                        >
                          <SelectTrigger
                            aria-labelledby={`${projectNameId}-${p.id}`}
                            aria-required
                            className="w-full sm:w-56 sm:shrink-0"
                          >
                            <SelectValue placeholder={t("deleteAccount.choose")} />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value={DELETE_VALUE}>
                              {t("deleteAccount.deleteProject")}
                            </SelectItem>
                            {(membersByProject[p.id] ?? []).map((m) => (
                              <SelectItem key={m.user_id} value={`${TRANSFER_PREFIX}${m.user_id}`}>
                                {t("deleteAccount.transferTo", {
                                  name: fullName(m.first_name, m.last_name),
                                })}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    ))}
                  </div>
                )}
                {!loadError && (
                  <div className="mb-4 space-y-2">
                    <p id={passwordHintId} className="text-sm text-muted-foreground">
                      {t("deleteAccount.passwordHint")}
                    </p>
                    <PasswordInput
                      label={t("deleteAccount.password")}
                      autoComplete="current-password"
                      error={passwordError}
                      aria-describedby={passwordHintId}
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                        setPasswordRefusal(false);
                      }}
                      readOnly={submitting}
                      required
                    />
                  </div>
                )}
              </>
            )}
            <p id={noUndoId} className="text-sm font-medium text-destructive">
              {t("deleteModal.details.noUndo")}
            </p>
            {(loadError || failedMessage) && (
              <ErrorLine className="mt-2" role="alert">
                {loadError ? t("deleteAccount.loadFailed") : failedMessage}
              </ErrorLine>
            )}
          </div>

          <div className="flex justify-end gap-3">
            <AlertDialogCancel asChild>
              <Button type="button" variant="outline" disabled={submitting}>
                {tCommon("cancel")}
              </Button>
            </AlertDialogCancel>
            <SubmitButton
              type="submit"
              variant="destructive"
              isLoading={submitting}
              disabled={loading || loadError || password === "" || dispositions === null}
              loadingText={t("deleteModal.deleting")}
            >
              {t("deleteModal.confirm")}
            </SubmitButton>
          </div>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  );
}
