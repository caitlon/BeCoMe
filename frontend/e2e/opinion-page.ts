import type { Page, Request } from '@playwright/test';

const USER = { id: 'u1', email: 'ada@example.com', first_name: 'Ada', last_name: 'Lovelace', photo_url: null };

export const OPINION = {
  id: 'o1',
  user_id: USER.id,
  user_email: USER.email,
  user_first_name: USER.first_name,
  user_last_name: USER.last_name,
  position: 'Director',
  lower_bound: 200,
  peak: 300,
  upper_bound: 400,
  centroid: 300,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

interface Options {
  readonly scale?: readonly [number, number];
  readonly unit?: string;
  /** The expert has an opinion already, `OPINION`. */
  readonly saved?: boolean;
  /** Answers a save; without it every save succeeds. */
  readonly refusal?: () => { status: number; code?: string } | null;
  readonly onSave?: (request: Request) => void;
}

/**
 * Opens a project of a signed-in expert. Nothing needs the API: routes answer every request.
 */
export async function openProject(page: Page, { scale = [100, 1000], unit = 'm', saved = false, refusal, onSave }: Options = {}) {
  const project = {
    id: 'p1',
    name: 'Flood protection',
    description: null,
    scale_min: scale[0],
    scale_max: scale[1],
    scale_unit: unit,
    admin_id: 'u2',
    created_at: '2026-01-01T00:00:00Z',
    member_count: 2,
    is_example: false,
    role: 'expert',
  };
  let opinions: unknown[] = saved ? [OPINION] : [];
  // The last route registered is asked first.
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 404, json: { detail: 'Not found' } }));
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: USER }));
  await page.route('**/api/v1/projects/p1', (route) => route.fulfill({ json: project }));
  await page.route('**/api/v1/projects/p1/result', (route) => route.fulfill({ json: null }));
  await page.route('**/api/v1/projects/p1/members', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/projects/p1/opinions', (route) => {
    const request = route.request();
    if (request.method() === 'DELETE') {
      opinions = [];
      return route.fulfill({ status: 204 });
    }
    if (request.method() !== 'POST') return route.fulfill({ json: opinions });
    onSave?.(request);
    const refused = refusal?.();
    if (refused) {
      return route.fulfill({ status: refused.status, json: { detail: 'Refused', code: refused.code } });
    }
    opinions = [OPINION];
    return route.fulfill({ status: 201, json: OPINION });
  });
  await page.goto('/projects/p1');
}

export const position = (page: Page) => page.getByRole('textbox', { name: 'Position' });
export const estimate = (page: Page, name: 'Lowest' | 'Best guess' | 'Highest') =>
  page.getByRole('textbox', { name: new RegExp(name) });
export const save = (page: Page) => page.getByRole('button', { name: 'Save Opinion' });
