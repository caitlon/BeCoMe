export function getStepIndicatorClass(index: number, currentStep: number): string {
  if (index === currentStep) return "solid-mark bg-primary w-6";
  if (index < currentStep) return "solid-mark bg-primary/70 w-2";
  return "outlined-mark bg-muted-foreground/70 w-2";
}

export const slideVariants = {
  enter: (direction: number) => ({
    x: direction > 0 ? 300 : -300,
    opacity: 0,
  }),
  center: {
    x: 0,
    opacity: 1,
  },
  exit: (direction: number) => ({
    x: direction < 0 ? 300 : -300,
    opacity: 0,
  }),
};
