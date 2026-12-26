import { afterEach, describe, it, expect, vi } from 'vitest';
import * as Sentry from '@sentry/react';
import type { Breadcrumb, ErrorEvent } from '@sentry/react';
import { HttpError, NetworkError, ServerError } from '@/lib/errors';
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

  /** The last error event among what left. */
  const sentEvent = (sent: string[]) =>
    sent.filter((envelope) => envelope.includes('{"type":"event"}')).slice(-1)[0];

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
    const event = sentEvent(sent);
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
    const event = sentEvent(sent);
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
    const event = sentEvent(sent);
    expect(event).toBeDefined();
    expect(event).not.toContain('Novak');
  });

  /** The errors in the event that leaves with this one, as class and text. */
  async function errorsSentWith(failure: unknown): Promise<string[]> {
    const sent = startSdk();
    Sentry.captureException(failure);
    await Sentry.flush();
    const event = sentEvent(sent);
    expect(event).not.toMatch(/jana|novak/i);
    const { exception, message } = JSON.parse(event.split('\n')[2]) as ErrorEvent;
    return exception?.values?.map(({ type, value }) => `${type}: ${value}`) ?? [String(message)];
  }

  // The wording of Chromium, Firefox and WebKit for `JSON.parse('Jana Novak')` and its like.
  it.each([
    ['SyntaxError', `Unexpected token 'J', "Jana Novak" is not valid JSON`, 'Unexpected token [...] is not valid JSON'],
    ['SyntaxError', `Unexpected token 'N', ..."Jana","last":Novak}" is not valid JSON`, 'Unexpected token [...] is not valid JSON'],
    ['SyntaxError', 'JSON.parse: unexpected character at line 1 column 1 of the JSON data', 'JSON.parse: unexpected character'],
    ['SyntaxError', 'JSON Parse error: Unexpected identifier "Jana"', 'JSON Parse error: Unexpected identifier'],
    ['TypeError', "Failed to execute 'fetch' on 'Window': Failed to parse URL from http://[Jana Novak", 'Failed to parse URL'],
    ['TypeError', 'URL constructor: Jana Novak is not a valid URL.', 'is not a valid URL'],
    ['TypeError', '"Jana Novak" cannot be parsed as a URL.', 'cannot be parsed as a URL'],
    ['TypeError', "Cannot read properties of undefined (reading 'Jana Novak')", 'Cannot read properties of undefined'],
    ['TypeError', `can't access property "Jana Novak", o.x is undefined`, "can't access property [...] is undefined"],
    ['TypeError', 'o.Jana Novak is not a function', 'is not a function'],
    ['TypeError', 'Failed to fetch dynamically imported module: https://a.example/Jana.js', 'Failed to fetch dynamically imported module'],
    ['Error', 'Minified React error #31; visit https://react.dev/errors/31?args[]=Jana%20Novak for the full message', 'Minified React error #31'],
    ['ZodError', '[{"code":"custom","path":["name"],"message":"Jana Novak"}]', '[redacted]'],
    ['RangeError', 'Invalid currency code : Jana', '[redacted]'],
  ])('carries the class and the known text of a %s: %s', async (name, message, text) => {
    expect(await errorsSentWith(Object.assign(new Error(message), { name }))).toEqual([`${name}: ${text}`]);
  });

  it('carries no piece of an answer that is no JSON', async () => {
    let failure: unknown;
    try {
      JSON.parse('{"first_name":"Jana","last_name":Novak}');
    } catch (error) {
      failure = error;
    }

    expect(await errorsSentWith(failure)).toEqual(['SyntaxError: Unexpected token [...] is not valid JSON']);
  });

  it('carries the status of a refused request in place of the text of the server', async () => {
    expect(await errorsSentWith(new HttpError('Jana Novak is a member', 409))).toEqual(['HttpError: HTTP 409']);
    expect(await errorsSentWith(new ServerError('Jana Novak'))).toEqual(['HttpError: HTTP 500']);
    const caused = Object.assign(new HttpError('Jana Novak', 404), { cause: new Error('Jana') });
    expect(await errorsSentWith(caused)).toEqual(['Error: [redacted]', 'HttpError: HTTP 404']);
    const nested = new NetworkError('Jana Novak', { cause: new HttpError('Jana', 502) });
    expect(await errorsSentWith(nested)).toEqual(['HttpError: HTTP 502', 'NetworkError: [redacted]']);
  });

  it('carries no line of a message as a frame of the stack', async () => {
    // GIVEN the stack as Chromium writes it, with the message at its top
    const page = `${window.location.origin}/assets/page.js`;
    const failure = new Error('bad row');
    failure.message = [
      'bad row',
      'Jana Novak https://a.example/jana-novak.js:1:2',
      '    at JanaNovak (x.js:1:1)',
      '    at JanaNovak (data:jana,novak)',
      '    at safari-extension JanaNovak (https://jana.example/novak.js:1:1)',
      `    at JanaNovak (${window.location.origin}/jana-novak.js:1:1)`,
    ].join('\n');
    failure.stack = `Error: ${failure.message}\n    at save (${page}:10:5)`;
    const sent = startSdk();

    // WHEN
    Sentry.captureException(failure);
    await Sentry.flush();

    // THEN
    const { exception } = JSON.parse(sentEvent(sent).split('\n')[2]) as ErrorEvent;
    expect(sentEvent(sent)).not.toMatch(/jana|novak/i);
    expect(exception?.values?.[0].stacktrace?.frames).toEqual([
      expect.objectContaining({ function: 'save', filename: page, lineno: 10 }),
    ]);
  });

  it('carries no token of the page as the file of an error that names none', async () => {
    // GIVEN an error of another site's script, of which the browser tells nothing
    window.history.pushState({}, '', `/reset-password?token=${RESET_TOKEN}`);
    const sent = startSdk();

    // WHEN
    window.dispatchEvent(new ErrorEvent('error', { message: 'Script error.' }));
    await Sentry.flush();

    // THEN
    window.history.pushState({}, '', '/');
    const event = sentEvent(sent);
    expect(event).toContain('/reset-password?token=%5Bredacted%5D","function":"?"');
    expect(event).not.toContain(RESET_TOKEN);
  });

  it('sends an error whose name is no text', async () => {
    expect(await errorsSentWith(Object.assign(new Error('Load failed'), { name: 7 }))).toEqual(['7: Load failed']);
  });

  it('keeps the frames of other sites in an ordinary error', async () => {
    const failure = new TypeError('a is undefined');
    failure.stack = 'TypeError: a is undefined\n    at render (https://widget.example/api.js:10:5)';
    const sent = startSdk();

    Sentry.captureException(failure);
    await Sentry.flush();

    expect(sentEvent(sent)).toContain('"filename":"https://widget.example/api.js"');
  });

  it('carries no message as a frame when the class is not called an error', async () => {
    const failure = Object.assign(new Error('bad Jana at https://a.example/novak.js:1:2'), { name: 'Violation' });
    failure.stack = `Violation: ${failure.message}\n    at save (${window.location.origin}/assets/page.js:10:5)`;

    expect(await errorsSentWith(failure)).toEqual(['Violation: [redacted]']);
  });

  it('carries the known texts alone of a cause and of a group', async () => {
    const cause = new TypeError('URL constructor: Jana Novak is not a valid URL.');

    expect(await errorsSentWith(new NetworkError(cause.message, { cause }))).toEqual([
      'TypeError: is not a valid URL',
      'NetworkError: is not a valid URL',
    ]);
    const group = Object.assign(new Error('Jana Novak'), { errors: [new HttpError('Jana', 503), new Error('Failed to fetch')] });
    expect(await errorsSentWith(group)).toEqual(['Error: Failed to fetch', 'HttpError: HTTP 503', 'Error: [redacted]']);
  });

  it.each([
    ['a text', 'Jana Novak', ['Error: [redacted]']],
    ['an object', { owner: 'Jana Novak', 'Jana Novak': 1 }, ['Error: captured as exception']],
    ['an object with an error in it', { reason: new Error('Jana Novak') }, ['Error: [redacted]']],
    ['a refusal of the browser', new DOMException("'#Jana' is not a valid selector.", 'SyntaxError'), ['SyntaxError: is not a valid selector']],
  ])('carries no text of %s thrown in place of an error', async (_case, failure, errors) => {
    expect(await errorsSentWith(failure)).toEqual(errors);
  });

  it.each([
    ['a text', 'Jana Novak', 'Non-Error promise rejection captured'],
    ['an object', { 'Jana Novak': 1 }, 'captured as promise rejection'],
  ])('carries no text of %s in a rejection that nothing handled', async (_case, reason, text) => {
    // GIVEN
    const sent = startSdk();

    // WHEN
    window.dispatchEvent(Object.assign(new Event('unhandledrejection'), { reason }));
    await Sentry.flush();

    // THEN
    const event = sentEvent(sent);
    expect(event).toContain(`"type":"UnhandledRejection","value":"${text}"`);
    expect(event).not.toMatch(/Jana|Novak/);
  });

  it('carries no text of a message', async () => {
    // GIVEN
    const sent = startSdk();

    // WHEN
    Sentry.captureMessage('Uncaught SyntaxError: "Jana Novak" is not valid JSON');
    Sentry.captureMessage(Sentry.parameterize`Hello ${'Jana Novak'}`);
    await Sentry.flush();

    // THEN
    expect(sent.join()).toContain('"message":"is not valid JSON"');
    expect(sent.join()).not.toMatch(/Jana|Novak/);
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
      const event = sentEvent(sent);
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
    const event = sentEvent(sent);
    expect(event).toContain('"user":{"geo":{}}');
  });

  it('asks for no IP address with an error event', async () => {
    // GIVEN
    const sent = startSdk();

    // WHEN
    Sentry.captureException(new Error('boom'));
    await Sentry.flush();

    // THEN
    const event = sentEvent(sent);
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
