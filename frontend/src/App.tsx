import { Suspense, useCallback, useEffect, useState, type ComponentType, type ReactNode } from "react";
import { Toaster } from "@/components/ui/toaster";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "framer-motion";
import { BrowserRouter, Routes, Route, useLocation } from "react-router";
import { AuthProvider } from "@/contexts/AuthContext";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { GuestRoute } from "@/components/auth/GuestRoute";
import { AppLayout } from "@/components/layout/AppLayout";
import { RouteAnnouncer } from "@/components/RouteAnnouncer";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { PageLoader } from "@/components/PageLoader";
import { isHydrating } from "@/lib/hydration";
import { lazyPage } from "@/lib/lazy-page";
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

/**
 * The page and, beside it, the assistant's panel, which renders only after the page's boundary has
 * hydrated. The panel reads the session outside that boundary, and with such a reader React 19.3.1
 * can commit a new session without passing it into a boundary that is still dehydrated: the page
 * then hydrates signed in over signed-out HTML, and React drops the server HTML.
 */
function PageWithAssistant({ children }: { readonly children: ReactNode }) {
  const [pageReady, setPageReady] = useState(() => !isHydrating());
  const markPageReady = useCallback(() => setPageReady(true), []);
  return (
    <>
      <Suspense fallback={<PageLoader />}>
        {children}
        <BoundaryMounted onMount={markPageReady} />
      </Suspense>
      <AssistantMount pageReady={pageReady} />
    </>
  );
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
                <PageWithAssistant>
                  <ErrorBoundary>
                    <Routes>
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
                        <Route path="/login" element={
                          <GuestRoute>
                            <Login />
                          </GuestRoute>
                        } />
                        <Route path="/register" element={
                          <GuestRoute>
                            <Register />
                          </GuestRoute>
                        } />
                      </Route>
                      <Route element={<AppLayout guard="session" />}>
                        <Route path="/projects" element={
                          <ProtectedRoute>
                            <Projects />
                          </ProtectedRoute>
                        } />
                        <Route path="/projects/:id" element={
                          <ProtectedRoute>
                            <ProjectDetail />
                          </ProtectedRoute>
                        } />
                        <Route path="/profile" element={
                          <ProtectedRoute>
                            <Profile />
                          </ProtectedRoute>
                        } />
                        <Route path="/onboarding" element={
                          <ProtectedRoute>
                            <Onboarding />
                          </ProtectedRoute>
                        } />
                      </Route>
                    </Routes>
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
