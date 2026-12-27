import { useTranslation } from "react-i18next";
import {
  DeleteConfirmModal,
  type DeleteConfirmModalProps,
} from "@/components/modals/DeleteConfirmModal";
import { HttpError } from "@/lib/api";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useToast } from "@/hooks/use-toast";

interface RemovalQuestionProps extends Omit<DeleteConfirmModalProps, "onConfirm"> {
  readonly remove: () => Promise<void>;
  readonly removedText: string;
  readonly failedText: string;
  /** After the answer of the server, a refusal included. */
  readonly onSettled: () => void;
}

/**
 * Asks before something of a project is removed, and removes it. A refusal keeps the question
 * open, except a 404: what was to go is gone already, so what the page shows is stale.
 */
export const RemovalQuestion = ({
  remove,
  removedText,
  failedText,
  onSettled,
  ...question
}: RemovalQuestionProps) => {
  const { t } = useTranslation("projects");
  const { toast } = useToast();
  const showError = useErrorToast();

  const handleConfirm = async () => {
    try {
      await remove();
      toast({ title: removedText });
      question.onOpenChange(false);
    } catch (error) {
      showError(error, t("toast.error"), failedText);
      if (error instanceof HttpError && error.status === 404) question.onOpenChange(false);
    } finally {
      onSettled();
    }
  };

  return <DeleteConfirmModal {...question} onConfirm={handleConfirm} />;
};
