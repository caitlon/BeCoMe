import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const sentry = vi.hoisted(() => ({ startSentry: vi.fn(), send: vi.fn(), gone: false }));

/** The module as a build with a DSN has it, or without one. */
async function load({ dsn = 'https://public@sentry.invalid/1' } = {}) {
  vi.stubEnv('VITE_SENTRY_DSN', dsn);
  return import('@/lib/error-reporting');
}

/** An error nothing caught, as the browser announces it. */
function uncaught(error: unknown, message = String(error)) {
  window.dispatchEvent(Object.assign(new Event('error'), { error, message }));
}

function unhandledRejection(reason: unknown) {
  window.dispatchEvent(Object.assign(new Event('unhandledrejection'), { reason }));
}

const settled = () => vi.waitFor(() => expect(sentry.startSentry).toHaveBeenCalled());

/** Every module of a test listens on the same window, so none may outlive its test. */
const listeners: [string, EventListener][] = [];

beforeEach(() => {
  vi.resetModules();
  sentry.gone = false;
  sentry.send.mockReset();
  sentry.startSentry.mockReset().mockReturnValue(sentry.send);
  const add = window.addEventListener.bind(window);
  vi.spyOn(window, 'addEventListener').mockImplementation((type: string, listener: unknown, options?: unknown) => {
    listeners.push([type, listener as EventListener]);
    add(type, listener as EventListener, options as AddEventListenerOptions);
  });
});

afterEach(() => {
  for (const [type, listener] of listeners.splice(0)) window.removeEventListener(type, listener);
  vi.doUnmock('@/lib/sentry');
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('error reporting', () => {
  beforeEach(() => {
    vi.doMock('@/lib/sentry', () => {
      if (sentry.gone) throw new Error('the chunk is gone');
      return { startSentry: sentry.startSentry };
    });
  });

  it('keeps the errors that come before the tracker, and sends them in order once it is there', async () => {
    const { reportError } = await load();
    const [first, second, third] = [new Error('first'), new Error('second'), new Error('third')];

    uncaught(first);
    unhandledRejection(second);
    reportError(third, { contexts: { react: { componentStack: 'at Page' } } });
    expect(sentry.send).not.toHaveBeenCalled();

    await settled();
    expect(sentry.send.mock.calls).toEqual([
      [first, { mechanism: { handled: false, type: 'auto.browser.global_handlers.onerror' } }],
      [second, { mechanism: { handled: false, type: 'auto.browser.global_handlers.onunhandledrejection' } }],
      [third, { contexts: { react: { componentStack: 'at Page' } } }],
    ]);
    expect(sentry.startSentry).toHaveBeenCalledTimes(1);
  });

  it('sends the message of an error that has no error object', async () => {
    await load();

    uncaught(undefined, 'Script error.');

    await settled();
    expect(sentry.send).toHaveBeenCalledWith('Script error.', expect.anything());
  });

  it('sends an error at once when the tracker is there, and leaves the uncaught ones to it', async () => {
    const { reportError, startErrorReporting } = await load();
    await startErrorReporting();
    await startErrorReporting();
    expect(sentry.startSentry).toHaveBeenCalledTimes(1);

    const error = new Error('later');
    reportError(error);
    uncaught(new Error('for the tracker'));
    unhandledRejection(new Error('for the tracker too'));

    expect(sentry.send.mock.calls).toEqual([[error, undefined]]);
  });

  it('keeps an error whose tracker did not load and sends it with the next one', async () => {
    sentry.gone = true;
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const { reportError, startErrorReporting } = await load();
    const [first, second] = [new Error('first'), new Error('second')];
    reportError(first);
    await startErrorReporting();
    await new Promise((resolve) => setTimeout(resolve));
    expect(sentry.startSentry).not.toHaveBeenCalled();
    expect(warn).toHaveBeenCalledWith('[WARN] Error tracker failed to load', expect.anything());

    sentry.gone = false;
    vi.doMock('@/lib/sentry', () => ({ startSentry: sentry.startSentry }));
    reportError(second);

    await settled();
    expect(sentry.send.mock.calls.map(([error]) => error)).toEqual([first, second]);
  });

  it('keeps no more than twenty', async () => {
    const { reportError } = await load();

    for (let i = 0; i < 30; i++) reportError(new Error(String(i)));

    await settled();
    expect(sentry.send).toHaveBeenCalledTimes(20);
  });

  it('does nothing in the prerender, which has no window', async () => {
    vi.stubGlobal('window', undefined);
    const { reportError, startErrorReporting } = await load();

    reportError(new Error('boom'));
    await startErrorReporting();
    await vi.dynamicImportSettled();

    expect(sentry.startSentry).not.toHaveBeenCalled();
  });

  it('does nothing in a build without a DSN', async () => {
    const { reportError, startErrorReporting } = await load({ dsn: '' });

    uncaught(new Error('boom'));
    reportError(new Error('boom'));
    await startErrorReporting();
    await vi.dynamicImportSettled();

    expect(sentry.startSentry).not.toHaveBeenCalled();
  });
});

describe('an early error with the real tracker', () => {
  afterEach(async () => {
    await (await import('@sentry/react')).close();
  });

  it('leaves the browser, unhandled, with no token and no address asked for', async () => {
    const sent: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (_url: string, { body }: { body: string | Uint8Array }) => {
      sent.push(typeof body === 'string' ? body : new TextDecoder().decode(body));
      return new Response('{}');
    }));
    window.history.pushState({}, '', '/reset-password?token=live-single-use-token');
    await load();

    uncaught(new Error('Load failed'));
    unhandledRejection(new Error('Network request failed'));

    for (const message of ['Load failed', 'Network request failed']) {
      await vi.waitFor(() => expect(sent.join()).toContain(message));
      const event = sent.find((envelope) => envelope.includes(message));
      expect(event).toContain('"handled":false');
      expect(event).toContain('"infer_ip":"never"');
      expect(event).not.toContain('live-single-use-token');
    }
    window.history.pushState({}, '', '/');
  });
});
