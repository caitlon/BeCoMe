import { useTranslation } from "react-i18next";
import { api } from "@/lib/api";
import { neighbourControl } from "@/lib/focus";
import { fullName } from "@/lib/names";
import { Member } from "@/types/api";
import { RemovalQuestion } from "./RemovalQuestion";

interface RemoveMemberQuestionProps {
  readonly projectId: string;
  /** Kept by the page while the question closes, so that the name stays in the text. */
  readonly member: Member | null;
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSettled: () => void;
}

/** Asks before a member is removed from the project, and removes them. */
export const RemoveMemberQuestion = ({ projectId, member, ...dialog }: RemoveMemberQuestionProps) => {
  const { t } = useTranslation("projects");

  if (!member) return null;

  return (
    <RemovalQuestion
      {...dialog}
      remove={() => api.removeMember(projectId, member.user_id)}
      title={t("removeMember.title")}
      description={t("removeMember.description", {
        name: fullName(member.first_name, member.last_name),
      })}
      confirmText={t("removeMember.confirm")}
      loadingText={t("removeMember.removing")}
      removedText={t("toast.memberRemoved")}
      failedText={t("toast.removeMemberFailed")}
      focusAfter={() =>
        neighbourControl(document.getElementById(`member-${member.user_id}`), '[id^="member-"]')
      }
    />
  );
};
