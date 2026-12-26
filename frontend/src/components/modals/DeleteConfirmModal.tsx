import { useId } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle } from "lucide-react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { DialogHeader } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { SubmitButton } from "@/components/forms/SubmitButton";
import { useFocusAfter } from "@/hooks/use-focus-after";
import { useSubmitOnce } from "@/hooks/use-submit-once";

export interface DeleteConfirmModalProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly title: string;
  readonly description: string;
  readonly details?: string[];
  /** False for what can be done again, so the question does not call it final. */
  readonly irreversible?: boolean;
  readonly onConfirm: () => Promise<void>;
  readonly confirmText?: string;
  readonly cancelText?: string;
  readonly loadingText?: string;
  /** Gets the focus after success. Asked on confirm: the opener may leave with what was destroyed. */
  readonly focusAfter?: () => HTMLElement | null;
}

export function DeleteConfirmModal({
  open,
  onOpenChange,
  title,
  description,
  details,
  irreversible = true,
  onConfirm,
  confirmText,
  cancelText,
  loadingText,
  focusAfter,
}: DeleteConfirmModalProps) {
  const { t } = useTranslation("common");
  const descriptionId = useId();
  const consequencesId = useId();
  const hasDetails = details !== undefined && details.length > 0;
  const hasConsequences = hasDetails || irreversible;
  const afterSuccess = useFocusAfter(focusAfter);
  // Not onConfirm itself: the button would hand it the click event.
  const { isLoading, run: handleConfirm } = useSubmitOnce(() => {
    afterSuccess.aim();
    return onConfirm();
  });

  // The person closing the question, not the page closing it after a success.
  const handleOpenChange = (next: boolean) => {
    if (!next) afterSuccess.drop();
    onOpenChange(next);
  };

  return (
    <AlertDialog open={open} onOpenChange={isLoading ? undefined : handleOpenChange}>
      <AlertDialogContent
        closeDisabled={isLoading}
        className="sm:max-w-md"
        onCloseAutoFocus={afterSuccess.onCloseAutoFocus}
        // Both named: on its own Radix puts its description after the ids it is given.
        aria-describedby={hasConsequences ? `${descriptionId} ${consequencesId}` : descriptionId}
      >
        <DialogHeader>
          <AlertDialogTitle className="flex items-center gap-2 text-destructive">
            <AlertTriangle className="icon-md" />
            {title}
          </AlertDialogTitle>
          <AlertDialogDescription id={descriptionId} className="text-muted-foreground">
            {description}
          </AlertDialogDescription>
        </DialogHeader>

        {hasConsequences && (
          <div id={consequencesId} className="py-4">
            {hasDetails && (
              <div className="bg-muted p-4 rounded-lg mb-4">
                <p className="text-sm font-medium mb-2">{t("deleteModal.permanentlyDelete")}</p>
                <ul className="text-sm text-muted-foreground space-y-1">
                  {details.map((detail, index) => (
                    <li key={`${detail}-${index}`}>• {detail}</li>
                  ))}
                </ul>
              </div>
            )}

            {irreversible && (
              <p className="text-sm font-medium text-destructive">
                {t("deleteModal.cannotUndo")}
              </p>
            )}
          </div>
        )}

        <div className="flex justify-end gap-3">
          <AlertDialogCancel asChild>
            <Button variant="outline" disabled={isLoading}>
              {cancelText || t("cancel")}
            </Button>
          </AlertDialogCancel>
          <SubmitButton
            type="button"
            variant="destructive"
            onClick={handleConfirm}
            isLoading={isLoading}
            loadingText={loadingText || t("deleteModal.deleting")}
          >
            {confirmText || t("deleteModal.confirm")}
          </SubmitButton>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
