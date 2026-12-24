import { forwardRef, useImperativeHandle } from 'react';
import { vi } from 'vitest';
import { getTurnstileSiteKey } from '@/lib/turnstile';

/** The stand-in's reset(), for a test to see a form asking for a new challenge. */
export const mockTurnstileReset = vi.fn();

/**
 * Stands in for TurnstileField, whose Cloudflare script never loads in the form suites.
 * Clicking its button mints a token, and like the real widget it draws nothing without a
 * sitekey, so a test that does not switch the bot check on never meets it.
 */
export const TurnstileFieldStandIn = forwardRef<
  { reset: () => void },
  { action: string; onToken: (token: string | null) => void }
>(function TurnstileFieldStandIn({ action, onToken }, ref) {
  useImperativeHandle(ref, () => ({ reset: mockTurnstileReset }));
  if (getTurnstileSiteKey() === '') {
    return null;
  }
  return (
    <button type="button" onClick={() => onToken('mock-turnstile-token')}>
      {`mint ${action} token`}
    </button>
  );
});
