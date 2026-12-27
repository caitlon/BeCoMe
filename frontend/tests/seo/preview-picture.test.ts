import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import en from '@/i18n/locales/en/common.json';

const indexHtml = readFileSync(path.resolve(import.meta.dirname, '../../index.html'), 'utf8');

// The build writes the text of the page's language over this one, but the shell behind a login and the
// dev server show index.html as it is.
describe('the text of the preview picture', () => {
  it('stands in index.html as the English texts have it', () => {
    const [, text] = /<meta property="og:image:alt" content="([^"]*)"/.exec(indexHtml) ?? [];

    expect(text).toBe(en.a11y.previewPicture);
  });
});
