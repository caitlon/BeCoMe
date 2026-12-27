interface ScaleUnitProps {
  readonly unit: string;
  readonly className?: string;
}

/**
 * The unit of a case study. The units are written in English on every page, and a screen reader
 * needs to know it. A sign such as % is no English word: it is read in the language of the page.
 */
export function ScaleUnit({ unit, className }: ScaleUnitProps) {
  return (
    <span lang={/[a-z]/i.test(unit) ? "en" : undefined} className={className}>
      {unit}
    </span>
  );
}
