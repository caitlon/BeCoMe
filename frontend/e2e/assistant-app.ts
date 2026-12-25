import { expect, type Page, type Route } from '@playwright/test';

// The signed-in app the assistant specs run against. Nothing needs the API: every request the
// app makes is answered by a route.

export const USER = {
  id: 'e2e-user',
  email: 'assistant-e2e@example.com',
  first_name: 'Ada',
  last_name: 'Tester',
  photo_url: null,
};

const CONFIG = {
  enabled: true,
  model: 'test-model',
  mode: 'workflow',
  collection: 'test',
  answer_provider: 'local',
  query_provider: 'local',
  embedding_provider: 'local',
};

export const QUESTION = 'What does the result mean?';
export const STREAM = '**/api/v1/assistant/chat/stream';

export function sse(events: ReadonlyArray<readonly [string, unknown]>): string {
  return events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('');
}

/** Signs the app in and answers the config, with everything else a 404 so nothing reaches a server. */
export async function mockApp(page: Page, onStream: (route: Route) => unknown) {
  await page.route('**/api/v1/**', (route) =>
    route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'not mocked' }) })
  );
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: USER }));
  await page.route('**/api/v1/assistant/config', (route) => route.fulfill({ json: CONFIG }));
  await page.route(STREAM, onStream);
}

export async function openPanel(page: Page, path = '/about') {
  await page.goto(path);
  await page.getByRole('button', { name: 'Assistant' }).first().click();
  await expect(page.getByRole('dialog', { name: 'Assistant' })).toBeVisible();
}
