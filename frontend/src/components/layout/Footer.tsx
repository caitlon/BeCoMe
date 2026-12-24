import type { ReactNode } from "react";
import { Link } from "react-router";
import { useTranslation } from "react-i18next";
import { MessageSquare } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";

const LINK_CLASS =
  "text-sm text-muted-foreground hover:text-foreground transition-colors";

function FooterLink({
  to,
  className = LINK_CLASS,
  children,
}: Readonly<{ to: string; className?: string; children: ReactNode }>) {
  const { t } = useTranslation();

  if (to.startsWith("https://")) {
    return (
      <a href={to} target="_blank" rel="noopener noreferrer" className={className}>
        {children}
        <span className="sr-only">, {t("a11y.opensInNewTab")}</span>
      </a>
    );
  }
  return (
    <Link to={to} className={className}>
      {children}
    </Link>
  );
}

export function Footer() {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();

  return (
    <footer className="border-t border-border bg-card">
      <div className="container mx-auto px-6 py-12">
        {/* Logo & Description */}
        <div className="mb-8">
          <Link to="/" className="font-display text-xl font-medium">
            {t("brand.name")}
          </Link>
          <p className="mt-3 text-sm text-muted-foreground">
            {t("footer.description")}
          </p>
          <p className="mt-2 text-sm text-muted-foreground">
            <FooterLink
              to="https://www.linkedin.com/in/kuzmina-ekaterina/"
              className="text-foreground"
            >
              {t("footer.authorName")}
            </FooterLink>
            {": "}
            {t("footer.implementationLine")}
            {", "}
            {t("footer.implementationUniversity")}
          </p>
        </div>

        {/* 3-column grid */}
        <div className="grid grid-cols-1 md:grid-cols-3 md:justify-items-center gap-8 mb-8">
          {/* Product */}
          <div>
            <h4 className="font-medium text-sm mb-4">{t("footer.product")}</h4>
            <ul className="space-y-2">
              <li>
                <FooterLink to={isAuthenticated ? "/projects" : "/register"}>
                  {isAuthenticated ? t("nav.goToProjects") : t("nav.getStarted")}
                </FooterLink>
              </li>
              {!isAuthenticated && (
                <li>
                  <FooterLink to="/login">{t("nav.signIn")}</FooterLink>
                </li>
              )}
              <li>
                <FooterLink to="/about">{t("nav.about")}</FooterLink>
              </li>
              <li>
                <FooterLink to="/case-studies">{t("footer.caseStudies")}</FooterLink>
              </li>
            </ul>
          </div>

          {/* Method Authors */}
          <div>
            <h4 className="font-medium text-sm mb-4">
              {t("footer.methodAuthors")}
            </h4>
            <ul className="space-y-2">
              <li>
                <span className="text-sm text-muted-foreground">
                  {t("footer.vrana")}
                </span>
              </li>
              <li>
                <span className="text-sm text-muted-foreground">
                  {t("footer.tyrychtr")}
                </span>
              </li>
              <li>
                <span className="text-sm text-muted-foreground">
                  {t("footer.pelikan")}
                </span>
              </li>
              <li>
                <FooterLink to="https://www.czu.cz" className={`${LINK_CLASS} mt-2 block`}>
                  {t("footer.czuPrague")}
                </FooterLink>
              </li>
            </ul>
          </div>

          {/* Resources */}
          <div>
            <h4 className="font-medium text-sm mb-4">
              {t("footer.resources")}
            </h4>
            <ul className="space-y-2">
              <li>
                <FooterLink to="https://github.com/caitlon/BeCoMe">
                  {t("footer.github")}
                </FooterLink>
              </li>
              <li>
                <FooterLink to="/docs">{t("footer.documentation")}</FooterLink>
              </li>
              <li>
                <FooterLink to="/faq">{t("footer.faq")}</FooterLink>
              </li>
              <li>
                <FooterLink to="/privacy">{t("footer.privacy")}</FooterLink>
              </li>
              <li>
                <FooterLink to="/terms">{t("footer.terms")}</FooterLink>
              </li>
            </ul>
          </div>
        </div>

        {/* Feedback section */}
        <div className="text-center mb-8 pb-8 border-b border-border">
          <div className="flex items-center justify-center gap-2 mb-2">
            <MessageSquare className="h-4 w-4 text-muted-foreground" />
            <h4 className="font-medium text-sm">{t("footer.feedback")}</h4>
          </div>
          <p className="text-sm text-muted-foreground">
            {t("footer.feedbackText")}{" "}
            <FooterLink
              to="https://github.com/caitlon/BeCoMe/issues"
              className="text-foreground"
            >
              {t("footer.github")}
            </FooterLink>
          </p>
        </div>

        {/* Copyright */}
        <div className="flex flex-col md:flex-row justify-between items-center gap-4">
          {/* The prerendered year is the build year and may differ from the viewer's. */}
          <p className="text-sm text-muted-foreground">
            © <span suppressHydrationWarning>{new Date().getFullYear()}</span> {t("brand.name")}.{" "}
            {t("footer.copyright")}
          </p>
          <p className="text-sm text-muted-foreground">{t("footer.methodBy")}</p>
        </div>
      </div>
    </footer>
  );
}
