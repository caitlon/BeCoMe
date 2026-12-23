import { Link, useLocation } from "react-router";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { ThemeToggle } from "@/components/ThemeToggle";
import { LanguageSwitcher } from "@/components/LanguageSwitcher";
import { AssistantHeaderSlot } from "@/components/assistant";
import { useAuth } from "@/contexts/AuthContext";
import { useState, useEffect, useCallback, useRef } from "react";
import { Menu, X, ChevronDown, User, LogOut } from "lucide-react";
import { Avatar, AvatarImage, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { motion, AnimatePresence } from "framer-motion";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useToast } from "@/hooks/use-toast";
import { CSRF_INVALID_CODE, HttpError } from "@/lib/errors";

export function Navbar() {
  const { t } = useTranslation();
  const { t: tOnboarding } = useTranslation("onboarding");
  const { isAuthenticated, user, logout } = useAuth();
  const { toast } = useToast();
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [isScrolled, setIsScrolled] = useState(false);
  const { pathname } = useLocation();
  const menuButtonRef = useRef<HTMLButtonElement>(null);

  // The navbar outlives the page. A new page starts at the top (RouteAnnouncer scrolls there)
  // with the menu closed, whatever the navigation was: a link, Back or a redirect.
  const [shownPathname, setShownPathname] = useState(pathname);
  if (shownPathname !== pathname) {
    setShownPathname(pathname);
    setIsMenuOpen(false);
    setIsScrolled(false);
  }

  useEffect(() => {
    const handleScroll = () => {
      setIsScrolled(globalThis.scrollY > 10);
    };
    globalThis.addEventListener("scroll", handleScroll, { passive: true });
    return () => globalThis.removeEventListener("scroll", handleScroll);
  }, []);

  const handleLogout = async () => {
    try {
      await logout();
    } catch (err) {
      // The local session is already cleared at this point (AuthContext's job);
      // only the server-side revoke failed. Stay on the page instead of
      // navigating home, so the user knows what happened rather than seeing what
      // looks like a normal sign-out while the session may still be alive.
      // A CSRF refusal means another tab replaced this session: retrying cannot
      // help, a reload picks up the current one.
      const sessionReplaced = err instanceof HttpError && err.code === CSRF_INVALID_CODE;
      toast({
        title: t("errors.logoutFailedTitle"),
        description: t(sessionReplaced ? "errors.sessionChanged" : "errors.logoutFailed"),
        variant: "destructive",
      });
      return;
    }
    globalThis.location.href = '/';
  };

  const closeMenuOnEscape = useCallback((e: KeyboardEvent) => {
    if (e.key === "Escape") {
      setIsMenuOpen((open) => {
        if (open) menuButtonRef.current?.focus();
        return false;
      });
    }
  }, []);

  useEffect(() => {
    document.addEventListener("keydown", closeMenuOnEscape);
    return () => document.removeEventListener("keydown", closeMenuOnEscape);
  }, [closeMenuOnEscape]);

  const isAuthPage = ['/login', '/register'].includes(pathname);
  const displayName = [user?.first_name, user?.last_name].filter(Boolean).join(" ");

  const isActive = (path: string) =>
    pathname === path || pathname.startsWith(path + "/");

  const navItems = [
    { to: "/about", label: t("nav.about") },
    { to: "/docs", label: t("nav.docs") },
    { to: "/faq", label: t("nav.faq") },
    { to: "/case-studies", label: t("nav.caseStudies") },
  ];

  const authNavItems = [
    { to: "/projects", label: t("nav.projects") },
    { to: "/onboarding", label: tOnboarding("navbar.takeTour") },
  ];

  return (
    <nav
      aria-label={t("a11y.mainNavigation")}
      className={cn(
        "fixed top-0 left-0 right-0 z-50 transition-all duration-300",
        /* v8 ignore next 2 */
        isScrolled
          ? "bg-background/80 backdrop-blur-md border-b border-border shadow-sm"
          : "bg-background/95 backdrop-blur-sm border-b border-transparent"
      )}
    >
      <div className="container mx-auto px-6 h-16 flex items-center justify-between">
        {/* Logo */}
        <Link
          to="/"
          className="font-display text-2xl font-medium tracking-tight"
        >
          {t("brand.name")}
        </Link>

        {/* Desktop Navigation */}
        <div className="hidden xl:flex items-center gap-6">
          {navItems.map(({ to, label }) => (
            <Button key={to} variant="ghost" size="sm" className={cn(isActive(to) && "text-foreground border-b-2 border-primary rounded-none")} asChild>
              <Link to={to} aria-current={isActive(to) ? "page" : undefined}>{label}</Link>
            </Button>
          ))}
          {isAuthenticated ? (
            <>
              {authNavItems.map(({ to, label }) => (
                <Button key={to} variant="ghost" size="sm" className={cn(isActive(to) && "text-foreground border-b-2 border-primary rounded-none")} asChild>
                  <Link to={to} aria-current={isActive(to) ? "page" : undefined}>{label}</Link>
                </Button>
              ))}

              {/* A new page gets a new menu, so an open one closes at once and moves no focus. */}
              <DropdownMenu key={pathname}>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" className="gap-2">
                    <Avatar className="h-7 w-7" aria-hidden="true">
                      {user?.photo_url && (
                        <AvatarImage src={user.photo_url} alt="" />
                      )}
                      <AvatarFallback className="text-xs">
                        {
                          /* v8 ignore next */
                          user ? `${user.first_name[0]}${user.last_name?.[0] || ""}`.toUpperCase() : ""
                        }
                      </AvatarFallback>
                    </Avatar>
                    <span className="text-sm max-w-36 truncate" title={displayName}>
                      {displayName}
                    </span>
                    <ChevronDown className="h-4 w-4" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-48">
                  <DropdownMenuItem asChild>
                    <Link to="/profile" className="cursor-pointer">
                      <User className="mr-2 h-4 w-4" />
                      {t("nav.profile")}
                    </Link>
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onClick={handleLogout}
                    className="cursor-pointer text-destructive"
                  >
                    <LogOut className="mr-2 h-4 w-4" />
                    {t("nav.signOut")}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          ) : !isAuthPage && (
            <>
              <Button variant="ghost" size="sm" asChild>
                <Link to="/login">{t("nav.signIn")}</Link>
              </Button>
              <Button size="sm" asChild>
                <Link to="/register">{t("nav.getStarted")}</Link>
              </Button>
            </>
          )}

          <AssistantHeaderSlot resetKey={pathname} />
          <LanguageSwitcher />
          <ThemeToggle />
        </div>

        {/* Mobile Menu Button */}
        <div className="xl:hidden flex items-center gap-2">
          <AssistantHeaderSlot resetKey={pathname} />
          <LanguageSwitcher />
          <ThemeToggle />
          {!isAuthPage && (
            <Button
              ref={menuButtonRef}
              variant="ghost"
              size="icon"
              onClick={() => setIsMenuOpen(!isMenuOpen)}
              aria-expanded={isMenuOpen}
              aria-controls="mobile-menu"
              aria-label={isMenuOpen ? t("a11y.closeMenu") : t("a11y.openMenu")}
            >
              {isMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </Button>
          )}
        </div>
      </div>

      {/* Mobile Menu */}
      <AnimatePresence>
        {isMenuOpen && !isAuthPage && (
          <motion.div
            id="mobile-menu"
            role="region"
            aria-label={t("a11y.mobileNavigation")}
            className="xl:hidden bg-background/95 backdrop-blur-md border-b border-border"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
          >
            <div className="container mx-auto px-6 py-4 space-y-3">
            {navItems.map(({ to, label }) => (
              <Link
                key={to}
                to={to}
                /* v8 ignore next */
                aria-current={isActive(to) ? "page" : undefined}
                className={cn("block py-2 pl-3 border-l-2 hover:text-foreground", /* v8 ignore next */ isActive(to) ? "text-foreground font-medium border-primary" : "text-muted-foreground border-transparent")}
                onClick={() => setIsMenuOpen(false)}
              >
                {label}
              </Link>
            ))}
            {isAuthenticated ? (
              <>
                {[...authNavItems, { to: "/profile", label: t("nav.profile") }].map(({ to, label }) => (
                  <Link
                    key={to}
                    to={to}
                    /* v8 ignore next */
                    aria-current={isActive(to) ? "page" : undefined}
                    className={cn("block py-2 pl-3 border-l-2 hover:text-foreground", /* v8 ignore next */ isActive(to) ? "text-foreground font-medium border-primary" : "text-muted-foreground border-transparent")}
                    onClick={() => setIsMenuOpen(false)}
                  >
                    {label}
                  </Link>
                ))}
                <button
                  onClick={handleLogout}
                  className="block py-2 text-destructive hover:text-destructive/80 w-full text-left"
                >
                  {t("nav.signOut")}
                </button>
              </>
            ) : (
              <>
                <Link
                  to="/login"
                  className="block py-2 text-muted-foreground hover:text-foreground"
                  onClick={() => setIsMenuOpen(false)}
                >
                  {t("nav.signIn")}
                </Link>
                <Button className="w-full" asChild>
                  <Link to="/register" onClick={() => setIsMenuOpen(false)}>
                    {t("nav.getStarted")}
                  </Link>
                </Button>
              </>
            )}
          </div>
        </motion.div>
      )}
      </AnimatePresence>
    </nav>
  );
}
