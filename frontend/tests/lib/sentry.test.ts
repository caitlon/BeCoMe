import { afterEach, describe, it, expect, vi } from 'vitest';
import * as Sentry from '@sentry/react';
import type { Breadcrumb, ErrorEvent } from '@sentry/react';
import { reportingOptions, scrubBreadcrumb, scrubEvent, scrubUrl, startSentry } from '@/lib/sentry';

const RESET_TOKEN = 'live-single-use-reset-token';

describe('scrubUrl', () => {
  it('redacts a reset token on a relative URL and keeps it relative', () => {
    const result = scrubUrl(`/reset-password?token=${RESET_TOKEN}`);

    expect(result).toBe('/reset-password?token=%5Bredacted%5D');
    expect(result).not.toContain(RESET_TOKEN);
  });

  it('redacts a reset token on an absolute URL', () => {
    const result = scrubUrl(`https://app.example/reset-password?token=${RESET_TOKEN}&lang=cs`);

    expect(result).not.toContain(RESET_TOKEN);
    expect(result).toContain('lang=cs');
    expect(result.startsWith('https://app.example/reset-password')).toBe(true);
  });

  it('redacts oauth-style token parameters too', () => {
    const result = scrubUrl('/callback?access_token=a&refresh_token=b');

    expect(result).not.toContain('=a');
    expect(result).not.toContain('=b');
  });

  it('leaves a URL without sensitive parameters untouched', () => {
    const url = '/projects/42?tab=opinions';

    expect(scrubUrl(url)).toBe(url);
  });

  it('returns unparseable input unchanged rather than throwing', () => {
    // A malformed host makes the URL constructor throw; the scrubber must not be
    // the reason an event fails to send.
    const malformed = 'http://[/reset-password?token=abc';

    expect(scrubUrl(malformed)).toBe(malformed);
  });

  it('keeps a relative URL relative when nothing needs redacting', () => {
    expect(scrubUrl('://nonsense')).toBe('://nonsense');
  });
});

describe('scrubEvent', () => {
  it('redacts the token in the event request URL', () => {
    const event = {
      request: { url: `https://app.example/reset-password?token=${RESET_TOKEN}` },
    } as ErrorEvent;

    const result = scrubEvent(event);

    expect(result.request?.url).not.toContain(RESET_TOKEN);
  });

  it('passes through an event with no request URL', () => {
    const event = { message: 'boom' } as ErrorEvent;

    expect(scrubEvent(event)).toBe(event);
  });
});

describe('scrubBreadcrumb', () => {
  it('redacts navigation crumbs carrying the token', () => {
    const crumb = {
      category: 'navigation',
      data: { from: '/forgot-password', to: `/reset-password?token=${RESET_TOKEN}` },
    } as Breadcrumb;

    const result = scrubBreadcrumb(crumb);

    expect(result.data?.to).not.toContain(RESET_TOKEN);
    expect(result.data?.from).toBe('/forgot-password');
  });

  it('redacts the url of a fetch crumb', () => {
    const crumb = {
      category: 'fetch',
      data: { url: `/api/v1/auth/reset-password?token=${RESET_TOKEN}`, status_code: 400 },
    } as Breadcrumb;

    const result = scrubBreadcrumb(crumb);

    expect(result.data?.url).not.toContain(RESET_TOKEN);
    expect(result.data?.status_code).toBe(400);
  });

  it('passes through a crumb with no data', () => {
    const crumb = { category: 'ui.click' } as Breadcrumb;

    expect(scrubBreadcrumb(crumb)).toBe(crumb);
  });
});

