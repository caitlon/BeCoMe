import { readFileSync, readdirSync, existsSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const src = path.resolve(__dirname, '../../src');

function resolveImport(from: string, target: string): string | null {
  const base = target.startsWith('@/') ? path.join(src, target.slice(2)) : path.resolve(path.dirname(from), target);
  const candidates = [base, `${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')];
  return candidates.find((file) => /\.tsx?$/.test(file) && existsSync(file)) ?? null;
}

/** A file without its comments, which quote code. */
function codeOf(file: string): string {
  return readFileSync(file, 'utf-8').replace(/(^|[\s{])\/\*[\s\S]*?\*\//g, '$1').replace(/^\s*\/\/.*$/gm, '');
}

/** The files a module brings with it: what it imports, and so on, without what it imports lazily. */
function broughtBy(file: string, found = new Set<string>()): Set<string> {
  if (found.has(file)) return found;
  found.add(file);
  const imports = codeOf(file).matchAll(/^(?:(?:import|export)(?! type)|\})[^'"\n]*['"]((?:@\/|\.)[^'"]+)['"]/gm);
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
    for (const [, namespace] of codeOf(file).matchAll(/useTranslation\(['"](\w+)['"]\)/g)) read.add(namespace);
    if (path.dirname(file) === path.join(src, 'i18n/english')) brought.add(path.basename(file, '.ts'));
  }
  // On every page, and with the assistant's own chunks.
  read.delete('common');
  read.delete('assistant');
  return { read: [...read].sort(), brought: [...brought].sort() };
}

describe('the English texts of the pages', () => {
  const pages = readdirSync(path.join(src, 'pages'));

  it.each(pages)('%s brings the texts it reads and no others', (page) => {
    const { read, brought } = namespaces(broughtBy(path.join(src, 'pages', page)));

    expect(brought).toEqual(read);
  });

  it('are not needed by what is around the pages', () => {
    const { read, brought } = namespaces(broughtBy(path.join(src, 'main.tsx')));

    expect(read).toEqual([]);
    expect(brought).toEqual([]);
  });

  it('are read only in the way that this test can follow', () => {
    // `common` is everywhere, and "assistant:" also starts the names of what the assistant stores.
    const names = readdirSync(path.join(src, 'i18n/english')).map((file) => path.basename(file, '.ts'));
    const keyWithNamespace = new RegExp(`['"\`](?:${names.join('|')}):|\\bt\\w*\\(\\s*\`\\$\\{[^}]+\\}:`);
    const files = readdirSync(src, { recursive: true, encoding: 'utf-8' }).filter((file) => /\.tsx?$/.test(file));
    const other = files.filter((file) => {
      const code = codeOf(path.join(src, file)).replace(/useTranslation\((?:['"]\w+['"])?\)/g, '');
      // Another call of the hook, a `Trans` without the `t` of a hook, another function that takes a
      // namespace, or the option for it.
      const byName = /\buseTranslation\s*(?:<[^>]*>\s*)?\(|<Trans\b(?![^>]*\bt=\{)|\b(?:getFixedT|withTranslation)\(|\bns\s*[:=,}]/;
      return byName.test(code) || keyWithNamespace.test(code);
    });

    // The first names the namespaces for i18next, the second is read by the prerender, which has them all.
    expect(other.sort()).toEqual(['i18n/index.ts', 'seo/publicRoutes.ts']);
    const inBrowser = ['main.tsx', ...pages.map((page) => `pages/${page}`)].flatMap((file) => [
      ...broughtBy(path.join(src, file)),
    ]);
    expect(inBrowser).not.toContain(path.join(src, 'seo/publicRoutes.ts'));
  });

  it('looks at real files', () => {
    expect(namespaces(broughtBy(path.join(src, 'pages/Profile.tsx'))).read).toEqual(['auth', 'profile']);
  });
});
