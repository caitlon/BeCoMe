import { Link, useLocation } from "react-router";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { ThemeToggle } from "@/components/ThemeToggle";
import { LanguageSwitcher } from "@/components/LanguageSwitcher";
import { AssistantHeaderSlot } from "@/components/assistant";
import { useAuth } from "@/contexts/AuthContext";
import { useState, useEffect, useRef, type MouseEvent } from "react";
import { Menu, X, ChevronDown, User, LogOut } from "lucide-react";
import { Avatar, AvatarImage, AvatarFallback } from "@/components/ui/avatar";
import { AnimatePresence } from "@/components/Motion";
import { cn } from "@/lib/utils";
import { m as motion } from "framer-motion";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useToast } from "@/hooks/use-toast";
import { CSRF_INVALID_CODE, HttpError } from "@/lib/errors";
import { fullName, initials } from "@/lib/names";
import { useMediaQuery } from "@/hooks/use-media-query";

export function Navbar() {
  const { t } = useTranslation();
  const { isAuthenticated, user, logout } = useAuth();
  const { toast } = useToast();
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [isScrolled, setIsScrolled] = useState(false);
  const { pathname } = useLocation();
  const isWide = useMediaQuery("(min-width: 80rem)");
  const navRef = useRef<HTMLElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);

  // The navbar outlives the page. A new page starts at the top (RouteAnnouncer scrolls there)
  // with the menu closed, whatever the navigation was: a link, Back or a redirect.
  const [shownPathname, setShownPathname] = useState(pathname);
  if (shownPathname !== pathname) {
    setShownPathname(pathname);
    setIsMenuOpen(false);
    setIsScrolled(false);
  }
  // The wide layout has no menu, so a window that grows to it must not leave one open.
  if (isWide && isMenuOpen) setIsMenuOpen(false);

  useEffect(() => {
    const handleScroll = () => {
      setIsScrolled(globalThis.scrollY > 10);
    };
    globalThis.addEventListener("scroll", handleScroll, { passive: true });
    // A visitor may have scrolled the page before the app came, or reloaded it further down.
    handleScroll();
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

  // While the menu is open, Tab does not leave the header and Escape closes the menu.
  useEffect(() => {
    if (!isMenuOpen) return;
    const listening = new AbortController();
    const listen = <K extends keyof DocumentEventMap>(type: K, listener: (e: DocumentEventMap[K]) => void) =>
      document.addEventListener(type, listener, { signal: listening.signal });
    // Set while a Tab is held down: only a focus that this key moved out of the header is taken back.
    let tab: { backward: boolean; scrollY: number } | null = null;
    const forgetTab = () => {
      tab = null;
    };

    listen("keydown", (e) => {
      if (e.key === "Tab") {
        // From the page, a dialog or a toast the person goes on where they are.
        const isInHeader = navRef.current?.contains(document.activeElement);
        tab = isInHeader ? { backward: e.shiftKey, scrollY: globalThis.scrollY } : null;
      }
      // A dialog or a dropdown over the menu has already used a prevented Escape.
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      setIsMenuOpen(false);
      menuButtonRef.current?.focus();
    });
    listen("keyup", forgetTab);
    listen("pointerdown", forgetTab);
    listen("focusin", (e) => {
      const nav = navRef.current;
      if (!tab || !nav || nav.contains(e.target as Node)) return;
      // The wide-layout row is in the DOM too, but not rendered.
      const inHeader = Array.from(nav.querySelectorAll<HTMLElement>("a[href], button")).filter(
        (element) => element.getClientRects().length > 0
      );
      // The page behind the menu has scrolled to the control that had the focus for a moment. It goes
      // back first: in WebKit it would stop the menu that scrolls to its own control.
      globalThis.scrollTo({ top: tab.scrollY, behavior: "instant" });
      inHeader[tab.backward ? inHeader.length - 1 : 0]?.focus();
    });
    return () => listening.abort();
  }, [isMenuOpen]);

  // The pressed link goes together with the menu. A new page takes the focus itself (RouteAnnouncer);
  // the page that is open already, or one that opens in another tab, leaves it to the menu's button.
  const followMenuLink = (event: MouseEvent<HTMLAnchorElement>) => {
    setIsMenuOpen(false);
    const opensElsewhere = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
    if (opensElsewhere || event.currentTarget.pathname === pathname) menuButtonRef.current?.focus();
  };

  const isAuthPage = ['/login', '/register'].includes(pathname);
  const displayName = user ? fullName(user.first_name, user.last_name) : "";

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
    { to: "/onboarding", label: t("nav.takeTour") },
  ];

  const links = isAuthenticated ? [...navItems, ...authNavItems] : navItems;
  const mobileLinks = isAuthenticated
    ? [...links, { to: "/profile", label: t("nav.profile") }]
    : links;

  return (
    <nav
      ref={navRef}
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
        <Link
          to="/"
          className="font-display text-2xl font-medium tracking-tight"
        >
          {t("brand.name")}
        </Link>

        <div className="hidden xl:flex items-center gap-6">
          {links.map(({ to, label }) => (
            <Button key={to} variant="ghost" size="sm" className={cn(isActive(to) && "text-foreground border-b-2 border-primary rounded-none")} asChild>
              <Link to={to} aria-current={isActive(to) ? "page" : undefined}>{label}</Link>
            </Button>
          ))}
          {isAuthenticated ? (
            /* A new page gets a new menu, so an open one closes at once and moves no focus. */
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
                        user ? initials(user.first_name, user.last_name) : ""
                      }
                    </AvatarFallback>
                  </Avatar>
                  <span className="text-sm max-w-36 truncate" title={displayName}>
                    {displayName}
                  </span>
                  <ChevronDown className="icon-sm" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-48">
                <DropdownMenuItem asChild>
                  <Link to="/profile" className="cursor-pointer">
                    <User className="mr-2 icon-sm" />
                    {t("nav.profile")}
                  </Link>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onClick={handleLogout}
                  className="cursor-pointer text-destructive"
                >
                  <LogOut className="mr-2 icon-sm" />
                  {t("nav.signOut")}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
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
              {isMenuOpen ? <X className="icon-sm" /> : <Menu className="icon-sm" />}
            </Button>
          )}
        </div>
      </div>

      <AnimatePresence>
        {isMenuOpen && !isAuthPage && (
          <motion.div
            id="mobile-menu"
            role="region"
            aria-label={t("a11y.mobileNavigation")}
            className="xl:hidden max-h-[calc(100dvh-4rem)] scroll-py-2 overflow-y-auto overscroll-contain bg-background/95 backdrop-blur-md border-b border-border"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
          >
            <div className="container mx-auto px-6 py-4 space-y-3">
            {mobileLinks.map(({ to, label }) => (
              <Link
                key={to}
                to={to}
                /* v8 ignore next */
                aria-current={isActive(to) ? "page" : undefined}
                className={cn("block py-2 pl-3 border-l-2 hover:text-foreground", /* v8 ignore next */ isActive(to) ? "text-foreground font-medium border-primary" : "text-muted-foreground border-transparent")}
                onClick={followMenuLink}
              >
                {label}
              </Link>
            ))}
            {isAuthenticated ? (
              <button
                onClick={handleLogout}
                className="block py-2 text-destructive hover:text-destructive/90 w-full text-left"
              >
                {t("nav.signOut")}
              </button>
            ) : (
              <>
                <Link
                  to="/login"
                  className="block py-2 text-muted-foreground hover:text-foreground"
                  onClick={followMenuLink}
                >
                  {t("nav.signIn")}
                </Link>
                <Button className="w-full" asChild>
                  <Link to="/register" onClick={followMenuLink}>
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
