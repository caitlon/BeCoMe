import { useEffect } from "react";
import { Link } from "react-router";
import { motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { ArrowRight, BookOpen, FileText } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { PageShell } from "@/components/layout/PageShell";
import { HeroSection } from "@/components/layout/HeroSection";
import { useAuth } from "@/contexts/AuthContext";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { fadeInUp } from "@/lib/motion";

const About = () => {
  const { t } = useTranslation("about");
  const { t: tCommon } = useTranslation();
  const { isAuthenticated } = useAuth();
  useDocumentTitle(tCommon("pageTitle.about"));

  useEffect(() => {
    window.scrollTo(0, 0);
  }, []);

  return (
    <PageShell variant="content" footer>
      <HeroSection title={t("hero.title")} subtitle={t("hero.subtitle")} />

      {/* Introduction */}
      <section className="py-12 md:py-16">
        <div className="container mx-auto px-6">
          <div className="max-w-3xl mx-auto">
            <motion.div {...fadeInUp}>
              <h2 className="text-section-title mb-6">
                {t("challenge.title")}
              </h2>
              <div className="prose prose-neutral dark:prose-invert">
                <p className="text-muted-foreground leading-relaxed mb-4">
                  {t("challenge.paragraph1")}
                </p>
                <p className="text-muted-foreground leading-relaxed">
                  {t("challenge.paragraph2")}
                </p>
              </div>
            </motion.div>
          </div>
        </div>
      </section>

      {/* The Method */}
      <section className="py-12 md:py-16 bg-card">
        <div className="container mx-auto px-6">
          <div className="max-w-3xl mx-auto">
            <motion.div
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.5 }}
            >
              <h2 className="text-section-title mb-6">
                {t("method.title")}
              </h2>
              <div className="prose prose-neutral dark:prose-invert">
                <p className="text-muted-foreground leading-relaxed mb-4">
                  {t("method.paragraph1")}
                </p>
                <p className="text-muted-foreground leading-relaxed mb-6">
                  {t("method.paragraph2")}
                </p>
              </div>
              <Button variant="outline" asChild className="gap-2">
                <Link to="/docs">
                  <FileText className="icon-sm" />
                  {t("method.learnMore")}
                </Link>
              </Button>
            </motion.div>
          </div>
        </div>
      </section>

      {/* Applications */}
      <section className="py-12 md:py-16">
        <div className="container mx-auto px-6">
          <div className="max-w-3xl mx-auto">
            <motion.div
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.5 }}
            >
              <h2 className="text-section-title mb-6">
                {t("applications.title")}
              </h2>
              <p className="text-muted-foreground leading-relaxed mb-6">
                {t("applications.subtitle")}
              </p>
              <ul className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {[
                  "applications.items.stateSecurity",
                  "applications.items.publicHealth",
                  "applications.items.investment",
                  "applications.items.floods",
                  "applications.items.energy",
                  "applications.items.itContracts",
                  "applications.items.budget",
                  "applications.items.risk",
                ].map((key) => (
                  <li
                    key={key}
                    className="flex items-center gap-2 text-muted-foreground"
                  >
                    <div className="w-1.5 h-1.5 rounded-full bg-primary" />
                    {t(key)}
                  </li>
                ))}
              </ul>
            </motion.div>
          </div>
        </div>
      </section>

      {/* Authors */}
      <section className="py-12 md:py-16 bg-card">
        <div className="container mx-auto px-6">
          <div className="max-w-3xl mx-auto">
            <motion.div
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.5 }}
            >
              <h2 className="text-section-title mb-6">
                {t("authors.title")}
              </h2>
              <Card>
                <CardContent className="pt-6">
                  <div className="flex flex-col items-center gap-4 text-center">
                    <div className="w-12 h-12 rounded-full bg-secondary flex items-center justify-center">
                      <BookOpen className="icon-md text-muted-foreground" />
                    </div>
                    <div>
                      <p className="font-medium">{t("authors.vrana")}</p>
                      <p className="font-medium">{t("authors.tyrychtr")}</p>
                      <p className="font-medium">{t("authors.pelikan")}</p>
                      <p className="text-sm text-muted-foreground mt-2">
                        {t("authors.department")}
                        <br />
                        {t("authors.faculty")}
                        <br />
                        {t("authors.university")}
                      </p>
                    </div>
                  </div>
                  <div className="mt-6 pt-4 border-t text-center">
                    <p className="text-xs text-muted-foreground break-words">
                      <strong>{t("authors.citation")}</strong>{" "}
                      {t("authors.citationText")}
                    </p>
                    <p className="text-xs text-muted-foreground mt-2">
                      {t("authors.builtBy")}
                    </p>
                  </div>
                </CardContent>
              </Card>
            </motion.div>
          </div>
        </div>
      </section>

      {/* CTA Section */}
      <section className="py-16 bg-inverse text-inverse-foreground">
        <div className="container mx-auto px-6 text-center">
          <h2 className="text-section-title mb-4">
            {t("cta.title")}
          </h2>
          <p className="text-inverse-foreground/80 mb-8 max-w-xl mx-auto">
            {t("cta.subtitle")}
          </p>
          <div className="flex flex-col sm:flex-row gap-4 justify-center">
            <Button size="lg" className="bg-inverse-foreground text-inverse hover:bg-inverse-foreground/90" asChild>
              <Link to="/case-studies">{t("cta.viewCaseStudies")}</Link>
            </Button>
            <Button
              variant="outline"
              size="lg"
              className="gap-2 bg-transparent border-inverse-foreground/30 text-inverse-foreground hover:bg-inverse-foreground/10 hover:text-inverse-foreground"
              asChild
            >
              <Link to={isAuthenticated ? "/projects" : "/register"}>
                {isAuthenticated ? tCommon("nav.goToProjects") : t("cta.startProject")}
                <ArrowRight className="icon-sm" />
              </Link>
            </Button>
          </div>
        </div>
      </section>
    </PageShell>
  );
};

export default About;
