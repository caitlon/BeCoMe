import { createRef } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import { render } from '@tests/utils';
import { TurnstileField, TurnstileFieldHandle } from '@/components/forms/TurnstileField';
import { takeTurnstileToken } from '@/components/forms/takeTurnstileToken';
import { TurnstileUnfinishedError } from '@/lib/errors';
import i18n from '@/i18n';
import type { TurnstileRenderOptions } from '@/lib/turnstile';

const mockGetTurnstileSiteKey = vi.fn<() => string>();
const mockLoadTurnstileScript = vi.fn();

vi.mock('@/lib/turnstile', () => ({
  getTurnstileSiteKey: () => mockGetTurnstileSiteKey(),
  loadTurnstileScript: () => mockLoadTurnstileScript(),
}));

function makeFakeApi() {
  return { render: vi.fn(), reset: vi.fn(), remove: vi.fn() };
}

/** Renders the field and hands back the options its widget was drawn with. */
async function renderWidget() {
  const api = makeFakeApi();
  api.render.mockReturnValue('widget-1');
  mockLoadTurnstileScript.mockResolvedValue(api);
  const ref = createRef<TurnstileFieldHandle>();
  const view = render(<TurnstileField ref={ref} action="login" />);
  await waitFor(() => expect(api.render).toHaveBeenCalledTimes(1));
  const options = () => api.render.mock.calls[api.render.mock.calls.length - 1][1] as TurnstileRenderOptions;
  const takeToken = () => ref.current!.takeToken();
  return { api, ref, view, options, takeToken };
}

/** Watches a promise, to tell one that is still waiting from one that settled either way. */
function watch(promise: Promise<unknown>) {
  const settled = vi.fn();
  promise.then(settled, settled);
  return settled;
}

const flush = () => act(async () => {});

/** Switches the language, which tears the widget down and draws another. */
async function rebuild(api: ReturnType<typeof makeFakeApi>) {
  await act(async () => {
    await i18n.changeLanguage('cs');
  });
  await waitFor(() => expect(api.render).toHaveBeenCalledTimes(2));
}

type Widget = Awaited<ReturnType<typeof renderWidget>>;

const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

