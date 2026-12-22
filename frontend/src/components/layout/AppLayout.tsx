import { Outlet } from "react-router";
import { Navbar } from "@/components/layout/Navbar";
import { useAuth } from "@/contexts/AuthContext";

interface AppLayoutProps {
  /** The guard around the pages of this group: ProtectedRoute ("session") or GuestRoute ("guest"). */
  readonly guard?: "session" | "guest";
}

/**
 * What stays on screen while the pages change: the navbar, with the current page below it.
 *
 * App.tsx puts every group of routes into this one component at the same depth, so React keeps
 * the same navbar when a navigation crosses from one group to another. A link that is pressed
 * while a page arrives is then still there at the release, and the browser sends the click.
 */
export function AppLayout({ guard }: AppLayoutProps) {
  const { isAuthenticated } = useAuth();
  // While a guard holds its page back, to check the session or to redirect, there is no page
  // and so no navbar either.
  const pageShown = guard === undefined || isAuthenticated === (guard === "session");

  return (
    <>
      {pageShown && <Navbar />}
      <Outlet />
    </>
  );
}
