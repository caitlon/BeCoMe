import { Fragment, useId } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Progress } from "@/components/ui/progress";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { ProjectWithRole, Opinion, CalculationResult } from "@/types/api";
import { CentroidBarChart } from "@/components/visualizations/CentroidBarChart";
import { AssistantResultSlot } from "@/components/assistant";
import { cn } from "@/lib/utils";
import { TriangleVisualization } from "./TriangleVisualization";
import { OpinionLandscape } from "./OpinionLandscape";

interface ResultsSectionProps {
  result: CalculationResult | null;
  project: ProjectWithRole;
  showIndividual: boolean;
  setShowIndividual: (v: boolean) => void;
  chart: string;
  setChart: (v: string) => void;
  showCalculations: boolean;
  setShowCalculations: (v: boolean) => void;
  opinions: Opinion[];
  /** The result request failed; shown instead of the empty state while there is no result. */
  loadFailed?: boolean;
  onRetry?: () => void;
}

/** The three values in one line. To the eye their order tells which is which; a screen reader hears it. */
function TriangleValues({ values }: { readonly values: CalculationResult["median"] }) {
  const { t } = useTranslation();
  // `relative` keeps the hidden names inside the line, so that they scroll with it and not with the page.
  return (
    <div className="relative font-mono text-sm whitespace-nowrap tabular-nums overflow-x-auto">
      {(["lower", "peak", "upper"] as const).map((bound, index) => (
        <Fragment key={bound}>
          {index > 0 && <span aria-hidden="true"> | </span>}
          <span className="sr-only">{t(`fuzzy.${bound}`)}: </span>
          {values[bound].toFixed(2)}
        </Fragment>
      ))}
    </div>
  );
}

