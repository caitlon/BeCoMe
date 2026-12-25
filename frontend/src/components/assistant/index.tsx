import { useCallback, useEffect, useRef, useState, type ComponentType, type ReactNode } from "react";
import { useLocation } from "react-router";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { AssistantUIProvider, useAssistantUI } from "@/contexts/AssistantUIContext";
import { registerSignInListener, registerSignOutListener, useAuth } from "@/contexts/AuthContext";
import { retriedChunk } from "@/lib/retried-chunk";
import {
  clearAssistantHistory,
  keepAssistantHistoryOf,
  removeAssistantProjectHistory,
} from "./history-storage";
import { announceProjectLeft, listenForProjectsLeft } from "./project-left-broadcast";
import { projectsLeftMeanwhile, RETURN_LOOK_INTERVAL_MS } from "./projects-left-meanwhile";

/**
 * Build-time kill switch for the whole assistant feature,
 * computed once so every export below shares the same answer. Vite
 * statically replaces `import.meta.env.VITE_ASSISTANT_ENABLED` with a
 * literal at build time, so when it is not exactly "true" every branch below
 * is unreachable and `vite build`'s dead-code elimination drops the dynamic
 * `import()` calls together with it -- none of the AssistantRoot chunk, the
 * triggers chunk (buttons, assistant.json content, every /api/v1/assistant/*
 * path), the profile privacy card chunk and the documentation guide chunk
 * reaches `dist/`. That only holds for
 * `vite build`; `vite dev` serves unbundled ESM and never tree-shakes. The
 * real check is scripts/ci/check-assistant-bundle.sh, which CI runs on a
 * production build without the flag (no assistant chunk, API path or label
 * in `dist/`) and on one with it (all of them present).
 *
 * Only a build with the variable set to exactly `true` includes the
 * assistant: a developer's own frontend/.env.development.local (gitignored
 * via the repo's `*.local` pattern), or the dev and prod frontend services,
 * which pass it through frontend/Dockerfile. A build without it takes the
 * disabled branch below.
 */
const enabled = import.meta.env.VITE_ASSISTANT_ENABLED === "true";

// Registered as this module loads: before the first session probe, and whether or not the panel
// has loaded or has since crashed.
if (enabled) {
  registerSignOutListener(clearAssistantHistory);
  registerSignInListener(keepAssistantHistoryOf);
}

const noChunk = (): null => null;

const useRoot: (attempt?: string) => typeof import("./AssistantRoot") | null = enabled
  ? retriedChunk("Assistant panel", () => import("./AssistantRoot"))
  : noChunk;

/**
 * Renders its children once somebody has been signed in since it mounted. The panel and the header
 * button exist for them alone, so nobody else downloads the chunks. The children stay after a sign-out,
 * which the panel handles itself.
 */
function OnceSignedIn({ children }: { readonly children: ReactNode }) {
  const { isAuthenticated } = useAuth();
  const [hasSignedIn, setHasSignedIn] = useState(isAuthenticated);
  if (isAuthenticated && !hasSignedIn) setHasSignedIn(true);
  return hasSignedIn ? children : null;
}

export interface AssistantEntryProps {
  /** Whether the panel may read the session and render (App.tsx says why it has to wait). */
  readonly pageReady: boolean;
}

function Panel() {
  const Root = useRoot(useLocation().pathname)?.default;
  return Root ? <Root /> : null;
}

/** The panel, which App.tsx mounts once, outside the routes. */
function Entry({ pageReady }: AssistantEntryProps) {
  if (!pageReady) return null;
  return (
    <OnceSignedIn>
      <Panel />
    </OnceSignedIn>
  );
}

// eslint-disable-next-line react-refresh/only-export-components -- null is the disabled-build state
export const AssistantEntry: ComponentType<AssistantEntryProps> | null = enabled ? Entry : null;