describe('what the SDK sends', () => {
  afterEach(async () => {
    await Sentry.close();
    Sentry.getIsolationScope().clearBreadcrumbs();
    document.body.replaceChildren();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  /** Start the SDK with the options of the app and collect what would leave the browser. */
  function startSdk(options: Sentry.BrowserOptions = {}): string[] {
    const sent: string[] = [];
    Sentry.init({
      dsn: 'https://public@sentry.invalid/1',
      ...reportingOptions,
      ...options,
      transport: (transportOptions) =>
        Sentry.createTransport(transportOptions, async ({ body }) => {
          sent.push(typeof body === 'string' ? body : new TextDecoder().decode(body));
          return { statusCode: 200 };
        }),
    });
    return sent;
  }

  /** What leaves with an error that follows the action: the whole event and its last breadcrumb. */
  async function sendAfter(act: () => void): Promise<{ event: string; crumb: Breadcrumb }> {
    const sent = startSdk();
    act();
    Sentry.captureException(new Error('boom'));
    await Sentry.flush();
    const event = sent.find((envelope) => envelope.includes('boom'))!;
    const { breadcrumbs } = JSON.parse(event.split('\n')[2]) as ErrorEvent;
    return { event, crumb: breadcrumbs!.slice(-1)[0] };
  }

  function actOn(html: string, action: Event): () => void {
    return () => {
      document.body.innerHTML = html;
      document.querySelector('[data-target]')!.dispatchEvent(action);
    };
  }

  it.each(['aria-label', 'title', 'alt', 'name'])(
    'carries no %s of a clicked element or of the one around it',
    async (attribute) => {
      // GIVEN
      const button = `<button id="remove" class="icon" ${attribute}="Remove Jana Novak" data-target></button>`;
      const click = actOn(
        `<p id="row" ${attribute}="Jana Novak">${button}</p>`,
        new MouseEvent('click', { bubbles: true }),
      );

      // WHEN
      const { event, crumb } = await sendAfter(click);

      // THEN
      expect(crumb.category).toBe('ui.click');
      const masked = `[${attribute}="[redacted]"]`;
      expect(crumb.message).toContain(`p#row${masked} > button#remove.icon${masked}`);
      expect(event).not.toContain('Novak');
    },
  );

  it('carries no name or label of a field that is typed into', async () => {
    // GIVEN
    const type = actOn(
      '<input id="field" type="text" name="novak" aria-label="Opinion of Jana Novak" value="Jana Novak" data-target>',
      new KeyboardEvent('keypress', { key: 'a', bubbles: true }),
    );

    // WHEN
    const { event, crumb } = await sendAfter(type);

    // THEN
    expect(crumb.category).toBe('ui.input');
    expect(crumb.message).toContain('input#field');
    expect(crumb.message).toContain('[type="text"]');
    expect(event).not.toMatch(/novak/i);
  });

  it('carries the text of a log line without the values logged beside it', async () => {
    // GIVEN
    const log = () =>
      console.debug('[ERROR] API error', { status: 409, requestId: 'r-1', detail: 'Jana Novak' });

    // WHEN
    const { event, crumb } = await sendAfter(log);

    // THEN
    expect(crumb).toMatchObject({ category: 'console', message: '[ERROR] API error' });
    expect(crumb.data).toEqual({ status: 409, requestId: 'r-1' });
    expect(event).not.toContain('Novak');
  });

  it.each([
    ['an error', new TypeError('Jana Novak'), 'TypeError'],
    ['a line of another library', 'Project of Jana Novak', '[redacted]'],
    ['an object', { owner: 'Jana Novak' }, '[redacted]'],
  ])('carries no text of %s in the console', async (_case, logged, message) => {
    // GIVEN / WHEN
    const { event, crumb } = await sendAfter(() => console.debug(logged, { status: 'Jana Novak' }));

    // THEN
    expect(crumb).toMatchObject({ category: 'console', message });
    expect(event).not.toContain('Novak');
  });

  it('carries no label of an element whose event is reported in place of an error', async () => {
    // GIVEN
    const sent = startSdk();
    document.body.innerHTML = '<img id="photo" alt="Jana Novak" aria-label="Photo of Jana Novak">';
    const failure = new Event('error');
    document.querySelector('img')!.dispatchEvent(failure);

    // WHEN
    Sentry.captureException(failure);
    await Sentry.flush();

    // THEN
    const event = sent.find((envelope) => envelope.includes('"type":"Event"'));
    expect(event).toBeDefined();
    expect(event).not.toContain('Novak');
  });

  it('carries no arguments of a callback that threw', async () => {
    // GIVEN what the SDK adds when a listener or a timer of the page throws
    const sent = startSdk();
    const remove = document.createElement('button');
    remove.setAttribute('aria-label', 'Remove Jana Novak');

    // WHEN
    Sentry.captureException(new Error('boom'), { extra: { arguments: [remove, { owner: 'Jana Novak' }] } });
    await Sentry.flush();

    // THEN
    const event = sent.find((envelope) => envelope.includes('boom'));
    expect(event).toBeDefined();
    expect(event).not.toContain('Novak');
  });

  it('points at an earlier report without its text', async () => {
    // GIVEN
    let earlier = '';

    // WHEN
    const { event, crumb } = await sendAfter(() => {
      earlier = Sentry.captureException(new Error('Jana Novak'));
    });

    // THEN
    expect(crumb).toMatchObject({ category: 'sentry.event', event_id: earlier });
    expect(event).not.toContain('Novak');
  });

  it('starts in the app with the same options', () => {
    // GIVEN
    vi.stubEnv('VITE_SENTRY_DSN', 'https://public@sentry.invalid/1');

    // WHEN
    startSentry();

    // THEN
    const { integrations, ...options } = reportingOptions;
    expect(Sentry.getClient()?.getOptions()).toMatchObject(options);
    expect(Sentry.getClient()?.getIntegrationByName('Breadcrumbs')).toBe(integrations[0]);
  });

  // scrubEvent leaves the Referer header alone: the SDK filters it before the event gets there.
  it.each(['/reset-password', '/verify-email'])(
    'carries no token of a page opened before at %s',
    async (path) => {
      // GIVEN
      vi.spyOn(document, 'referrer', 'get').mockReturnValue(
        `${window.location.origin}${path}?token=${RESET_TOKEN}`,
      );
      const sent = startSdk();

      // WHEN
      Sentry.captureException(new Error('boom'));
      await Sentry.flush();

      // THEN
      const event = sent.find((envelope) => envelope.includes('boom'));
      expect(event).toContain(`"Referer":"${window.location.origin}${path}?token=`);
      expect(event).not.toContain(RESET_TOKEN);
    },
  );

  it('leaves Sentry no place to look up with an error event', async () => {
    // GIVEN
    const sent = startSdk();

    // WHEN
    Sentry.captureException(new Error('boom'));
    await Sentry.flush();

    // THEN
    const event = sent.find((envelope) => envelope.includes('boom'));
    expect(event).toContain('"user":{"geo":{}}');
  });

  it('asks for no IP address with an error event', async () => {
    // GIVEN
    const sent = startSdk();

    // WHEN
    Sentry.captureException(new Error('boom'));
    await Sentry.flush();

    // THEN
    const event = sent.find((envelope) => envelope.includes('boom'));
    expect(event).toContain('"infer_ip":"never"');
    expect(event).not.toContain('ip_address');
  });

  it('asks for no IP address with a session record', async () => {
    // GIVEN a release, without which the SDK drops session records
    const sent = startSdk({ release: 'become@test' });

    // WHEN
    Sentry.startSession();
    Sentry.captureSession();
    await Sentry.flush();

    // THEN
    const session = sent.find((envelope) => envelope.includes('"type":"session"'));
    expect(session).toContain('become@test');
    expect(session).not.toContain('ip_address');
  });
});
