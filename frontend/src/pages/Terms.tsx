import "@/i18n/english/terms";
import { Link } from "react-router";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { PageShell } from "@/components/layout/PageShell";
import { HeroSection } from "@/components/layout/HeroSection";
import { LegalList } from "@/components/LegalList";
import { Button } from "@/components/ui/button";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { fadeInUp } from "@/lib/motion";

/** Sections that are a heading and one paragraph, in the order they appear on the page. */
const PLAIN_SECTIONS = ["results", "assistant"] as const;
const CLOSING_SECTIONS = ["account", "warranty", "law"] as const;

const Terms = () => {
  const { t } = useTranslation("terms");
  const { t: tCommon } = useTranslation();
  useDocumentTitle(tCommon("pageTitle.terms"));

  const renderSection = (key: string) => (
    <motion.div key={key} {...fadeInUp}>
      <h2 className="text-section-title mb-4">{t(`${key}.heading`)}</h2>
      <p className="text-muted-foreground leading-relaxed">{t(`${key}.body`)}</p>
    </motion.div>
  );

  return (
    <PageShell variant="content" footer>
      <HeroSection title={t("meta.title")} subtitle={t("meta.subtitle")} />

      <section className="py-12 md:py-16">
        <div className="container mx-auto px-6">
          <div className="max-w-3xl mx-auto space-y-12">
            <motion.p {...fadeInUp} className="text-sm text-muted-foreground">
              {t("meta.updated")}
            </motion.p>

            <motion.div {...fadeInUp}>
              <h2 className="text-section-title mb-4">{t("operator.heading")}</h2>
              <p className="text-muted-foreground leading-relaxed">{t("operator.body")}</p>
              <p className="mt-3">
                <a
                  href={`mailto:${t("operator.email")}`}
                  className="underline underline-offset-4 hover:text-foreground"
                >
                  {t("operator.email")}
                </a>
              </p>
            </motion.div>

            {PLAIN_SECTIONS.map(renderSection)}

            <motion.div {...fadeInUp}>
              <h2 className="text-section-title mb-4">{t("rules.heading")}</h2>
              <p className="text-muted-foreground leading-relaxed">{t("rules.intro")}</p>
              <LegalList items={t("rules.items", { returnObjects: true })} />
            </motion.div>

            {CLOSING_SECTIONS.map(renderSection)}

            <motion.div {...fadeInUp}>
              <h2 className="text-section-title mb-4">{t("privacy.heading")}</h2>
              <p className="text-muted-foreground leading-relaxed">{t("privacy.body")}</p>
              <Button
                variant="secondary"
                className="mt-6 h-auto min-h-10 max-w-full whitespace-normal text-center"
                asChild
              >
                <Link to="/privacy">{t("privacy.link")}</Link>
              </Button>
            </motion.div>
          </div>
        </div>
      </section>
    </PageShell>
  );
};

export default Terms;