/**
 * `AssistantUIProvider` is imported statically (not via `import()`) on
 * purpose: App.tsx needs it synchronously, with no Suspense boundary, to
 * wrap the whole routed tree. When `enabled` is false the ternary below
 * collapses to the passthrough at build time, the reference to
 * `AssistantUIProvider` becomes dead, and Rollup drops it -- safe because
 * contexts/AssistantUIContext.tsx has no module-level side effects beyond
 * `createContext()` itself (no i18n, no fetch, no global registration), so
 * nothing forces the import to survive for a side effect it doesn't have.
 */
export const AssistantProvider: ComponentType<{ children: ReactNode }> = enabled
  ? AssistantUIProvider
  : ({ children }) => <>{children}</>;

const useTriggers: (attempt?: string) => typeof import("./triggers") | null = enabled
  ? retriedChunk("Assistant buttons", () => import("./triggers"))
  : noChunk;

export interface AssistantHeaderSlotProps {
  /**
   * The page the slot is on. A button that failed on one page, to load or to render, gets a new
   * try on the next.
   */
  readonly resetKey?: string;
}

function HeaderTriggerSlot({ resetKey }: AssistantHeaderSlotProps) {
  const Trigger = useTriggers(resetKey)?.HeaderTrigger;
  if (!Trigger) return null;
  return (
    <ErrorBoundary fallback={null} resetKey={resetKey}>
      <Trigger />
    </ErrorBoundary>
  );
}

/**
 * What Navbar.tsx renders in place of a header button. Navbar itself never
 * imports useAssistantUI, useTranslation("assistant") or an icon for this
 * feature -- every one of those, and the button markup, lives in the lazy
 * chunk this loads, so a build without the flag carries none of it, not even
 * the assistant.json key names.
 */
export const AssistantHeaderSlot: ComponentType<AssistantHeaderSlotProps> = enabled
  ? ({ resetKey }) => (
      <OnceSignedIn>
        <HeaderTriggerSlot resetKey={resetKey} />
      </OnceSignedIn>
    )
  : () => null;

export interface AssistantResultSlotProps {
  readonly projectId: string;
}

/** Same reasoning as AssistantHeaderSlot, for ResultsSection.tsx. */
export function AssistantResultSlot({ projectId }: AssistantResultSlotProps) {
  const Trigger = useTriggers()?.ResultTrigger;
  if (!Trigger) return null;
  return (
    <ErrorBoundary fallback={null}>
      <Trigger projectId={projectId} />
    </ErrorBoundary>
  );
}

const usePrivacyCard: () => typeof import("./AssistantPrivacyCard") | null = enabled
  ? retriedChunk("Assistant privacy card", () => import("./AssistantPrivacyCard"))
  : noChunk;

/** Same reasoning as AssistantHeaderSlot, for Profile.tsx: the privacy card and its copy. */
export function AssistantProfileSlot() {
  const Card = usePrivacyCard()?.AssistantPrivacyCard;
  if (!Card) return null;
  return (
    <ErrorBoundary fallback={null}>
      <Card />
    </ErrorBoundary>
  );
}

/** The module behind the documentation section and the guide's other parts, as the hook below hands it out. */
export type AssistantGuideModule = typeof import("./AssistantGuide");

/**
 * The assistant's guide copy and its components, loaded from their own chunk,
 * or `null` while that loads, if it fails, and always in a build without the
 * flag. A caller adds everything the guide contributes to its page (a
 * table-of-contents entry, a section, a tour step) only when this is not
 * `null`, so the page never shows a part whose other half is missing. Chosen at
 * module load like everything above: a build without the flag gets a constant
 * `null` and the `import()` is dropped.
 */
// eslint-disable-next-line react-refresh/only-export-components -- a hook gated by the same build flag as the exports above
export const useAssistantGuide: () => AssistantGuideModule | null = enabled
  ? retriedChunk("Assistant guide", () => import("./AssistantGuide"))
  : noChunk;

function useProjectScope(projectId: string | undefined): void {
  const { setPageProjectId } = useAssistantUI();

  useEffect(() => {
    setPageProjectId(projectId ?? null);
    return () => setPageProjectId(null);
  }, [projectId, setPageProjectId]);
}

