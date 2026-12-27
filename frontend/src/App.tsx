import {
  isValidElement,
  Suspense,
  useCallback,
  useEffect,
  useState,
  type ComponentType,
  type ReactNode,
} from "react";
import { Toaster } from "@/components/ui/toaster";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, createRoutesFromElements, matchRoutes, Routes, Route, useLocation } from "react-router";
import { AuthProvider } from "@/contexts/AuthContext";
import { AppLayout } from "@/components/layout/AppLayout";
import { RouteAnnouncer } from "@/components/RouteAnnouncer";
import { LanguageRetry } from "@/components/LanguageRetry";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Entrances, Motion } from "@/components/Motion";
import { PageLoader } from "@/components/PageLoader";
import { repeatEarlyClick } from "@/lib/early-click";
import { isOverServerPage } from "@/lib/hydration";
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
function AssistantMount() {
  const { pathname } = useLocation();
  // Outside the boundary: a project left in another tab is also erased here when the panel has
  // crashed or did not load.
  useProjectsLeftElsewhere();
  if (!AssistantEntry) return null;
  // A reset touches only a boundary that has caught an error, so a healthy panel keeps its draft
  // and its running answer.
  return (
    <ErrorBoundary fallback={null} resetKey={pathname}>
      <AssistantEntry />
    </ErrorBoundary>
  );
}

/** Its effect runs only once the Suspense boundary it sits in has hydrated or rendered. */
function BoundaryMounted({ onMount }: { readonly onMount: () => void }) {
  useEffect(onMount, [onMount]);
  return null;
}

/**
 * The page and, beside it, the assistant's panel. The panel reads the session outside the page's boundary,
 * so a component has to stand between the two and that boundary, and `Entrances` is the one: React 19.3.1
 * takes a new session to a boundary that is still dehydrated only from a component with nothing else below
 * it. Without one the page hydrates signed in over signed-out HTML, and React drops the server HTML.
 * The session then waits for the page, so nothing of the panel changes the page while it hydrates.
 *
 * In the prerender and until the page that replaces or hydrates its HTML has mounted, the page is at
 * rest: an entrance would write its elements into the HTML at opacity 0, where a visitor cannot read
 * them before the JavaScript has loaded, and would hide them again afterwards.
 */
function PageWithAssistant({ children }: { readonly children: ReactNode }) {
  const [atRest, setAtRest] = useState(() => typeof window === "undefined" || isOverServerPage());
  const markPageReady = useCallback(() => {
    setAtRest(false);
    // Not yet: a state that the page has set while it mounted is drawn only after this effect.
    queueMicrotask(repeatEarlyClick);
  }, []);
  return (
    <>
      <Entrances atRest={atRest}>
        <Suspense fallback={<PageLoader />}>
          {children}
          <BoundaryMounted onMount={markPageReady} />
        </Suspense>
      </Entrances>
      <AssistantMount />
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
    <Motion>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <AssistantProvider>
            <Router>
              {/* Inside the router: what a toast says may hold a link of it. */}
              <Toaster />
              <RouteAnnouncer />
              <LanguageRetry />
              <PageWithAssistant>
                <ErrorBoundary>
                  <Routes>{pages()}</Routes>
                </ErrorBoundary>
              </PageWithAssistant>
            </Router>
          </AssistantProvider>
        </AuthProvider>
      </QueryClientProvider>
    </Motion>
  </ErrorBoundary>
);

const App = () => <AppWithRouter Router={BrowserRouter} />;

export default App;
