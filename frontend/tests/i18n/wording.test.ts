import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const locales = path.resolve(__dirname, '../../src/i18n/locales');

/** Every string of a locale file with its dotted key. */
function strings(value: unknown, key = ''): [string, string][] {
  if (typeof value === 'string') return [[key, value]];
  return Object.entries(value as Record<string, unknown>).flatMap(([name, child]) =>
    strings(child, key ? `${key}.${name}` : name),
  );
}

// The person who leads a project is the "organizer" / "organizátor"; only the code calls them
// admin. A land owner is a person of the flood case, and the privacy page's "správce" is the data
// controller. A Czech text does not spell out both genders. No value of an estimate is called
// pessimistic or optimistic.
const rules: Record<string, { allowed: RegExp; banned: (file: string) => RegExp[] }> = {
  en: {
    allowed: /land owners?/gi,
    banned: () => [/\badmin/i, /\bown(?:s|ed|ers?|ership)\b/i, /\byou (?:still )?own\b/i, /pess?imis|optimis/i],
  },
  cs: {
    // `\b` knows ASCII letters only, so the Czech patterns look around with `\p{L}`.
    allowed: /vlastní(?:ky|ků|ci) půdy/gi,
    banned: (file) => [
      /(?<!\p{L})admin/iu,
      /vlastní[kc]/i,
      /vlastnictví/i,
      /(?<!\p{L})vlastn(?:it|íte)(?!\p{L})/iu,
      file === 'privacy.json' ? /správ[ck]\p{L}* projekt/iu : /správ[ck]/i,
      /\p{L}\/-?a(?!\p{L})/u,
      /\p{L}\(-?a\)/u,
      /pess?imis|optimis/i,
    ],
  },
};

const files = Object.keys(rules).flatMap((language) =>
  readdirSync(path.join(locales, language)).map((file) => [language, file]),
);

function isBanned(language: string, file: string, text: string): boolean {
  const { allowed, banned } = rules[language];
  return banned(file).some((pattern) => pattern.test(text.replace(allowed, '')));
}

describe('the words the texts keep away from', () => {
  it.each(files)('%s/%s uses none of the old ones', (language, file) => {
    const texts = strings(JSON.parse(readFileSync(path.join(locales, language, file), 'utf-8')));
    const found = texts
      .filter(([, text]) => isBanned(language, file, text))
      .map(([key, text]) => `${language}/${file} ${key}: ${text}`);

    expect(found).toEqual([]);
  });

  it.each([
    ['en', 'projects.json', ['The project admin', 'Your owned projects', 'Projects you own', 'Transfer ownership', 'Optimistic estimate']],
    [
      'cs',
      'projects.json',
      [
        'Vlastníci projektu', 'Chcete vlastnit projekt', 'Správkyně', 'Přidal/a se', 'Pozval(a)', 'Admin projektu',
        'Vlastnictví projektu', 'Vlastníte projekt', 'Byl/-a jste', 'Pozván(-a)', 'Pesimistický odhad',
      ],
    ],
    ['cs', 'privacy.json', ['Správce projektu']],
  ])('refuses the old words in %s/%s', (language, file, texts) => {
    expect(texts.filter((text) => !isBanned(language, file, text))).toEqual([]);
  });

  it.each([
    ['en', 'caseStudies.json', ['Land owners', 'Create your own project']],
    ['cs', 'caseStudies.json', ['Vlastníky půdy', 'Vlastníků půdy', 'Vlastníci půdy', 'Vlastní projekt', 'Spravovat projekt']],
    ['cs', 'privacy.json', ['Správcem zde popsaných údajů']],
  ])('lets the words of others through in %s/%s', (language, file, texts) => {
    expect(texts.filter((text) => isBanned(language, file, text))).toEqual([]);
  });
});