describe('TurnstileField', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetTurnstileSiteKey.mockReturnValue('test-site-key');
  });

  // One test switches language to force a rebuild; the singleton is shared with
  // every other test in this file, and the English copy is asserted below.
  afterEach(async () => {
    vi.useRealTimers();
    if (i18n.resolvedLanguage !== 'en') {
      await i18n.changeLanguage('en');
    }
  });

  it('renders nothing, and never touches the Turnstile script, when the build has no sitekey', async () => {
    mockGetTurnstileSiteKey.mockReturnValue('');
    const ref = createRef<TurnstileFieldHandle>();
    const { container } = render(<TurnstileField ref={ref} action="login" />);

    expect(container).toBeEmptyDOMElement();
    expect(mockLoadTurnstileScript).not.toHaveBeenCalled();
    await expect(ref.current!.takeToken()).resolves.toBeNull();
  });

  it('renders the widget for the action it was given', async () => {
    const api = makeFakeApi();
    api.render.mockReturnValue('widget-1');
    mockLoadTurnstileScript.mockResolvedValue(api);

    render(<TurnstileField action="register" />);

    await waitFor(() => expect(api.render).toHaveBeenCalledTimes(1));

    // The exact defect this guards against: a widget rendered without its
    // action mints a token whose action Cloudflare never reports back, and the
    // API refuses every one of them as an action_mismatch (see
    // api/services/turnstile_service.py).
    const [, options] = api.render.mock.calls[0] as [HTMLElement, TurnstileRenderOptions];
    expect(options.action).toBe('register');
    expect(options.sitekey).toBe('test-site-key');
  });

  it('is refused a token, not handed none, when there is no field to ask', async () => {
    await expect(takeTurnstileToken(null)).rejects.toEqual(new TurnstileUnfinishedError('failed'));
  });

  it('hands over a held token once, and the next press waits for a new one', async () => {
    const { api, options, takeToken } = await renderWidget();
    act(() => options().callback('first'));

    await expect(takeToken()).resolves.toBe('first');
    expect(api.reset).not.toHaveBeenCalled();
    const second = takeToken();
    const settled = watch(second);
    await flush();
    expect(settled).not.toHaveBeenCalled();
    // A widget whose token is gone mints no other by itself.
    expect(api.reset).toHaveBeenCalledExactlyOnceWith('widget-1');

    act(() => options().callback('second'));
    await expect(second).resolves.toBe('second');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps a wait going through a rebuild, and the new widget answers it', async () => {
    const { api, options, takeToken } = await renderWidget();
    const token = takeToken();

    await rebuild(api);
    act(() => options().callback('from-the-new-widget'));

    await expect(token).resolves.toBe('from-the-new-widget');
  });

  it('drops a wait without settling it when the field is unmounted', async () => {
    const { view, takeToken } = await renderWidget();
    vi.useFakeTimers();
    const settled = watch(takeToken());
    expect(vi.getTimerCount()).toBe(1);

    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
    await advance(15_000);

    expect(settled).not.toHaveBeenCalled();
  });

  it('lets a newer call take the wait over, and never settles the older one', async () => {
    const { options, takeToken } = await renderWidget();
    vi.useFakeTimers();
    const older = watch(takeToken());
    const newer = takeToken();
    expect(vi.getTimerCount()).toBe(1);

    act(() => options().callback('one-token'));

    await expect(newer).resolves.toBe('one-token');
    expect(older).not.toHaveBeenCalled();
  });

  it('drops a token that expires while held, and a press waits for the new one', async () => {
    const { api, options, takeToken } = await renderWidget();
    act(() => options().callback('stale'));

    act(() => options()['expired-callback']());
    expect(api.reset).toHaveBeenCalledWith('widget-1');
    const token = takeToken();
    act(() => options().callback('fresh'));

    await expect(token).resolves.toBe('fresh');
  });

  it('gives up on a token after 15 seconds', async () => {
    const { api, ref, takeToken } = await renderWidget();
    vi.useFakeTimers();
    const token = takeToken();
    const settled = watch(token);
    const refused = expect(token).rejects.toEqual(new TurnstileUnfinishedError('late'));

    await advance(14_999);
    expect(settled).not.toHaveBeenCalled();
    await advance(1);
    await refused;

    // The reset a form sends next must not restart a check the person may be in the middle of.
    act(() => ref.current!.reset());
    expect(api.reset).not.toHaveBeenCalled();
  });

  it('ends a wait when the widget reports an error, and shows the error line', async () => {
    const { options, takeToken } = await renderWidget();
    vi.useFakeTimers();
    const refused = expect(takeToken()).rejects.toEqual(new TurnstileUnfinishedError('failed'));

    act(() => options()['error-callback']());

    await refused;
    expect(vi.getTimerCount()).toBe(0);
    expect(
      screen.getByText("We couldn't confirm you are human. Try again, and reload the page if it keeps failing.")
    ).toBeInTheDocument();
  });

  it.each([
    ['the script fails to load', () => Promise.reject(new Error('network down'))],
    [
      'Cloudflare draws no widget',
      () => Promise.resolve({ ...makeFakeApi(), render: vi.fn() }),
    ],
  ])('ends a wait when %s, and each next press loads it again', async (_case, load) => {
    let start!: () => void;
    const started = new Promise<void>((resolve) => {
      start = resolve;
    });
    mockLoadTurnstileScript.mockReturnValue(started.then(load));
    const ref = createRef<TurnstileFieldHandle>();
    render(<TurnstileField ref={ref} action="login" />);
    const refused = expect(ref.current!.takeToken()).rejects.toEqual(
      new TurnstileUnfinishedError('failed')
    );

    await act(async () => start());
    await refused;

    mockLoadTurnstileScript.mockImplementation(load);
    let refusedAgain!: Promise<void>;
    await act(async () => {
      refusedAgain = expect(ref.current!.takeToken()).rejects.toEqual(new TurnstileUnfinishedError('failed'));
    });
    await refusedAgain;
    expect(screen.getByRole('alert')).toBeInTheDocument();

    const api = makeFakeApi();
    api.render.mockReturnValue('widget-1');
    mockLoadTurnstileScript.mockResolvedValue(api);
    let token!: Promise<string | null>;
    await act(async () => {
      token = ref.current!.takeToken();
    });
    expect(mockLoadTurnstileScript).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    act(() => (api.render.mock.calls[0][1] as TurnstileRenderOptions).callback('at-last'));
    await expect(token).resolves.toBe('at-last');
  });

  it('starts a fresh challenge when pressed after the widget failed', async () => {
    const { api, options, takeToken } = await renderWidget();
    act(() => options()['error-callback']());

    let token!: Promise<string | null>;
    act(() => {
      token = takeToken();
    });

    expect(api.reset).toHaveBeenCalledWith('widget-1');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    act(() => options().callback('after-the-retry'));
    await expect(token).resolves.toBe('after-the-retry');
  });

  it.each([
    ['the widget reports an error', async ({ options }: Widget) => act(() => options()['error-callback']())],
    ['a rebuild replaces the widget', ({ api }: Widget) => rebuild(api)],
  ])('forgets a held token when %s', async (_case, happen) => {
    const widget = await renderWidget();
    act(() => widget.options().callback('held'));
    await happen(widget);

    let token!: Promise<string | null>;
    act(() => {
      token = widget.takeToken();
    });
    act(() => widget.options().callback('fresh'));

    await expect(token).resolves.toBe('fresh');
  });

  it.each(['held', 'awaited'])('restarts the widget once on reset after taking a token that was %s', async (how) => {
    const { api, ref, options, takeToken } = await renderWidget();
    if (how === 'held') act(() => options().callback('spent'));
    const token = takeToken();
    if (how === 'awaited') act(() => options().callback('spent'));
    await token;

    act(() => ref.current!.reset());
    act(() => ref.current!.reset());

    expect(api.reset).toHaveBeenCalledTimes(1);
    expect(api.reset).toHaveBeenCalledWith('widget-1');
  });

  it('leaves a challenge nobody has spent a token of alone on reset', async () => {
    const { api, ref, options, takeToken } = await renderWidget();
    act(() => ref.current!.reset());
    act(() => options().callback('held'));
    act(() => ref.current!.reset());
    await expect(takeToken()).resolves.toBe('held');
    act(() => options().callback('minted-since'));

    act(() => ref.current!.reset());

    expect(api.reset).not.toHaveBeenCalled();
  });

  it('leaves the rebuilt widget alone on reset, its token not yet spent', async () => {
    const { api, ref, options, takeToken } = await renderWidget();
    act(() => options().callback('spent'));
    await takeToken();
    await rebuild(api);

    act(() => ref.current!.reset());

    expect(api.reset).not.toHaveBeenCalled();
  });

  it('shows the same error when Cloudflare refuses to render a widget at all', async () => {
    const api = makeFakeApi();
    api.render.mockReturnValue(undefined);
    mockLoadTurnstileScript.mockResolvedValue(api);

    render(<TurnstileField action="login" />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });
  });

  it('shows the error, with its icon, when the Turnstile script itself fails to load', async () => {
    mockLoadTurnstileScript.mockRejectedValue(new Error('network down'));

    render(<TurnstileField action="login" />);

    const alert = await screen.findByRole('alert');
    expect(alert.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  it('does not draw a widget into a container that unmounted while the script was still loading', async () => {
    let resolveScript!: (api: ReturnType<typeof makeFakeApi>) => void;
    mockLoadTurnstileScript.mockReturnValue(
      new Promise((resolve) => {
        resolveScript = resolve;
      })
    );
    const api = makeFakeApi();

    const { unmount } = render(<TurnstileField action="login" />);
    unmount();
    await act(async () => {
      resolveScript(api);
    });

    expect(api.render).not.toHaveBeenCalled();
  });

  it('drops the error line when a language switch rebuilds the widget', async () => {
    // Cloudflare fixes theme and language at render time, so changing either tears
    // the widget down and builds another. The replacement has failed at nothing, and
    // leaving the old widget's red line under it told the user to fix a problem that
    // no longer existed - and that no amount of solving the new challenge cleared,
    // since only an arriving token used to reset the flag.
    const api = makeFakeApi();
    api.render.mockReturnValue('widget-1');
    mockLoadTurnstileScript.mockResolvedValue(api);

    render(<TurnstileField action="login" />);
    await waitFor(() => expect(api.render).toHaveBeenCalledTimes(1));

    const [, options] = api.render.mock.calls[0] as [HTMLElement, TurnstileRenderOptions];
    act(() => options['error-callback']());
    expect(screen.getByRole('alert')).toBeInTheDocument();

    api.render.mockReturnValue('widget-2');
    await act(async () => {
      await i18n.changeLanguage('cs');
    });

    await waitFor(() => expect(api.render).toHaveBeenCalledTimes(2));
    expect(api.remove).toHaveBeenCalledWith('widget-1');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('tears the widget down on unmount instead of leaking it for the page', async () => {
    const api = makeFakeApi();
    api.render.mockReturnValue('widget-1');
    mockLoadTurnstileScript.mockResolvedValue(api);

    const { unmount } = render(<TurnstileField action="login" />);
    await waitFor(() => expect(api.render).toHaveBeenCalledTimes(1));

    unmount();

    expect(api.remove).toHaveBeenCalledWith('widget-1');
  });
});
