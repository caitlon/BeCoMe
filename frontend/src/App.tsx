import {
  isValidElement,
  Suspense,
  useCallback,
  useEffect,
  useState,
  type ComponentProps,
  type ComponentType,
  type ReactNode,
} from "react";
import { Toaster } from "@/components/ui/toaster";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig, PresenceContext } from "framer-motion";
import { BrowserRouter, createRoutesFromElements, matchRoutes, Routes, Route, useLocation } from "react-router";
import { AuthProvider } from "@/contexts/AuthContext";
import { AppLayout } from "@/components/layout/AppLayout";
import { RouteAnnouncer } from "@/components/RouteAnnouncer";
import { LanguageRetry } from "@/components/LanguageRetry";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { PageLoader } from "@/components/PageLoader";
import { startErrorReporting } from "@/lib/error-reporting";
import { isHydrating, isOverServerPage } from "@/lib/hydration";
import { lazyPage, type LazyPage } from "@/lib/lazy-page";
import { createQueryClient } from "@/lib/queryClient";
import { AssistantProvider, AssistantEntry, useProjectsLeftElsewhere } from "@/components/assistant";

const Landing = lazyPage(() => import("./pages/Landing"));
const Login = lazyPage(() => import("./pages/Login"));
const Register = lazyPage(() => import("./pages/Register"));
const ForgotPassword = lazyPage(() => import("./pages/ForgotPassword"));
const ResetPassword = lazyPage(() => import("./pages/ResetPassword"));
const VerifyEmail = lazyPage(() => import("./pages/VerifyEmail"));
const Projects = lazyPage(() => import("./pages/Projects"));
const ProjectDetail = lazyPage(() => import("./pages/ProjectDetail"));
const Profile = lazyPage(() => import("./pages/Profile"));
const CaseStudies = lazyPage(() => import("./pages/CaseStudies"));
const CaseStudy = lazyPage(() => import("./pages/CaseStudy"));
const About = lazyPage(() => import("./pages/About"));
const Documentation = lazyPage(() => import("./pages/Documentation"));
const FaqPage = lazyPage(() => import("./pages/FAQ"));
const Privacy = lazyPage(() => import("./pages/Privacy"));
const Terms = lazyPage(() => import("./pages/Terms"));
const Onboarding = lazyPage(() => import("./pages/Onboarding"));
const NotFound = lazyPage(() => import("./pages/NotFound"));

const queryClient = createQueryClient();

/** The assistant's mount outside the routes. A panel that failed to render is tried again on the next page. */
function AssistantMount({ pageReady }: { readonly pageReady: boolean }) {
  const { pathname } = useLocation();
  // Outside the boundary: a project left in another tab is also erased here when the panel has
  // crashed or did not load.
  useProjectsLeftElsewhere();
  if (!AssistantEntry) return null;
  // A reset touches only a boundary that has caught an error, so a healthy panel keeps its draft
  // and its running answer.
  return (
    <ErrorBoundary fallback={null} resetKey={pathname}>
      <AssistantEntry pageReady={pageReady} />
    </ErrorBoundary>
  );
}

/** Its effect runs only once the Suspense boundary it sits in has hydrated or rendered. */
function BoundaryMounted({ onMount }: { readonly onMount: () => void }) {
  useEffect(onMount, [onMount]);
  return null;
}

type Presence = ComponentProps<typeof PresenceContext.Provider>["value"];

/** What framer-motion would give a page under `<AnimatePresence>`: its entrances play. */
const ENTERING: Presence = { id: "page", isPresent: true, register: () => () => {} };

/**
 * The same with `initial={false}`: elements start where their entrance ends. `<AnimatePresence>`
 * itself would keep this for every later page too. It cannot be swapped for `null`, because
 * framer-motion calls other hooks without a presence.
 */
const AT_REST: Presence = { ...ENTERING, initial: false };

/**
 * The page and, beside it, the assistant's panel, which renders only after the page's boundary has
 * hydrated. The panel reads the session outside that boundary, and with such a reader React 19.3.1
 * can commit a new session without passing it into a boundary that is still dehydrated: the page
 * then hydrates signed in over signed-out HTML, and React drops the server HTML.
 *
 * In the prerender and until the page that replaces or hydrates its HTML has mounted, the page is at
 * rest: an entrance would write its elements into the HTML at opacity 0, where a visitor cannot read
 * them before the JavaScript has loaded, and would hide them again afterwards.
 */
function PageWithAssistant({ children }: { readonly children: ReactNode }) {
  const [pageReady, setPageReady] = useState(() => !isHydrating());
  const [atRest, setAtRest] = useState(() => typeof window === "undefined" || isOverServerPage());
  const markPageReady = useCallback(() => {
    setPageReady(true);
    setAtRest(false);
    void startErrorReporting();
  }, []);
  return (
    <>
      <PresenceContext.Provider value={atRest ? AT_REST : ENTERING}>
        <Suspense fallback={<PageLoader />}>
          {children}
          <BoundaryMounted onMount={markPageReady} />
        </Suspense>
      </PresenceContext.Provider>
      <AssistantMount pageReady={pageReady} />
    </>
  );
}

const pages = () => (
  <>
    <Route element={<AppLayout />}>
      <Route path="/" element={<Landing />} />
      <Route path="/about" element={<About />} />
      <Route path="/docs" element={<Documentation />} />
      <Route path="/faq" element={<FaqPage />} />
      <Route path="/privacy" element={<Privacy />} />
      <Route path="/terms" element={<Terms />} />
      <Route path="/case-studies" element={<CaseStudies />} />
      <Route path="/case-study/:id" element={<CaseStudy />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/verify-email" element={<VerifyEmail />} />
      <Route path="*" element={<NotFound />} />
    </Route>
    <Route element={<AppLayout guard="guest" />}>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
    </Route>
    <Route element={<AppLayout guard="session" />}>
      <Route path="/projects" element={<Projects />} />
      <Route path="/projects/:id" element={<ProjectDetail />} />
      <Route path="/profile" element={<Profile />} />
      <Route path="/onboarding" element={<Onboarding />} />
    </Route>
  </>
);

/** Loads the page of an address ahead, so that its first render shows it and no loader. */
// eslint-disable-next-line react-refresh/only-export-components -- it reads the routes above
export async function preloadPage(pathname: string): Promise<void> {
  const page = matchRoutes(createRoutesFromElements(pages()), pathname)?.pop()?.route.element;
  if (isValidElement(page)) await (page.type as Partial<LazyPage>).preload?.();
}

interface AppWithRouterProps {
  /** Wraps the routed tree: the browser router on the client, a static one on the server. */
  readonly Router: ComponentType<{ children: ReactNode }>;
}

/** The whole app below the theme provider, with the router supplied by the caller. */
export const AppWithRouter = ({ Router }: AppWithRouterProps) => (
  <ErrorBoundary>
    <MotionConfig reducedMotion="user">
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <TooltipProvider>
            <AssistantProvider>
              <Toaster />
              <Router>
                <RouteAnnouncer />
                <LanguageRetry />
                <PageWithAssistant>
                  <ErrorBoundary>
                    <Routes>{pages()}</Routes>
                  </ErrorBoundary>
                </PageWithAssistant>
              </Router>
            </AssistantProvider>
          </TooltipProvider>
        </AuthProvider>
      </QueryClientProvider>
    </MotionConfig>
  </ErrorBoundary>
);

const App = () => <AppWithRouter Router={BrowserRouter} />;

export default App;
