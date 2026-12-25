import { Component, type ErrorInfo, type ReactNode } from 'react';
import i18n from '@/i18n';
import { reportError } from '@/lib/error-reporting';
import { logger } from '@/lib/logger';

interface ErrorBoundaryProps {
  readonly children: ReactNode;
  /** Rendered instead of the default full-page recovery screen when the boundary catches. */
  readonly fallback?: ReactNode;
  /** A change of this value drops the caught error and renders the children again. */
  readonly resetKey?: string;
  /** Called on every catch, so the owner of a silent fallback can drop what pointed at it. */
  readonly onError?: () => void;
}

interface ErrorBoundaryState {
  readonly hasError: boolean;
  readonly resetKey?: string;
}

/**
 * Catches rendering errors anywhere below it and shows a recovery screen.
 *
 * Fallback text is read from the i18n singleton via `i18n.t` rather than the
 * `useTranslation` hook: a class component cannot call hooks, and reading the
 * singleton directly keeps the boundary independent of React context, so it
 * still renders correctly even if a context provider is what failed.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, resetKey: this.props.resetKey };

  // Never cleared by a commit that succeeds: children can render empty first and fail only after.
  private readonly reported = new Set<string>();

  static getDerivedStateFromError(): Partial<ErrorBoundaryState> {
    return { hasError: true };
  }

  static getDerivedStateFromProps(
    { resetKey }: ErrorBoundaryProps,
    state: ErrorBoundaryState,
  ): ErrorBoundaryState | null {
    return resetKey === state.resetKey ? null : { hasError: false, resetKey };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Children that fail the same way after every reset are one event, not one per reset. The stack
    // keeps apart two components that throw the same text.
    const failure = `${String(error)}\n${info.componentStack}`;
    if (!this.reported.has(failure)) {
      this.reported.add(failure);
      logger.error('React rendering error', {
        error: error.message,
        componentStack: info.componentStack,
      });
      // Forward to the error tracker: a caught render error never reaches the global handler,
      // so without this the most catastrophic frontend failures stay invisible.
      reportError(error, {
        contexts: { react: { componentStack: info.componentStack } },
      });
    }
    this.props.onError?.();
  }

  private readonly handleReload = (): void => {
    globalThis.location.reload();
  };

  render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback !== undefined) {
        return this.props.fallback;
      }

      return (
        <main
          id="main-content"
          tabIndex={-1}
          role="alert"
          className="min-h-screen flex flex-col items-center justify-center gap-4 p-6 text-center"
        >
          <h1 className="text-2xl font-semibold">{i18n.t('errorBoundary.title')}</h1>
          <p className="text-muted-foreground">{i18n.t('errorBoundary.description')}</p>
          <button
            type="button"
            onClick={this.handleReload}
            className="rounded-md bg-primary px-4 py-2 text-primary-foreground"
          >
            {i18n.t('errorBoundary.reload')}
          </button>
        </main>
      );
    }

    return this.props.children;
  }
}
