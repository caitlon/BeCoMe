import { type Page, type Route } from '@playwright/test';
import { mockApp, USER } from './assistant-app';

const AT = '2026-01-01T00:00:00Z';
const VALUE = { lower: 40, peak: 45, upper: 50, centroid: 45 };

export const member = (id: string, first: string, last: string, role: string) => ({
  user_id: id, email: `${first.toLowerCase()}@example.org`, first_name: first, last_name: last, photo_url: null, role, joined_at: AT,
});

export const opinion = (id: string, from: ReturnType<typeof member>) => ({
  id, user_id: from.user_id, user_email: from.email, user_first_name: from.first_name, user_last_name: from.last_name,
  position: 'Analyst', lower_bound: 40, peak: 45, upper_bound: 50, centroid: 45, created_at: AT, updated_at: AT,
});

/** An invitation to the project that nobody has answered, as its admin sees it. */
export const SENT_INVITATION = {
  id: 'i1', invitee_email: 'lucie@example.org', invitee_first_name: 'Lucie', invitee_last_name: 'Vesela', invited_at: AT,
};

/** Signs the app in and answers for one project, `/projects/p1`, with one opinion and its result. */
export async function mockProject(
  page: Page,
  changes: Record<string, unknown> = {},
  onStream: (route: Route) => unknown = (route) => route.abort(),
) {
  const project = {
    id: 'p1', cursor: 'p1', name: 'Budget', description: null, scale_min: 0, scale_max: 100, scale_unit: '%', admin_id: USER.id,
    created_at: AT, member_count: 1, is_example: false, role: 'admin', ...changes,
  };
  const answers = {
    invitations: [],
    'projects?*': [project],
    'projects/p1': project,
    'projects/p1/members': [
      {
        user_id: USER.id, email: USER.email, first_name: USER.first_name, last_name: USER.last_name, photo_url: null,
        role: 'admin', joined_at: AT,
      },
    ],
    'projects/p1/invitations': [],
    'projects/p1/opinions': [
      {
        id: 'o1', user_id: USER.id, user_email: USER.email, user_first_name: USER.first_name, user_last_name: USER.last_name,
        position: 'Analyst', lower_bound: 40, peak: 45, upper_bound: 50, centroid: 45, created_at: AT, updated_at: AT,
      },
    ],
    'projects/p1/result': {
      best_compromise: VALUE, arithmetic_mean: VALUE, median: VALUE, max_error: 0, num_experts: 1, agreement_level: 'high',
      likert_value: null, likert_decision: null, likert_recommendation: null, calculated_at: AT,
    },
  };
  await mockApp(page, onStream);
  for (const [part, json] of Object.entries(answers)) {
    await page.route(`**/api/v1/${part}`, (route) => route.fulfill({ json }));
  }
}
