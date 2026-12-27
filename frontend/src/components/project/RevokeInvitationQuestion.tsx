import { useTranslation } from "react-i18next";
import { api } from "@/lib/api";
import { neighbourControl } from "@/lib/focus";
import { fullName } from "@/lib/names";
import { ProjectInvitation } from "@/types/api";
import { RemovalQuestion } from "./RemovalQuestion";

interface RevokeInvitationQuestionProps {
  readonly projectId: string;
  /** Kept by the page while the question closes, so that the name stays in the text. */
  readonly invitation: ProjectInvitation | null;
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSettled: () => void;
}

/** Asks before an invitation is revoked, and revokes it. */
export const RevokeInvitationQuestion = ({
  projectId,
  invitation,
  ...dialog
}: RevokeInvitationQuestionProps) => {
  const { t } = useTranslation("projects");

  if (!invitation) return null;

  return (
    <RemovalQuestion
      {...dialog}
      remove={() => api.revokeInvitation(projectId, invitation.id)}
      title={t("revokeInvitation.title")}
      description={t("revokeInvitation.description", {
        name: fullName(invitation.invitee_first_name, invitation.invitee_last_name),
      })}
      irreversible={false}
      confirmText={t("revokeInvitation.confirm")}
      cancelText={t("revokeInvitation.keep")}
      loadingText={t("revokeInvitation.revoking")}
      removedText={t("toast.invitationRevoked")}
      failedText={t("toast.revokeInvitationFailed")}
      focusAfter={() => neighbourControl(document.getElementById(`invitation-${invitation.id}`))}
    />
  );
};
