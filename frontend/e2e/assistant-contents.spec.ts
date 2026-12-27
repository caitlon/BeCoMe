import { test } from '@playwright/test';
import { expectContentsToLead, SIZES } from './contents';

// Only a build with the flag has the assistant, and with it its section of the docs.
test.skip(
  process.env.VITE_ASSISTANT_ENABLED !== 'true',
  'The assistant is built only with VITE_ASSISTANT_ENABLED=true'
);

for (const size of SIZES) {
  test(`/docs contents take the focus to #assistant at ${size.width}px`, async ({ page }, testInfo) => {
    await expectContentsToLead(page, testInfo, size, { path: '/docs', section: 'assistant', heading: 'Assistant' });
  });
}
