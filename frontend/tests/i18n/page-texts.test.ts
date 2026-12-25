import { readFileSync, readdirSync, existsSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const src = path.resolve(__dirname, '../../src');

function resolveImport(from: string, target: string): string | null {
  const base = target.startsWith('@/') ? path.join(src, target.slice(2)) : path.resolve(path.dirname(from), target);
  const candidates = [base, `${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')];
  return candidates.find((file) => /\.tsx?$/.test(file) && existsSync(file)) ?? null;
}

/** The files a module brings with it: what it imports, and so on, without what it imports lazily. */
function broughtBy(file: string, found = new Set<string>()): Set<string> {
  if (found.has(file)) return found;
  found.add(file);
  const imports = readFileSync(file, 'utf-8').matchAll(/^(?:import|export|\})[^'"\n]*['"]((?:@\/|\.)[^'"]+)['"]/gm);
  for (const [, target] of imports) {
    const next = resolveImport(file, target);
    if (next) broughtBy(next, found);
  }
  return found;
}

/** The namespaces a set of files reads its texts from, and those whose English texts it brings. */
function namespaces(files: Set<string>) {
  const read = new Set<string>();
  const brought = new Set<string>();
  for (const file of files) {
    for (const [, namespace] of readFileSync(file, 'utf-8').matchAll(/useTranslation\(['"](\w+)['"]\)/g)) read.add(namespace);
    if (path.dirname(file) === path.join(src, 'i18n/english')) brought.add(path.basename(file, '.ts'));
  }
  // On every page, and with the assistant's own chunks.
  read.delete('common');
  read.delete('assistant');
  return { read: [...read].sort(), brought: [...brought].sort() };
}

// The dialogs of these pages import from the barrel of the forms, which holds the bot check of the
// sign-in forms too. No dialog shows it.
const READ_BUT_NOT_SHOWN: Record<string, string> = { 'Projects.tsx': 'auth', 'ProjectDetail.tsx': 'auth' };

describe('the English texts of the pages', () => {
  const pages = readdirSync(path.join(src, 'pages'));

  it.each(pages)('%s brings the texts it reads and no others', (page) => {
    const { read, brought } = namespaces(broughtBy(path.join(src, 'pages', page)));

    expect(brought).toEqual(read.filter((namespace) => namespace !== READ_BUT_NOT_SHOWN[page]));
  });

  it('are not needed by what is around the pages', () => {
    const { read, brought } = namespaces(broughtBy(path.join(src, 'main.tsx')));

    expect(read).toEqual([]);
    expect(brought).toEqual([]);
  });

  it('looks at real files', () => {
    expect(namespaces(broughtBy(path.join(src, 'pages/Profile.tsx'))).read).toEqual(['auth', 'profile']);
  });
});
