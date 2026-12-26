import "@/i18n/english/onboarding";
import { useState, useCallback, useEffect, useMemo, useRef } from "react";
import { useNavigate } from "react-router";
import { useTranslation } from "react-i18next";
import { AnimatePresence } from "@/components/Motion";
import { m as motion } from "framer-motion";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { PageShell } from "@/components/layout/PageShell";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { useAssistantGuide } from "@/components/assistant";
import {
  StepWelcome,
  StepCreateProject,
  StepInviteExperts,
  StepEnterOpinion,
  StepViewResults,
  StepComplete,
} from "@/components/onboarding";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { getStepIndicatorClass, slideVariants } from "@/pages/onboarding-utils";

const stepsBeforeAssistant = [
  { id: "welcome", component: StepWelcome },
  { id: "create-project", component: StepCreateProject },
  { id: "invite-experts", component: StepInviteExperts },
  { id: "enter-opinion", component: StepEnterOpinion },
  { id: "view-results", component: StepViewResults },
];
const completeStep = { id: "complete", component: StepComplete };

// The arrows work from a control inside the step too, which leaves the page with it.
function keepFocusOnPage() {
  const main = document.getElementById("main-content");
  if (main?.contains(document.activeElement)) main.focus();
}

// A menu and a dialog keep the arrows for themselves.
const OWN_ARROWS = '[role="menu"], [role="dialog"], [role="alertdialog"]';

/** Whether an arrow is meant for something else than the steps: the browser, an open layer or the phone menu. */
function isArrowTaken({ altKey, ctrlKey, metaKey, shiftKey, target }: KeyboardEvent) {
  return (
    altKey || ctrlKey || metaKey || shiftKey ||
    document.getElementById("mobile-menu") !== null ||
    (target instanceof Element && target.closest(OWN_ARROWS) !== null)
  );
}

// AnimatePresence mounts a new step once the one before has gone. Only what the step was given as it
// mounted runs, so a later render of the same step neither scrolls nor speaks.
function StepArrival({ onArrive }: { readonly onArrive: ((block: Element) => void) | undefined }) {
  const marker = useRef<HTMLSpanElement>(null);
  const [arrive] = useState(() => onArrive);
  useEffect(() => {
    const block = marker.current?.parentElement;
    if (block) arrive?.(block);
  }, [arrive]);
  return <span ref={marker} hidden />;
}

