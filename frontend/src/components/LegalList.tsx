interface LegalListProps {
  /** The raw value of a `returnObjects` lookup. */
  readonly items: unknown;
}

/**
 * The bullet list of a legal page. A missed lookup returns the key, a string, and mapping
 * that would throw: a legal page that loses one list is far better than a page nobody can read.
 */
export function LegalList({ items }: LegalListProps) {
  const texts = Array.isArray(items)
    ? items.filter((item): item is string => typeof item === "string")
    : [];

  return (
    <ul className="mt-4 space-y-2 list-disc pl-5">
      {texts.map((item) => (
        <li key={item} className="text-muted-foreground leading-relaxed">
          {item}
        </li>
      ))}
    </ul>
  );
}