export const ResultsSection = ({
  result,
  project,
  showIndividual,
  setShowIndividual,
  chart,
  setChart,
  showCalculations,
  setShowCalculations,
  opinions,
  loadFailed = false,
  onRetry,
}: ResultsSectionProps) => {
  const { t } = useTranslation("projects");
  const { t: tFuzzy } = useTranslation();
  const showIndividualId = useId();

  if (!result && loadFailed) {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
          <span>{t("detail.resultsLoadFailed")}</span>
          <Button variant="outline" size="sm" onClick={onRetry}>
            {tFuzzy("errors.retry")}
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  if (!result || opinions.length === 0) {
    return (
      <Card>
        <CardContent className="py-16 text-center">
          <p className="text-muted-foreground">
            {t("detail.noResults")}
          </p>
        </CardContent>
      </Card>
    );
  }

  const scaleRange = project.scale_max - project.scale_min;
  // Only for the progress bar: its width and the value it announces. The verdict that reads this same share
  // against its thresholds lives in the backend; see agreement_level below.
  const errorPercent = (result.max_error / scaleRange) * 100;
  const measuresCoincide =
    Math.abs(result.arithmetic_mean.centroid - result.median.centroid) < 0.01 &&
    Math.abs(result.median.centroid - result.best_compromise.centroid) < 0.01;

  // The rule that reads Δmax against the scale lives in the backend, so that this
  // page and the PDF export cannot label the same result differently.
  const agreementLevel = result.agreement_level;
  const upperStep = result.likert_upper_value ?? null;
  const agreementClasses = {
    high: {
      badge: "bg-success text-success-foreground",
      progress: "[&>div]:bg-success",
    },
    moderate: {
      badge: "bg-warning text-warning-foreground",
      progress: "[&>div]:bg-warning",
    },
    low: {
      badge: "bg-error text-error-foreground",
      progress: "[&>div]:bg-error",
    },
  }[agreementLevel];

  return (
    <div className="space-y-6">
      <Card className="border-2 border-primary">
        <CardHeader>
          <CardTitle as="h2" className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {t("detail.bestCompromise")}
            <Badge className="text-xs">{t("detail.resultBadge")}</Badge>
            <span className="text-sm font-normal text-muted-foreground ml-auto">
              (ΓΩMean)
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-center mb-4">
            <div className="text-xs text-muted-foreground uppercase">{t("detail.resultValue")}</div>
            <div className="flex items-baseline justify-center gap-2 flex-wrap">
              <span className="font-mono text-4xl font-bold text-primary">
                {result.best_compromise.centroid.toFixed(2)}
              </span>
              <span className="font-mono text-sm text-muted-foreground">
                ± {result.max_error.toFixed(2)}
              </span>
            </div>
            <div className="mt-2">
              <Badge className={cn("text-xs font-normal", agreementClasses.badge)}>
                {t(`detail.confidenceLevel.${agreementLevel}`)}
              </Badge>
            </div>
            <AssistantResultSlot projectId={project.id} />
          </div>
          {/* The columns give way to a long word of a caption. When the three cannot stand side by side, the last goes below. */}
          <div className="flex flex-wrap gap-x-4 gap-y-2 text-center border-t pt-4 max-[24rem]:gap-x-2">
            <div className="flex-1">
              <div className="text-xs text-muted-foreground">{tFuzzy("fuzzy.lower")}</div>
              <div className="font-mono text-sm text-secondary-foreground">
                {result.best_compromise.lower.toFixed(2)}
              </div>
            </div>
            <div className="flex-1">
              <div className="text-xs text-muted-foreground">{tFuzzy("fuzzy.peak")}</div>
              <div className="font-mono text-sm text-secondary-foreground">
                {result.best_compromise.peak.toFixed(2)}
              </div>
            </div>
            <div className="flex-1">
              <div className="text-xs text-muted-foreground">{tFuzzy("fuzzy.upper")}</div>
              <div className="font-mono text-sm text-secondary-foreground">
                {result.best_compromise.upper.toFixed(2)}
              </div>
            </div>
          </div>
          {result.likert_value !== null && (
            <div className="border-t mt-4 pt-4 text-center">
              {/* The interpreter returns only 0, 25, 50, 75 or 100, so a step is translated
                  by its number and the page follows the interface language. */}
              <p>
                {upperStep === null
                  ? t("detail.agreementScale.closest", {
                      step: t(`detail.agreementScale.step.${result.likert_value}`),
                      value: result.likert_value,
                    })
                  : t("detail.agreementScale.between", {
                      step: t(`detail.agreementScale.step.${result.likert_value}`),
                      value: result.likert_value,
                      upperStep: t(`detail.agreementScale.step.${upperStep}`),
                      upperValue: upperStep,
                    })}
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                {t("detail.agreementScale.notAgreement")}
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      <Collapsible open={showCalculations} onOpenChange={setShowCalculations}>
        <CollapsibleTrigger asChild>
          <Button
            variant="ghost"
            className="w-full justify-between px-2 text-muted-foreground [&[data-state=open]>svg]:rotate-180"
          >
            <span className="text-sm font-medium">{t("detail.supportingCalcs")}</span>
            <ChevronDown className="icon-sm transition-transform" />
          </Button>
        </CollapsibleTrigger>
        <CollapsibleContent className="pt-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">{t("detail.arithmeticMean")}</CardTitle>
              </CardHeader>
              <CardContent>
                <TriangleValues values={result.arithmetic_mean} />
                <div className="text-xs text-muted-foreground mt-1">
                  {tFuzzy("fuzzy.centroid")}: {result.arithmetic_mean.centroid.toFixed(2)}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">{t("detail.median")}</CardTitle>
              </CardHeader>
              <CardContent>
                <TriangleValues values={result.median} />
                <div className="text-xs text-muted-foreground mt-1">
                  {tFuzzy("fuzzy.centroid")}: {result.median.centroid.toFixed(2)}
                </div>
              </CardContent>
            </Card>
          </div>
        </CollapsibleContent>
      </Collapsible>

      <Card>
        <CardContent className="pt-6">
          <div className="flex justify-between items-center mb-1">
            <span className="text-sm">
              {t("detail.confidence")}{" "}
              <span className="text-xs text-muted-foreground font-normal">(Δmax)</span>
            </span>
            <span className="font-mono font-medium">
              {result.max_error.toFixed(2)}
            </span>
          </div>
          <p className="text-xs text-muted-foreground mb-2">{t("detail.confidenceHint")}</p>
          <Progress
            value={Math.min(errorPercent, 100)}
            className={cn("h-2 border border-button-outline bg-transparent", agreementClasses.progress)}
            aria-label={t("detail.maxErrorShare")}
          />
          <div className="flex justify-between items-center mt-4 text-sm text-muted-foreground">
            <span>{t("detail.experts")}</span>
            <span className="font-mono">{result.num_experts}</span>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle as="h2" className="text-lg">{t("detail.visualization")}</CardTitle>
        </CardHeader>
        <CardContent>
          <Tabs value={chart} onValueChange={setChart} className="space-y-4">
            <TabsList variant="segmented" className="w-full max-sm:h-auto max-sm:flex-wrap">
              <TabsTrigger value="landscape" className="flex-1 max-[24rem]:px-1.5">
                {t("detail.vizTab.landscape")}
              </TabsTrigger>
              <TabsTrigger value="triangle" className="flex-1 max-[24rem]:px-1.5">
                {t("detail.vizTab.triangle")}
              </TabsTrigger>
              <TabsTrigger value="centroid" className="flex-1 max-[24rem]:px-1.5">
                {t("detail.vizTab.centroid")}
              </TabsTrigger>
            </TabsList>

            <TabsContent value="landscape">
              <OpinionLandscape result={result} project={project} opinions={opinions} />
            </TabsContent>

            <TabsContent value="triangle">
              <TriangleVisualization
                result={result}
                project={project}
                showIndividual={showIndividual}
                opinions={opinions}
              />
              <div className="mt-4">
                <div className="flex items-center gap-2">
                  <Checkbox
                    id={showIndividualId}
                    checked={showIndividual}
                    onCheckedChange={(checked) => setShowIndividual(!!checked)}
                  />
                  <Label htmlFor={showIndividualId} className="text-xs cursor-pointer">
                    {t("detail.showIndividual")}
                  </Label>
                </div>
              </div>
            </TabsContent>

            <TabsContent value="centroid">
              <CentroidBarChart
                opinions={opinions}
                result={result}
                scaleMin={project.scale_min}
                scaleMax={project.scale_max}
                scaleUnit={project.scale_unit}
              />
            </TabsContent>
          </Tabs>
          {measuresCoincide && (
            <p className="mt-3 text-xs text-muted-foreground text-center">{t("detail.measuresCoincide")}</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
};
