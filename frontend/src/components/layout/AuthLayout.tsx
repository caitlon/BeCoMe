import { useEffect, useRef } from "react";
import { m as motion } from "framer-motion";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { PageShell } from "@/components/layout/PageShell";

interface AuthLayoutProps {
  title: string;
  children: React.ReactNode;
  /**
   * Names a screen that stands in for the page's form. When it comes or goes, the heading takes
   * the focus, because the control that changed the screen has gone with it.
   */
  screen?: string;
}

export function AuthLayout({ title, children, screen }: Readonly<AuthLayoutProps>) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const shownScreen = useRef(screen);

  // A page that opens is RouteAnnouncer's, so the first screen takes no focus.
  useEffect(() => {
    if (shownScreen.current === screen) return;
    shownScreen.current = screen;
    headingRef.current?.focus();
  }, [screen]);

  return (
    <PageShell variant="content" mainClassName="flex-1 flex items-center justify-center py-12 px-6">
        <motion.div
          className="w-full max-w-md"
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4 }}
        >
          <Card className="border-border/50">
            <CardHeader className="text-center pb-2">
              <CardTitle
                as="h1"
                ref={headingRef}
                tabIndex={-1}
                className="font-display text-2xl font-normal outline-hidden"
              >
                {title}
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-6">{children}</CardContent>
          </Card>
        </motion.div>
    </PageShell>
  );
}
