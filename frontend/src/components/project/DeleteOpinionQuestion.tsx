import { useTranslation } from "react-i18next";
import { api } from "@/lib/api";
import { RemovalQuestion } from "./RemovalQuestion";

interface DeleteOpinionQuestionProps {
  readonly projectId: string;
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSettled: () => void;
}

/** Asks before the person's own opinion is deleted, and deletes it. */
export const DeleteOpinionQuestion = ({ projectId, ...dialog }: DeleteOpinionQuestionProps) => {
  const { t } = useTranslation("projects");

  return (
    <RemovalQuestion
      {...dialog}
      remove={() => api.deleteOpinion(projectId)}
      title={t("deleteOpinion.title")}
      description={t("deleteOpinion.description")}
      confirmText={t("deleteOpinion.confirm")}
      loadingText={t("deleteOpinion.deleting")}
      removedText={t("toast.opinionDeleted")}
      failedText={t("toast.deleteOpinionFailed")}
      // The delete link leaves with the opinion, and Save is off for the emptied form.
      focusAfter={() => document.getElementById("your-opinion")}
    />
  );
};
