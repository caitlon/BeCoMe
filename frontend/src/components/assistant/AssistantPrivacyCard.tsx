import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/contexts/AuthContext";
import { api } from "@/lib/api";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useToast } from "@/hooks/use-toast";
import "./i18n";

/**
 * The profile page's "hide my opinions from other members' assistant" card.
 * Lives in this lazy chunk (loaded only through components/assistant/index.tsx's
 * AssistantProfileSlot) rather than in Profile.tsx, so that Profile -- always
 * bundled -- carries none of its copy. The generic "Error" toast title is the
 * one string borrowed from outside the assistant namespace: "profile" is
 * always loaded and the word is not about the assistant.
 */
export function AssistantPrivacyCard() {
  const { t } = useTranslation("assistant");
  const { t: tProfile } = useTranslation("profile");
  const { user, setCurrentUser } = useAuth();
  const { toast } = useToast();
  const showError = useErrorToast();
  const id = useId();

  // The control is not disabled while saving: a disabled button drops focus to
  // <body>, which strands a keyboard user. It is controlled by the saved value,
  // so a click during a save changes nothing on screen and is ignored here.
  const { isLoading: isSaving, run: handleToggle } = useSubmitOnce(async (next: boolean) => {
    try {
      // The response is the updated user: hand what was written to the context directly.
      // refreshUser() would flip the auth status to "loading", and ProtectedRoute
      // would swap the whole page for a loader, dropping focus and scroll.
      const saved = await api.updateCurrentUser({ assistant_objection: next });
      setCurrentUser({ id: saved.id, assistant_objection: saved.assistant_objection });
      toast({
        title: next ? t("privacy.enabledToast") : t("privacy.disabledToast"),
      });
    } catch (error) {
      showError(error, tProfile("toast.error"), t("privacy.failed"));
    }
  });

  if (!user) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2">{t("privacy.title")}</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="flex items-start gap-2">
          <Checkbox
            id={id}
            className="mt-0.5"
            checked={user.assistant_objection}
            onCheckedChange={(checked) => handleToggle(checked === true)}
            aria-busy={isSaving}
            aria-describedby={`${id}-description`}
          />
          <Label htmlFor={id} className="cursor-pointer leading-snug">
            {t("privacy.label")}
          </Label>
        </div>
        <p id={`${id}-description`} className="text-sm text-muted-foreground mt-2">
          {t("privacy.description")}
        </p>
      </CardContent>
    </Card>
  );
}
