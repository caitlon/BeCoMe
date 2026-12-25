import { Fragment, useEffect } from "react";
import { Outlet } from "react-router";
import { GuestRoute } from "@/components/auth/GuestRoute";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { Navbar } from "@/components/layout/Navbar";
import { useAuth } from "@/contexts/AuthContext";
import { startErrorReporting } from "@/lib/error-reporting";

const GUARDS = { session: ProtectedRoute, guest: GuestRoute };

interface AppLayoutProps {
  /** Who the pages of this group are for: a signed-in user ("session") or a visitor ("guest"). */
  readonly guard?: keyof typeof GUARDS;
}

/** Beside a page, so its effect waits for the guard and for the chunk of the page. */
function AfterPage() {
  useEffect(() => {
    void startErrorReporting();
  }, []);
  return null;
}

/**
 * What stays on screen while the pages change: the navbar, with the current page below it.
 *
 * App.tsx puts every group of routes into this one component at the same depth, so React keeps
 * the same navbar when a navigation crosses from one group to another. A link that is pressed
 * while a page arrives is then the same element at the release, which a click needs.
 */
export function AppLayout({ guard }: AppLayoutProps) {
  const { isAuthenticated } = useAuth();
  const Guard = guard ? GUARDS[guard] : Fragment;
  // While a guard holds its page back, to check the session or to redirect, there is no page
  // and so no navbar either.
  const pageShown = guard === undefined || isAuthenticated === (guard === "session");

  return (
    <>
      {pageShown && <Navbar />}
      <Guard>
        <Outlet />
        <AfterPage />
      </Guard>
    </>
  );
}
