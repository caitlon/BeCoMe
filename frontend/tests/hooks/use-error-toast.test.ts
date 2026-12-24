import { describe, it, expect, vi, beforeEach } from 'vitest';
import { createElement, type ReactNode } from 'react';
import { renderHook, act } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import i18n from '@/i18n';

const { mockToast } = vi.hoisted(() => ({ mockToast: vi.fn() }));

vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

import { useErrorToast } from '@/hooks/use-error-toast';
import { HttpError } from '@/lib/errors';

const i18nWrapper = ({ children }: { children: ReactNode }) =>
  createElement(I18nextProvider, { i18n }, children);

describe('useErrorToast', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the translated line for an HttpError with a known code', () => {
    const { result } = renderHook(() => useErrorToast(), { wrapper: i18nWrapper });

    act(() => {
      result.current(
        new HttpError('English server detail', 404, 'invitee_not_found'),
        'Error',
        'Something went wrong'
      );
    });

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      title: 'Error',
      description: i18n.t('errors.inviteeNotFound'),
      variant: 'destructive',
    });
  });

  it('shows the fallback for an unknown error', () => {
    const { result } = renderHook(() => useErrorToast(), { wrapper: i18nWrapper });

    act(() => {
      result.current('network failure', 'Error', 'Something went wrong');
    });

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      title: 'Error',
      description: 'Something went wrong',
      variant: 'destructive',
    });
  });
});
