import { startTransition, useCallback, useEffect } from "react";
import { useAuth, registerSignOutListener } from "@/contexts/AuthContext";
import { useAssistantUI } from "@/contexts/AssistantUIContext";
import { useAssistantConfig } from "./useAssistantConfig";
import { AssistantPanel } from "./AssistantPanel";
import { clearAssistantHistory } from "./history-storage";
import "./i18n";

/**
 * The lazy chunk's entry point (see components/assistant/index.tsx for the
 * build-time gate). Everything imported from here -- the panel, its hooks,
 * the locale JSON behind ./i18n -- exists only in this chunk, which a
 * production build without VITE_ASSISTANT_ENABLED never emits.
 */
export default function AssistantRoot() {
  const { isAuthenticated, status, user } = useAuth();
  const { isOpen, projectId, setAvailable, closeAssistant, forgetProject } = useAssistantUI();
  // refreshUser flips the status to "loading" while it re-reads the same session (after the
  // profile is saved, say) and keeps the user. That is not a sign-out, and unmounting the
  // panel for it would abort a running turn; a real sign-out clears the user as well.
  const signedIn = isAuthenticated || (status === "loading" && user !== null);
  const configQuery = useAssistantConfig(signedIn);
  const available = signedIn && configQuery.isSuccess && configQuery.data.enabled;

  // A transition, so that this update can never make React drop server-rendered HTML
  // that is still hydrating (see src/lib/hydration.ts).
  useEffect(() => {
    startTransition(() => setAvailable(available));
  }, [available, setAvailable]);

  // If this root goes away (for example its error boundary swallowed a throw),
  // the context must not keep reporting the feature available with no panel.
  useEffect(
    () => () => {
      setAvailable(false);
      closeAssistant();
    },
    [setAvailable, closeAssistant]
  );

  // Runs at a sign-out and at a switch to another account, before the new user is set, so a later
  // user in the same tab never sees these answers and starts with a closed panel and no project.
  const resetForUser = useCallback(() => {
    clearAssistantHistory();
    closeAssistant();
    forgetProject();
  }, [closeAssistant, forgetProject]);

  useEffect(() => registerSignOutListener(resetForUser), [resetForUser]);

  // `available` implies a signed-in user; the check is for the type, which cannot know it.
  if (!available || !user) {
    return null;
  }

  return (
    <AssistantPanel
      key={user.id}
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) closeAssistant();
      }}
      projectId={projectId}
      userId={user.id}
      mode={configQuery.data.mode}
    />
  );
}
