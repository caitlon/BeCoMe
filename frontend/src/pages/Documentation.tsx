import "@/i18n/english/docs";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  BookOpen,
  ChevronRight,
  Users,
  Calculator,
  BarChart3,
  FileText,
  Sparkles,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { HeroSection } from "@/components/layout/HeroSection";
import { PageShell } from "@/components/layout/PageShell";
import { SidebarNav, type SidebarNavItem } from "@/components/layout/SidebarNav";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { MEASURE_STROKES } from "@/components/visualizations/measure-labels";
import { useAssistantGuide } from "@/components/assistant";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useScrollSpy } from "@/hooks/useScrollSpy";

const baseSectionIds = ["getting-started", "expert-opinions", "results", "visualization", "glossary"] as const;
const sectionIdsWithAssistant: readonly string[] = [
  "getting-started",
  "expert-opinions",
  "results",
  "visualization",
  "assistant",
  "glossary",
];

interface StepListProps {
  readonly keyPrefix: string;
  readonly t: (key: string) => string;
}

/** The four numbered steps of one "getting started" card. */
function StepList({ keyPrefix, t }: StepListProps) {
  return (
    <ol className="space-y-2">
      {[1, 2, 3, 4].map((step) => (
        <li key={step} className="flex items-start gap-3 text-muted-foreground">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground text-xs font-medium">
            {step}
          </span>
          {t(`${keyPrefix}.step${step}`)}
        </li>
      ))}
    </ol>
  );
}

