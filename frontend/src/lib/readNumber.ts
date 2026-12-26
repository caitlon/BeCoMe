import type { SupportedLanguage } from "@/i18n";

export type NumberFault = "empty" | "notANumber" | "maybeThousands";

export interface NumberReading {
  /** NaN with a fault. */
  readonly value: number;
  readonly fault?: NumberFault;
}

const SIGN = /^[-+\u2212]/;
/** Groups of three after a comma, as thousands are written in English. */
const COMMA_GROUPS = /^[1-9]\d{0,2}((?:,\d{3})+)(\.\d*)?$/;
const PLAIN = /^\d*(?:[.,]\d*)?$/;
const SPACED = /^\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d*)?$/;
/** Only as `String()` writes a small number, which is how a saved value comes into its field. */
const SMALL = /^\d(?:\.\d+)?e-\d+$/;
const SPACES = /[ \u00a0\u202f]/g;

const faulty = (fault: NumberFault): NumberReading => ({ value: Number.NaN, fault });

function isMaybeThousands(digits: string, language: SupportedLanguage): boolean {
  const match = COMMA_GROUPS.exec(digits);
  if (!match) return false;
  const [, groups, point] = match;
  // One group alone is how Czech writes three decimals.
  return language === "en" || groups.length > ",000".length || point !== undefined;
}

/**
 * The number that a person wrote. A decimal comma and a decimal point are both read, and spaces may
 * set off thousands. Commas that could stand for thousands as well are not guessed at: one before
 * three digits on an English page, and on any page more than one, or one with a point after it.
 */
export function readNumber(text: string, language: SupportedLanguage): NumberReading {
  const typed = text.trim();
  if (!typed) return faulty("empty");

  const digits = typed.replace(SIGN, "");
  if (isMaybeThousands(digits, language)) return faulty("maybeThousands");
  const isNumber = [PLAIN, SPACED, SMALL].some((form) => form.test(digits)) && /\d/.test(digits);
  if (!isNumber) return faulty("notANumber");

  const size = Number(digits.replace(SPACES, "").replace(",", "."));
  if (!Number.isFinite(size)) return faulty("notANumber");
  const isMinus = typed !== digits && !typed.startsWith("+");
  return { value: isMinus ? -size : size };
}