const Onboarding = () => {
  const { t, i18n } = useTranslation("onboarding");
  const { t: tCommon } = useTranslation();
  const navigate = useNavigate();
  useDocumentTitle(tCommon("pageTitle.onboarding"));

  // The assistant step waits for the guide module, so a build without the flag, a failed load and a
  // render error in the step all leave the six steps below.
  const loadedGuide = useAssistantGuide();
  const [guideFailed, setGuideFailed] = useState(false);
  const guide = guideFailed ? null : loadedGuide;
  const dropGuide = useCallback(() => setGuideFailed(true), []);
  const steps = useMemo(
    () => [
      ...stepsBeforeAssistant,
      ...(guide ? [{ id: "assistant", component: guide.AssistantTourStep }] : []),
      completeStep,
    ],
    [guide],
  );

  // The position is kept as a step id, not an index, because the list can grow after the first paint
  // (the module resolves) or shrink (the step throws): an index would slide onto a neighbouring step.
  // A dropped step is only ever the one on screen, so the fallback is the last step, "complete".
  const [currentId, setCurrentId] = useState(steps[0].id);
  const [direction, setDirection] = useState(0);

  const currentIndex = steps.findIndex((step) => step.id === currentId);
  const currentStep = currentIndex === -1 ? steps.length - 1 : currentIndex;
  const totalSteps = steps.length;
  const isFirstStep = currentStep === 0;
  const isLastStep = currentStep === totalSteps - 1;
  const progressText = t("progress", { current: currentStep + 1, total: totalSteps });

  const [announcement, setAnnouncement] = useState("");
  // In another language, or among another number of steps, the sentence no longer holds.
  const wording = `${i18n.language} ${totalSteps}`;
  const [spokenWording, setSpokenWording] = useState(wording);
  if (spokenWording !== wording) {
    setSpokenWording(wording);
    setAnnouncement("");
  }
  // The page keeps its scroll from the step before, and the new step is read out by its own heading.
  const showNewStep = (block: Element) => {
    globalThis.scrollTo(0, 0);
    const title = block.querySelector("h2, h1:not(.sr-only)")?.textContent;
    if (title) setAnnouncement(`${progressText}: ${title}`);
  };

  const goToNext = useCallback(() => {
    /* v8 ignore next */
    if (currentStep < totalSteps - 1) {
      setDirection(1);
      setCurrentId(steps[currentStep + 1].id);
    }
  }, [currentStep, totalSteps, steps]);

  const goToPrevious = useCallback(() => {
    if (currentStep > 0) {
      setDirection(-1);
      setCurrentId(steps[currentStep - 1].id);
    }
  }, [currentStep, steps]);

  const navigateToProjects = useCallback(() => {
    navigate("/projects");
  }, [navigate]);

  // Keyboard navigation (skip when focus is in input/textarea/select)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // A menu or a dialog that has used the key marks it so.
      if (e.defaultPrevented) return;
      const target = e.target as HTMLElement | null;
      const isField =
        target?.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName ?? "");
      // Nothing is typed into a sample field, so Escape has nothing to undo there.
      const isSample = target instanceof HTMLInputElement && target.readOnly;
      if (isField && !(isSample && e.key === "Escape")) return;
      if (e.key !== "Escape" && isArrowTaken(e)) return;

      if (e.key === "ArrowRight" && !isLastStep) {
        e.preventDefault();
        keepFocusOnPage();
        goToNext();
      } else if (e.key === "ArrowLeft" && !isFirstStep) {
        e.preventDefault();
        keepFocusOnPage();
        goToPrevious();
      } else if (e.key === "Escape") {
        e.preventDefault();
        navigateToProjects();
      }
    };

    globalThis.addEventListener("keydown", handleKeyDown);
    return () => globalThis.removeEventListener("keydown", handleKeyDown);
  }, [goToNext, goToPrevious, navigateToProjects, isFirstStep, isLastStep]);

  const CurrentStepComponent = steps[currentStep].component;
  const currentStepContent = <CurrentStepComponent />;

  return (
    <PageShell
      variant="content"
      mainClassName="flex-1 pt-32 pb-24 overflow-hidden low:pt-0 low:pb-14"
      beforeMain={
        /* Progress Header */
        <section
          aria-label={t("progressRegion")}
          data-tour-bar
          className="fixed top-16 left-0 right-0 z-40 bg-background/95 backdrop-blur-sm border-b low:static low:mt-16"
        >
          <div className="container mx-auto px-6 py-3">
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm text-muted-foreground">
                {progressText}
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={navigateToProjects}
                className="text-muted-foreground hover:text-foreground"
              >
                <X className="icon-sm mr-1" />
                {t("buttons.skip")}
              </Button>
            </div>
            <Progress
              value={((currentStep + 1) / totalSteps) * 100}
              className="h-1"
              aria-label={progressText}
            />
          </div>
        </section>
      }
      afterMain={
        /* Navigation Footer */
        <nav
          aria-label={tCommon("a11y.stepNavigation")}
          className="fixed bottom-0 left-0 right-0 bg-background/95 backdrop-blur-sm border-t"
        >
          <div className="container mx-auto px-6 py-4 low:py-2">
            <div className="flex items-center justify-between">
              <Button
                variant="outline"
                onClick={goToPrevious}
                // Not disabled: that would drop the focus of the press that leads to the first step.
                aria-disabled={isFirstStep || undefined}
                className="gap-2 low:h-9 aria-disabled:pointer-events-none aria-disabled:opacity-50"
              >
                <ChevronLeft className="icon-sm" />
                {t("buttons.previous")}
              </Button>

              {/* Step indicators */}
              <div className="hidden sm:flex items-center gap-1">
                {steps.map((step, index) => (
                  <button
                    key={step.id}
                    type="button"
                    onClick={() => {
                      setDirection(index > currentStep ? 1 : -1);
                      setCurrentId(step.id);
                    }}
                    className="p-2 rounded-full"
                    aria-label={t("buttons.goToStep", { step: index + 1 })}
                    aria-current={index === currentStep ? "step" : undefined}
                  >
                    <span className={`block h-2 rounded-full transition-all ${getStepIndicatorClass(index, currentStep)}`} />
                  </button>
                ))}
              </div>

              {isLastStep ? (
                <Button onClick={navigateToProjects} className="gap-2 low:h-9">
                  {t("buttons.finish")}
                  <ChevronRight className="icon-sm" />
                </Button>
              ) : (
                <Button onClick={goToNext} className="gap-2 low:h-9">
                  {isFirstStep ? t("buttons.getStarted") : t("buttons.next")}
                  <ChevronRight className="icon-sm" />
                </Button>
              )}
            </div>
          </div>
        </nav>
      }
    >
        <div className="container mx-auto px-6 h-full">
          {/* Stays through every step: a region that comes with its text is not read out. */}
          <output aria-live="polite" aria-atomic="true" className="sr-only">
            {announcement}
          </output>
          <AnimatePresence mode="wait" custom={direction}>
            <motion.div
              key={steps[currentStep].id}
              custom={direction}
              variants={slideVariants}
              initial="enter"
              animate="center"
              exit="exit"
              transition={{
                x: { type: "spring", stiffness: 300, damping: 30 },
                opacity: { duration: 0.2 },
              }}
              className="h-full"
            >
              {/* The first and the last step have a heading of the first level of their own. */}
              {!isFirstStep && !isLastStep && <h1 className="sr-only">{t("title")}</h1>}
              {steps[currentStep].id === "assistant" ? (
                <ErrorBoundary fallback={null} onError={dropGuide}>
                  {currentStepContent}
                </ErrorBoundary>
              ) : (
                currentStepContent
              )}
              {/* The direction is 0 until a person moves: the first load neither scrolls nor speaks. */}
              <StepArrival onArrive={direction === 0 ? undefined : showNewStep} />
            </motion.div>
          </AnimatePresence>
        </div>
    </PageShell>
  );
};

export default Onboarding;
