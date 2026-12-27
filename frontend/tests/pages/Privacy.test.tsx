import { describe, it, expect, vi } from 'vitest';
import { screen } from '@testing-library/react';
import { render, framerMotionMock, unauthenticatedAuthMock } from '@tests/utils';
import Privacy from '@/pages/Privacy';
import enPrivacy from '@/i18n/locales/en/privacy.json';
import csPrivacy from '@/i18n/locales/cs/privacy.json';
import enAssistant from '@/i18n/locales/en/assistant.json';
import csAssistant from '@/i18n/locales/cs/assistant.json';

vi.mock('@/contexts/AuthContext', () => unauthenticatedAuthMock);
vi.mock('framer-motion', () => framerMotionMock);

/**
 * This page is a legal notice, so its only value is that every sentence matches the code.
 * The assertions below therefore pin the numbers and the claims rather than the layout:
 * a review on 2026-09-08 found seven statements that no longer matched the backend, and
 * the suite was green throughout because nothing tested the substance.
 *
 * When one of these fails, check the code before changing the number. The sources are
 * api/auth/cookies.py, api/config.py, api/routes/users.py and api/schemas/auth.py.
 */
describe('Privacy', () => {
  it('renders the page heading and every section', () => {
    render(<Privacy />);

    expect(screen.getByRole('heading', { name: 'Privacy', level: 1 })).toBeInTheDocument();
    for (const heading of [
      'Who is responsible',
      'What is stored',
      'Cookies',
      'Who else handles it',
      'How long',
      'The assistant',
      'On what basis',
      'Your rights, and how to use them',
      'If something is wrong',
    ]) {
      expect(screen.getByRole('heading', { name: heading })).toBeInTheDocument();
    }
  });

  /**
   * The six stored-data bullets had no assertion until a mutation run on 2026-09-08 replaced
   * `collected.items` with a string and every test still passed. The guard in the component
   * keeps the page alive in that case, which is right, and makes the loss silent, which is why
   * this test exists.
   */
  it('lists what the account stores', () => {
    render(<Privacy />);

    expect(screen.getByText(/Your email address, which identifies the account/)).toBeInTheDocument();
    expect(screen.getByText(/stored only as a hash/)).toBeInTheDocument();
    expect(screen.getByText(/expert opinions you enter in them/)).toBeInTheDocument();
  });

  it.each([
    ['the address', /The organizer of a project you join sees it, and so do the people you invite/],
    ['the name', /to the organizer of a project you are invited to\. Before they join, the people you invite see only your first name/],
    ['the photo', /Anybody who has its link can open it/],
    ['the opinions', /Every member of a project sees the opinions you enter in it/],
    ['the notice of a repeated registration', /delivers .* and the notice of a repeated registration/],
    ['the record of a conversation', /Apart from the 14-day record described above/],
    ['an answer from before an objection', /can still stand in the conversation of another member/],
    ['the export', /Download your data as a single file: your profile, the projects you organize/],
  ])('says who sees or keeps %s', (_what, text) => {
    render(<Privacy />);

    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it('names the controller and offers a mailto link', () => {
    render(<Privacy />);

    expect(screen.getByRole('link', { name: 'caiton@pm.me' })).toHaveAttribute(
      'href',
      'mailto:caiton@pm.me'
    );
  });

  it('states the cookies by name, with the lifetimes the API and the app set', () => {
    render(<Privacy />);

    expect(screen.getByText(/__Host-access_token .* It lasts 15 minutes\./)).toBeInTheDocument();
    expect(screen.getByText(/__Secure-refresh_token .* It lasts 7 days/)).toBeInTheDocument();
    expect(screen.getByText(/__Host-csrf_token protects forms/)).toBeInTheDocument();
    // src/i18n/index.ts sets no Max-Age.
    expect(screen.getByText(/become_language holds that language.* It lasts until the browser session ends/)).toBeInTheDocument();
  });

  it('gives the one-time link lifetimes the config sets', () => {
    render(<Privacy />);

    expect(screen.getByText(/password-reset link is valid for 60 minutes/)).toBeInTheDocument();
    expect(screen.getByText(/verification link is valid for 24 hours/)).toBeInTheDocument();
  });

  /** Seven days is the idle limit. A session in continuous use has no fixed maximum. */
  it('describes the session limit as idle rather than absolute', () => {
    render(<Privacy />);

    expect(screen.getByText(/no fixed maximum for a session in continuous use/)).toBeInTheDocument();
  });

  it('cites the lawful bases it relies on', () => {
    render(<Privacy />);

    expect(screen.getByText(/Article 6\(1\)\(b\) of the GDPR/)).toBeInTheDocument();
    expect(screen.getByText(/legitimate interest under Article 6\(1\)\(f\)/)).toBeInTheDocument();
  });

  it('discloses the security logs and the IP addresses in them', () => {
    render(<Privacy />);

    // the scope matters: it is every request, not only the auth events
    expect(screen.getByText(/Every request to the API is recorded/)).toBeInTheDocument();
    expect(screen.getByText(/the IP address it came from/)).toBeInTheDocument();
    expect(screen.getByText(/keyed hash rather than in the clear/)).toBeInTheDocument();
  });

  /** Resend keeps its account data in the US, so Chapter V applies and the notice has to say so. */
  it('names every processor and flags the transfer outside the EU', () => {
    render(<Privacy />);

    for (const name of ['Railway hosts', 'Cloudflare serves', 'Resend delivers', 'Sentry receives', 'Better Stack receives']) {
      expect(screen.getByText(new RegExp(name))).toBeInTheDocument();
    }
    expect(screen.getByText(/transfer outside the European Union under Chapter V/)).toBeInTheDocument();
  });

  it('does not claim an email change the app cannot perform', () => {
    render(<Privacy />);

    expect(screen.getByText(/email address cannot be changed in the app/)).toBeInTheDocument();
    expect(screen.queryByText(/Correct your name or email/)).not.toBeInTheDocument();
  });

  /** Deletion is refused until every project the user organizes has a disposition. */
  it('states the precondition on erasure', () => {
    render(<Privacy />);

    expect(screen.getByText(/Projects you organize have to be dealt with first/)).toBeInTheDocument();
    expect(screen.getByText(/A project you hand over stays/)).toBeInTheDocument();
  });

  it('links to the profile, where export and erasure live', () => {
    render(<Privacy />);

    expect(screen.getByRole('link', { name: 'Go to your profile' })).toHaveAttribute(
      'href',
      '/profile'
    );
  });

  it('points at the supervisory authority', () => {
    render(<Privacy />);

    expect(screen.getByText(/Úřad pro ochranu osobních údajů/)).toBeInTheDocument();
  });
});

/**
 * The rendering tests above resolve to English, so until this block existed the Czech notice
 * was unasserted: a review on 2026-09-08 inverted "the email cannot be changed" in `cs` and
 * all 23 tests stayed green. Czech is the version a reader at the Czech supervisory authority
 * would open, so the facts are pinned in both files directly rather than through the page.
 *
 * Three of the numbers are here for a different reason: they cannot be re-derived from this
 * repository at all, because they are settings held by the provider.
 *
 * "three days" is the Better Stack source retention, read from the provider on 2026-09-08.
 * Three separate reviewers guessed it came from `_LOG_FILE_BACKUP_COUNT = 3`, which is a
 * rotated-file count on a handler no deployment enables.
 *
 * "seven days" is Railway's own copy of the same records, which the backend also writes to
 * stdout. It follows the plan: docs.railway.com/observability/logs lists 7 days on Hobby, and on
 * 2026-11-02 `railway logs` returned records up to that age and none older. That page also says an
 * upgrade restores older logs, and Railway publishes no fixed deletion date, so the notice says
 * "available", not "discarded". An upgrade to Pro would make it 30.
 *
 * "30 days" is Sentry's, and it follows the billing plan rather than any setting we chose:
 * on the free Developer plan every kind of data this service sends — errors and performance
 * traces — is kept 30 days, while a Team plan would keep errors 90.
 * Confirmed against the subscription page and the published retention table on 2026-09-08.
 * So an upgrade silently makes this sentence wrong, which is exactly what a failing test is
 * for: it turns a change of plan into a change the notice has to acknowledge.
 *
 * A release set on either SDK also starts session records, which the notice would then have
 * to name.
 */
describe.each([
  ['en', enPrivacy, enAssistant, {
    accessToken: '15 minutes', refresh: '7 days', reset: '60 minutes',
    verify: '24 hours', logs: 'three days',
    railwayLogs: 'available for seven days', sentry: 'by Sentry for 30 days',
    noEmailChange: 'email address cannot be changed in the app',
    transfer: 'Chapter V',
    assistantModel: 'OVHcloud AI Endpoints', assistantTraces: 'LangSmith',
    assistantRetention: 'deleted after 14 days',
    projectTurns: 'While the panel is set to a project, nothing is recorded in LangSmith',
    historyCap: 'last 20 messages',
    langsmith: 'by LangSmith for 14 days',
  }],
  ['cs', csPrivacy, csAssistant, {
    accessToken: '15 minut', refresh: '7 dní', reset: '60 minut',
    verify: '24 hodin', logs: 'tři dny',
    railwayLogs: 'zpřístupňuje ji sedm dní', sentry: 'uchovává Sentry 30 dní',
    noEmailChange: 'E-mailovou adresu v aplikaci změnit nelze',
    transfer: 'kapitoly V',
    assistantModel: 'OVHcloud AI Endpoints', assistantTraces: 'LangSmith',
    assistantRetention: 'po 14 dnech se mažou',
    projectTurns: 'Když je panel nastaven na projekt, do LangSmith se nezaznamená nic',
    historyCap: '20 posledních zpráv',
    langsmith: 'uchovává LangSmith 14 dní',
  }],
] as const)('privacy notice facts, %s', (lang, bundle, assistantBundle, expected) => {
  const prose = JSON.stringify(bundle);

  it.each(Object.entries(expected))('states %s', (_name, phrase) => {
    expect(prose).toContain(phrase);
  });

  it('names all seven processors', () => {
    const processors = JSON.stringify(bundle.processors.items);
    for (const name of ['Railway', 'Cloudflare', 'Resend', 'Sentry', 'Better Stack', 'OVHcloud', 'LangChain']) {
      expect(processors).toContain(name);
    }
  });

  it('repeats the profile-switch label in the assistant section', () => {
    const label = assistantBundle.privacy.label;
    const quoted = lang === 'en' ? `“${label}”` : `„${label}“`;
    expect(JSON.stringify(bundle.assistant.items)).toContain(quoted);
  });

  it('names the four cookies', () => {
    for (const cookie of ['__Host-access_token', '__Secure-refresh_token', '__Host-csrf_token', 'become_language']) {
      expect(prose).toContain(cookie);
    }
  });

  it('cites both lawful bases', () => {
    expect(prose).toMatch(/6\(1\)\(b\)|6 odst. 1 písm. b\)/);
    expect(prose).toMatch(/6\(1\)\(f\)|6 odst. 1 písm. f\)/);
  });
});
