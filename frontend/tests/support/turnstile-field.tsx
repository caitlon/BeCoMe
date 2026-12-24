import { forwardRef, useImperativeHandle, useState } from 'react';
import { vi } from 'vitest';
import type { TurnstileFieldHandle } from '@/components/forms/TurnstileField';
import { getTurnstileSiteKey } from '@/lib/turnstile';
import { deferred } from './deferred';

/** The stand-in's reset(), for a test to see a form asking for a new challenge. */
export const mockTurnstileReset = vi.fn();

/**
 * Stands in for TurnstileField, whose Cloudflare script never loads in the form suites.
 * Clicking its button mints a token, and like the real widget it draws nothing without a
 * sitekey, so a test that does not switch the bot check on never meets it.
 */
export const TurnstileFieldStandIn = forwardRef<
  TurnstileFieldHandle,
  { action: string }
>(function TurnstileFieldStandIn({ action }, ref) {
  const [token] = useState(() => deferred<string>());
  useImperativeHandle(ref, () => ({
    reset: mockTurnstileReset,
    takeToken: () => (getTurnstileSiteKey() === '' ? Promise.resolve(null) : token.promise),
  }));
  if (getTurnstileSiteKey() === '') {
    return null;
  }
  return (
    <button type="button" onClick={() => token.resolve('mock-turnstile-token')}>
      {`mint ${action} token`}
    </button>
  );
});
