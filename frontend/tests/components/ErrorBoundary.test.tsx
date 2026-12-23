import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import * as Sentry from '@sentry/react';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import i18n from '@/i18n';

vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));

function Boom(): never {
  throw new Error('render explosion');
}

function Fail({ message }: { readonly message: string }): never {
  throw new Error(message);
}

describe('ErrorBoundary', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.mocked(Sentry.captureException).mockClear();
  });

  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('renders children when there is no error', () => {
    render(
      <ErrorBoundary>
        <p>safe content</p>
      </ErrorBoundary>
    );

    expect(screen.getByText('safe content')).toBeInTheDocument();
  });

  it('renders an alert fallback when a child throws', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>
    );

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.getByText(/something went wrong/i)).toBeInTheDocument();
  });

  it('calls onError once when a child throws, and not when it does not', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const onError = vi.fn();

    render(
      <ErrorBoundary fallback={null} onError={onError}>
        <p>safe content</p>
      </ErrorBoundary>
    );
    expect(onError).not.toHaveBeenCalled();

    render(
      <ErrorBoundary fallback={null} onError={onError}>
        <Boom />
      </ErrorBoundary>
    );
    expect(onError).toHaveBeenCalledTimes(1);
  });

  it('renders the fallback as a focusable main#main-content so the skip link has a target', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>
    );

    const main = screen.getByRole('alert');
    expect(main.tagName).toBe('MAIN');
    expect(main).toHaveAttribute('id', 'main-content');
    expect(main).toHaveAttribute('tabindex', '-1');
  });

  it('renders the translated fallback for the active language', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    await i18n.changeLanguage('cs');

    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>
    );

    expect(screen.getByText('Něco se pokazilo')).toBeInTheDocument();
  });

  it('logs the rendering error', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>
    );

    const loggedReactError = errorSpy.mock.calls.some(
      (call) => typeof call[0] === 'string' && call[0].includes('React rendering error')
    );
    expect(loggedReactError).toBe(true);
  });

  it('forwards the caught error to Sentry', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>
    );

    expect(Sentry.captureException).toHaveBeenCalledWith(
      expect.objectContaining({ message: 'render explosion' }),
      expect.anything()
    );
  });

  it('renders the custom fallback instead of the default recovery screen when provided', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary fallback={<p>custom fallback</p>}>
        <Boom />
      </ErrorBoundary>
    );

    expect(screen.getByText('custom fallback')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/something went wrong/i)).not.toBeInTheDocument();
  });

  it('still logs and forwards to Sentry when a custom fallback is provided', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <ErrorBoundary fallback={<p>custom fallback</p>}>
        <Boom />
      </ErrorBoundary>
    );

    const loggedReactError = errorSpy.mock.calls.some(
      (call) => typeof call[0] === 'string' && call[0].includes('React rendering error')
    );
    expect(loggedReactError).toBe(true);
    expect(Sentry.captureException).toHaveBeenCalledWith(
      expect.objectContaining({ message: 'render explosion' }),
      expect.anything()
    );
  });

  it('renders the children again when the reset key changes, and only then', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const page = (resetKey: string, fails: boolean) => (
      <ErrorBoundary fallback={<p>custom fallback</p>} resetKey={resetKey}>
        {fails ? <Boom /> : <p>content</p>}
      </ErrorBoundary>
    );
    const { rerender } = render(page('/a', true));
    expect(screen.getByText('custom fallback')).toBeInTheDocument();

    rerender(page('/a', false));
    expect(screen.getByText('custom fallback')).toBeInTheDocument();

    rerender(page('/b', false));
    expect(screen.getByText('content')).toBeInTheDocument();
  });

  it('catches again when the children still fail after a reset', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const page = (resetKey: string) => (
      <ErrorBoundary fallback={<p>custom fallback</p>} resetKey={resetKey}>
        <Boom />
      </ErrorBoundary>
    );
    const { rerender } = render(page('/a'));

    rerender(page('/b'));

    expect(screen.getByText('custom fallback')).toBeInTheDocument();
  });

  it('reports the same failure once across resets, and tells onError each time', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const onError = vi.fn();
    const page = (resetKey: string) => (
      <ErrorBoundary fallback={null} resetKey={resetKey} onError={onError}>
        <Boom />
      </ErrorBoundary>
    );
    const { rerender } = render(page('/a'));

    rerender(page('/b'));

    const logged = errorSpy.mock.calls.filter((call) => call[0] === '[ERROR] React rendering error');
    expect(logged).toHaveLength(1);
    expect(Sentry.captureException).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(2);
  });

  it('reports two components that throw the same text apart', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const page = (resetKey: string, failing: ReactNode) => (
      <ErrorBoundary fallback={null} resetKey={resetKey}>
        {failing}
      </ErrorBoundary>
    );
    const { rerender } = render(page('/a', <Boom />));

    rerender(page('/b', <Fail message="render explosion" />));

    expect(Sentry.captureException).toHaveBeenCalledTimes(2);
  });

  it('reports a different failure after a reset', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const page = (resetKey: string, message: string) => (
      <ErrorBoundary fallback={null} resetKey={resetKey}>
        <Fail message={message} />
      </ErrorBoundary>
    );
    const { rerender } = render(page('/a', 'first failure'));

    rerender(page('/b', 'second failure'));

    expect(Sentry.captureException).toHaveBeenCalledTimes(2);
    expect(Sentry.captureException).toHaveBeenLastCalledWith(
      expect.objectContaining({ message: 'second failure' }),
      expect.anything()
    );
  });
});
