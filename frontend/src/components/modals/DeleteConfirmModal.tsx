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
import { useSubmitOnce } from "@/hooks/use-submit-once";

interface DeleteConfirmModalProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly title: string;
  readonly description: string;
  readonly details?: string[];
  readonly onConfirm: () => Promise<void>;
  readonly confirmText?: string;
  readonly loadingText?: string;
}

export function DeleteConfirmModal({
  open,
  onOpenChange,
  title,
  description,
  details,
  onConfirm,
  confirmText,
  loadingText,
}: DeleteConfirmModalProps) {
  const { t } = useTranslation("common");
  const descriptionId = useId();
  const consequencesId = useId();
  // Not onConfirm itself: the button would hand it the click event.
  const { isLoading, run: handleConfirm } = useSubmitOnce(() => onConfirm());

  return (
    <AlertDialog open={open} onOpenChange={isLoading ? undefined : onOpenChange}>
      <AlertDialogContent
        closeDisabled={isLoading}
        className="sm:max-w-md"
        // Both named: on its own Radix puts its description after the ids it is given.
        aria-describedby={`${descriptionId} ${consequencesId}`}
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

        <div id={consequencesId} className="py-4">

          {details && details.length > 0 && (
            <div className="bg-muted p-4 rounded-lg mb-4">
              <p className="text-sm font-medium mb-2">{t("deleteModal.permanentlyDelete")}</p>
              <ul className="text-sm text-muted-foreground space-y-1">
                {details.map((detail, index) => (
                  <li key={`${detail}-${index}`}>• {detail}</li>
                ))}
              </ul>
            </div>
          )}

          <p className="text-sm font-medium text-destructive">
            {t("deleteModal.cannotUndo")}
          </p>
        </div>

        <div className="flex justify-end gap-3">
          <AlertDialogCancel asChild>
            <Button variant="outline" disabled={isLoading}>
              {t("cancel")}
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
