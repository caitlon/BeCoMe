import { useTranslation } from "react-i18next";
import { DeleteConfirmModal } from "@/components/modals/DeleteConfirmModal";
import { api, HttpError } from "@/lib/api";
import { neighbourControl } from "@/lib/focus";
import { fullName } from "@/lib/names";
import { useToast } from "@/hooks/use-toast";
import { Member } from "@/types/api";

interface RemoveMemberQuestionProps {
  readonly projectId: string;
  /** Kept by the page while the question closes, so that the name stays in the text. */
  readonly member: Member | null;
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  /** After the answer of the server, a refusal included. */
  readonly onSettled: () => void;
}

/** Asks before a member is removed from the project, and removes them. */
export const RemoveMemberQuestion = ({
  projectId,
  member,
  open,
  onOpenChange,
  onSettled,
}: RemoveMemberQuestionProps) => {
  const { t } = useTranslation("projects");
  const { toast } = useToast();

  if (!member) return null;

  const handleRemove = async () => {
    try {
      await api.removeMember(projectId, member.user_id);
      toast({ title: t("toast.memberRemoved") });
      onOpenChange(false);
    } catch (error) {
      toast({
        title: t("toast.error"),
        description: t("toast.removeMemberFailed"),
        variant: "destructive",
      });
      if (error instanceof HttpError && error.status === 404) onOpenChange(false);
    } finally {
      // On failure too: a 404 means the member has left already, so the row is stale.
      onSettled();
    }
  };

  return (
    <DeleteConfirmModal
      open={open}
      onOpenChange={onOpenChange}
      title={t("removeMember.title")}
      description={t("removeMember.description", {
        name: fullName(member.first_name, member.last_name),
      })}
      onConfirm={handleRemove}
      confirmText={t("removeMember.confirm")}
      loadingText={t("removeMember.removing")}
      focusAfter={() =>
        neighbourControl(document.getElementById(`member-${member.user_id}`), '[id^="member-"]')
      }
    />
  );
};