/**
 * Tells the panel which project the current page shows, so the header button
 * opens it scoped to that project. Chosen at module load like everything above:
 * a build without the flag gets a no-op and the hook body is dropped.
 */
// eslint-disable-next-line react-refresh/only-export-components -- a hook gated by the same build flag as the exports above
export const useAssistantProjectScope: (projectId: string | undefined) => void = enabled
  ? useProjectScope
  : () => {};

/** This tab's own part of forgetting a project. */
function useForgetProjectHere(): (projectId: string) => void {
  const { projectId: panelProjectId, forgetProject } = useAssistantUI();

  return useCallback(
    (projectId: string) => {
      removeAssistantProjectHistory(projectId);
      if (panelProjectId === projectId) forgetProject();
    },
    [panelProjectId, forgetProject]
  );
}

function useForgetProject(): (projectId: string) => void {
  const forgetHere = useForgetProjectHere();

  return useCallback(
    (projectId: string) => {
      forgetHere(projectId);
      announceProjectLeft(projectId);
    },
    [forgetHere]
  );
}

const noopForget = (): void => {};

/**
 * For a project the user no longer belongs to (left, deleted, or access lost): drops its
 * conversation from this tab and, when the panel was opened for it, makes the panel
 * forget the project. A conversation still mounted for it cannot write the key
 * back (history-storage.ts). The other tabs are told to do the same. Chosen at module
 * load like everything above: a build without the flag gets a constant no-op and the
 * hook body is dropped.
 */
// eslint-disable-next-line react-refresh/only-export-components -- a hook gated by the same build flag as the exports above
export const useForgetAssistantProject: () => (projectId: string) => void = enabled
  ? useForgetProject
  : () => noopForget;

function useLeftElsewhere(): void {
  const forgetHere = useForgetProjectHere();
  // Read through a ref: the callback changes with the panel's project, which is no reason to
  // close the channel and open another.
  const forgetHereRef = useRef(forgetHere);
  useEffect(() => {
    forgetHereRef.current = forgetHere;
  }, [forgetHere]);

  useEffect(() => listenForProjectsLeft((projectId) => forgetHereRef.current(projectId)), []);

  // What no message tells this tab, because it was not open at the time or because a project's
  // admin removed the user, is read from the project list: when a session starts and when the
  // person comes back to the tab.
  useEffect(() => {
    let mounted = true;
    let signedInUserId: string | null = null;
    const look = (userId: string, minAgeMs?: number) => {
      void projectsLeftMeanwhile(userId, minAgeMs).then((projectIds) => {
        if (mounted) projectIds.forEach((projectId) => forgetHereRef.current(projectId));
      });
    };
    // `focus` as well: a window left visible on a second screen never changes its visibility.
    const lookOnReturn = () => {
      if (signedInUserId !== null && document.visibilityState === "visible") {
        look(signedInUserId, RETURN_LOOK_INTERVAL_MS);
      }
    };
    const unregisterSignIn = registerSignInListener((userId) => {
      signedInUserId = userId;
      look(userId);
    });
    const unregisterSignOut = registerSignOutListener(() => {
      signedInUserId = null;
    });
    document.addEventListener("visibilitychange", lookOnReturn);
    window.addEventListener("focus", lookOnReturn);
    return () => {
      mounted = false;
      unregisterSignIn();
      unregisterSignOut();
      document.removeEventListener("visibilitychange", lookOnReturn);
      window.removeEventListener("focus", lookOnReturn);
    };
  }, []);
}

/**
 * Listens while mounted for a project that another tab reports as left, deleted or lost, and
 * drops it from this tab the same way, without reporting it again. When a session starts while
 * mounted, and when the person comes back to the tab, it also drops the projects the user no
 * longer belongs to that no message told it about (projects-left-meanwhile.ts). A build without
 * the flag gets a constant no-op and the hook body is dropped.
 */
// eslint-disable-next-line react-refresh/only-export-components -- a hook gated by the same build flag as the exports above
export const useProjectsLeftElsewhere: () => void = enabled ? useLeftElsewhere : () => {};