const Documentation = () => {
  const { t } = useTranslation("docs");
  const { t: tCommon } = useTranslation();
  useDocumentTitle(tCommon("pageTitle.documentation"));

  // The assistant's entry, id and section all wait for the guide module, so none shows without the others.
  const loadedGuide = useAssistantGuide();
  // A render error in the guide's section or label drops the entry and the id with it.
  const [guideFailed, setGuideFailed] = useState(false);
  const guide = guideFailed ? null : loadedGuide;
  const dropGuide = () => setGuideFailed(true);
  const sectionIds = useMemo(() => (guide ? sectionIdsWithAssistant : baseSectionIds), [guide]);
  const { activeId, scrollToSection } = useScrollSpy(sectionIds, "getting-started");

  const assistantItem: SidebarNavItem[] = guide
    ? [
        {
          id: "assistant",
          label: (
            <ErrorBoundary fallback={null} onError={dropGuide}>
              <guide.AssistantDocsNavLabel />
            </ErrorBoundary>
          ),
          icon: Sparkles,
        },
      ]
    : [];

  const tocItems: SidebarNavItem[] = [
    { id: "getting-started", label: t("gettingStarted.title"), icon: BookOpen },
    { id: "expert-opinions", label: t("expertOpinions.title"), icon: Users },
    { id: "results", label: t("results.title"), icon: Calculator },
    { id: "visualization", label: t("visualization.title"), icon: BarChart3 },
    ...assistantItem,
    { id: "glossary", label: t("glossary.title"), icon: FileText },
  ];

  return (
    <PageShell variant="content" footer mainClassName="flex-1 flex flex-col">
      <HeroSection title={t("title")} subtitle={t("subtitle")} align="left" spacing="compact" />

      <section className="flex-1 py-8 md:py-12">
        <div className="container mx-auto px-6">
          <div className="flex flex-col lg:flex-row gap-8">
            <SidebarNav
              title={t("tableOfContents")}
              items={tocItems}
              activeId={activeId}
              onNavigate={scrollToSection}
            />

            <div className="flex-1 max-w-3xl">
              <section id="getting-started" className="mb-12">
                <h2 className="text-section-title mb-4">
                  {t("gettingStarted.title")}
                </h2>
                <p className="text-muted-foreground mb-6">
                  {t("gettingStarted.intro")}
                </p>

                <div className="space-y-6">
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-lg">
                        {t("gettingStarted.createProject.title")}
                      </CardTitle>
                    </CardHeader>
                    <CardContent>
                      <StepList keyPrefix="gettingStarted.createProject" t={t} />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardHeader>
                      <CardTitle className="text-lg">
                        {t("gettingStarted.inviteExperts.title")}
                      </CardTitle>
                    </CardHeader>
                    <CardContent>
                      <p className="text-sm text-muted-foreground mb-4">
                        {t("gettingStarted.inviteExperts.description")}
                      </p>
                      <StepList keyPrefix="gettingStarted.inviteExperts" t={t} />
                    </CardContent>
                  </Card>
                </div>
              </section>

              <section id="expert-opinions" className="mb-12">
                <h2 className="text-section-title mb-4">
                  {t("expertOpinions.title")}
                </h2>
                <p className="text-muted-foreground mb-6">
                  {t("expertOpinions.intro")}
                </p>

                <div className="space-y-6">
                  <Card>
                    <CardHeader>
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-lg bg-primary/10 flex items-center justify-center">
                          <Calculator className="icon-md text-primary" />
                        </div>
                        <CardTitle className="text-lg">
                          {t("expertOpinions.crisp.title")}
                        </CardTitle>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-3">
                      <p className="text-muted-foreground">
                        {t("expertOpinions.crisp.description")}
                      </p>
                      <p className="text-sm font-mono bg-muted px-3 py-2 rounded">
                        {t("expertOpinions.crisp.example")}
                      </p>
                    </CardContent>
                  </Card>

                  <Card>
                    <CardHeader>
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-lg bg-primary/10 flex items-center justify-center">
                          <BarChart3 className="icon-md text-primary" />
                        </div>
                        <CardTitle className="text-lg">
                          {t("expertOpinions.fuzzy.title")}
                        </CardTitle>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <p className="text-muted-foreground">
                        {t("expertOpinions.fuzzy.description")}
                      </p>
                      <ul className="space-y-2">
                        <li className="flex items-start gap-2 text-muted-foreground">
                          <ChevronRight className="icon-md shrink-0 text-primary" />
                          <span>
                            <strong>{t("expertOpinions.fuzzy.lowerLabel")}</strong>{" "}
                            {t("expertOpinions.fuzzy.lower")}
                          </span>
                        </li>
                        <li className="flex items-start gap-2 text-muted-foreground">
                          <ChevronRight className="icon-md shrink-0 text-primary" />
                          <span>
                            <strong>{t("expertOpinions.fuzzy.peakLabel")}</strong>{" "}
                            {t("expertOpinions.fuzzy.peak")}
                          </span>
                        </li>
                        <li className="flex items-start gap-2 text-muted-foreground">
                          <ChevronRight className="icon-md shrink-0 text-primary" />
                          <span>
                            <strong>{t("expertOpinions.fuzzy.upperLabel")}</strong>{" "}
                            {t("expertOpinions.fuzzy.upper")}
                          </span>
                        </li>
                      </ul>
                      <p className="text-sm font-mono bg-muted px-3 py-2 rounded">
                        {t("expertOpinions.fuzzy.example")}
                      </p>
                      <p className="text-sm text-muted-foreground italic">
                        {t("expertOpinions.fuzzy.rule")}
                      </p>
                    </CardContent>
                  </Card>

                  <Card>
                    <CardHeader>
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-lg bg-primary/10 flex items-center justify-center">
                          <Users className="icon-md text-primary" />
                        </div>
                        <CardTitle className="text-lg">
                          {t("expertOpinions.likert.title")}
                        </CardTitle>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <p className="text-muted-foreground">
                        {t("expertOpinions.likert.description")}
                      </p>
                      <ul className="space-y-1 text-sm">
                        {[
                          "stronglyDisagree",
                          "ratherDisagree",
                          "neutral",
                          "ratherAgree",
                          "stronglyAgree",
                        ].map((key) => (
                          <li
                            key={key}
                            className="font-mono text-muted-foreground"
                          >
                            {t(`expertOpinions.likert.scale.${key}`)}
                          </li>
                        ))}
                      </ul>
                      <p className="text-sm font-mono bg-muted px-3 py-2 rounded">
                        {t("expertOpinions.likert.example")}
                      </p>
                      <p className="text-sm text-muted-foreground">
                        {t("expertOpinions.likert.verdict")}
                      </p>
                    </CardContent>
                  </Card>
                </div>
              </section>

              <section id="results" className="mb-12">
                <h2 className="text-section-title mb-4">
                  {t("results.title")}
                </h2>
                <p className="text-muted-foreground mb-6">{t("results.intro")}</p>

                <div className="space-y-4">
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-lg">
                        {t("results.bestCompromise.title")}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2">
                      <p className="text-muted-foreground">
                        {t("results.bestCompromise.description")}
                      </p>
                      <p className="text-sm text-muted-foreground">
                        {t("results.bestCompromise.centroid")}
                      </p>
                    </CardContent>
                  </Card>

                  <div className="grid md:grid-cols-2 gap-4">
                    <Card>
                      <CardHeader>
                        <CardTitle className="text-base">
                          {t("results.arithmeticMean.title")}
                        </CardTitle>
                      </CardHeader>
                      <CardContent>
                        <p className="text-sm text-muted-foreground">
                          {t("results.arithmeticMean.description")}
                        </p>
                      </CardContent>
                    </Card>

                    <Card>
                      <CardHeader>
                        <CardTitle className="text-base">
                          {t("results.median.title")}
                        </CardTitle>
                      </CardHeader>
                      <CardContent>
                        <p className="text-sm text-muted-foreground">
                          {t("results.median.description")}
                        </p>
                      </CardContent>
                    </Card>
                  </div>

                  <Card>
                    <CardHeader>
                      <CardTitle className="text-lg">
                        {t("results.maxError.title")}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2">
                      <p className="text-muted-foreground">
                        {t("results.maxError.description")}
                      </p>
                      <p className="text-sm text-muted-foreground italic">
                        {t("results.maxError.interpretation")}
                      </p>
                    </CardContent>
                  </Card>
                </div>
              </section>

              <section id="visualization" className="mb-12">
                <h2 className="text-section-title mb-4">
                  {t("visualization.title")}
                </h2>
                <p className="text-muted-foreground mb-6">
                  {t("visualization.description")}
                </p>

                <Card>
                  <CardContent className="pt-6">
                    <ul className="space-y-3">
                      {[
                        { key: "xAxis", line: null },
                        { key: "yAxis", line: null },
                        { key: "opinions", line: { stroke: "hsl(var(--muted-foreground))", strokeWidth: 1 } },
                        { key: "mean", line: MEASURE_STROKES.mean },
                        { key: "median", line: MEASURE_STROKES.median },
                        { key: "best", line: MEASURE_STROKES.best },
                      ].map((item) => (
                        <li
                          key={item.key}
                          className="flex items-center gap-3 text-muted-foreground"
                        >
                          <svg className="w-6 h-1 shrink-0" viewBox="0 0 24 4" aria-hidden="true">
                            {item.line && <line x1="0" x2="24" y1="2" y2="2" {...item.line} />}
                          </svg>
                          {t(`visualization.elements.${item.key}`)}
                        </li>
                      ))}
                    </ul>
                    <p className="mt-4 text-sm text-muted-foreground italic">
                      {t("visualization.tip")}
                    </p>
                  </CardContent>
                </Card>
              </section>

              {guide && (
                <ErrorBoundary fallback={null} onError={dropGuide}>
                  <guide.AssistantDocsSection />
                </ErrorBoundary>
              )}

              <section id="glossary" className="mb-12">
                <h2 className="text-section-title mb-4">
                  {t("glossary.title")}
                </h2>

                <div className="space-y-4">
                  {["fuzzyNumber", "centroid", "membership", "aggregation"].map(
                    (term) => (
                      <Card key={term}>
                        <CardHeader className="pb-2">
                          <CardTitle className="text-base font-medium">
                            {t(`glossary.${term}.term`)}
                          </CardTitle>
                        </CardHeader>
                        <CardContent>
                          <p className="text-sm text-muted-foreground">
                            {t(`glossary.${term}.definition`)}
                          </p>
                        </CardContent>
                      </Card>
                    )
                  )}
                </div>
              </section>
            </div>
          </div>
        </div>
      </section>
    </PageShell>
  );
};

export default Documentation;
