import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, expect } from 'vitest';

const SRC = path.resolve(import.meta.dirname, '../../src');

const files = readdirSync(SRC, { recursive: true, encoding: 'utf8' }).filter((file) => file.endsWith('.tsx'));

/** The tags of one file that draw a Lucide icon: imported by name, or passed in as data. */
function iconTags(source: string): string[] {
  const imported = [...source.matchAll(/import\s*\{([^}]*)\}\s*from ['"]lucide-react['"]/g)]
    .flatMap(([, names]) => names.split(','))
    .map((name) => name.trim())
    .filter((name) => name && !name.startsWith('type ') && name !== 'LucideIcon')
    .map((name) => name.replace(/^.* as /, ''));
  const names = [...imported, 'Icon', 'IconComponent', String.raw`\w+\.icon`].join('|');
  return source.match(new RegExp(`<(?:${names})\\b[^<]*?/>`, 'g')) ?? [];
}

const icons = files.flatMap((file) =>
  iconTags(readFileSync(path.join(SRC, file), 'utf8')).map((tag) => ({ file, tag })),
);

describe('icon scale', () => {
  it('finds the icons of the app', () => {
    expect(icons.length).toBeGreaterThan(80);
  });

  it('gives every icon one step of the scale and no size of its own', () => {
    const offScale = icons.filter(
      ({ tag }) => !/\bicon-(sm|md|lg)\b/.test(tag) || /(?<![\w-])(h|w|size)-[\d[]/.test(tag),
    );

    expect(offScale).toEqual([]);
  });
});
