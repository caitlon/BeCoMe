import { afterEach, beforeAll, describe, it, expect, vi } from 'vitest';
import i18n from '@/i18n';
import { describeError, type Translate } from '@/lib/errorMessages';
import {
  NetworkError,
  ServerError,
  RateLimitError,
  UnauthorizedError,
  ForbiddenError,
  HttpError,
  TURNSTILE_REFUSED_CODE,
  TurnstileUnfinishedError,
} from '@/lib/errors';

// Identity translator: makes assertions read as "which key was picked",
// independent of the actual English/Czech copy in the i18n JSON files.
const t = (key: string) => key;

// Mimics i18next's {{placeholder}} interpolation, so assertions can verify
// both which key was picked AND that the options were threaded through.
const tInterpolate = (key: string, options?: Record<string, unknown>) => {
  const templates: Record<string, string> = {
    'errors.tooManyAttempts': 'Too many attempts.',
    'errors.tooManyAttemptsRetry': 'Too many attempts. Retry in {{seconds}}s.',
  };
  const template = templates[key] ?? key;
  if (!options) return template;
  return template.replace(/{{(\w+)}}/g, (_match, name: string) => String(options[name] ?? ''));
};

describe('describeError', () => {
  beforeAll(() => i18n.loadLanguages('cs'));

  it('maps a NetworkError to the serviceUnavailable key', () => {
    expect(describeError(new NetworkError(), t, 'fallback')).toBe('errors.serviceUnavailable');
  });

  describe.each(['en', 'cs'])('without a connection, in %s', (language) => {
    const common = i18n.getFixedT(language, 'common') as Translate;
    const offline = {
      en: 'You seem to be offline. Check your connection and try again.',
      cs: 'Zdá se, že jste offline. Zkontrolujte připojení a zkuste to znovu.',
    }[language];
    const unavailable = {
      en: 'The service is temporarily unavailable. Please try again in a moment.',
      cs: 'Služba je dočasně nedostupná. Zkuste to prosím za chvíli.',
    }[language];

    afterEach(() => vi.restoreAllMocks());

    it('names the connection for a NetworkError, also once the connection is back', () => {
      const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
      const error = new NetworkError();
      expect(describeError(error, common, 'fallback')).toBe(offline);

      onLine.mockReturnValue(true);
      expect(describeError(error, common, 'fallback')).toBe(offline);
    });

    it('names the service for a NetworkError of a browser that is online, also once it is not', () => {
      const error = new NetworkError();
      vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);

      expect(describeError(error, common, 'fallback')).toBe(unavailable);
    });

    it('names the service for a 503', () => {
      vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);

      expect(describeError(new ServerError('down', 503), common, 'fallback')).toBe(unavailable);
    });
  });

  it('maps a ServerError to the serviceUnavailable key', () => {
    expect(describeError(new ServerError(), t, 'fallback')).toBe('errors.serviceUnavailable');
  });

  it('maps a RateLimitError to the tooManyAttempts key', () => {
    expect(describeError(new RateLimitError(), t, 'fallback')).toBe('errors.tooManyAttempts');
  });

  it('includes the retry delay when the RateLimitError carries a retryAfter', () => {
    const result = describeError(new RateLimitError('Too many requests', 30), tInterpolate, 'fallback');
    expect(result).toBe('Too many attempts. Retry in 30s.');
    expect(result).toContain('30');
  });

  it('falls back to the plain tooManyAttempts key when retryAfter is absent', () => {
    expect(describeError(new RateLimitError(), tInterpolate, 'fallback')).toBe(
      'Too many attempts.'
    );
  });

  it('falls back to the plain tooManyAttempts key when retryAfter is not positive', () => {
    expect(describeError(new RateLimitError('Too many requests', 0), tInterpolate, 'fallback')).toBe(
      'Too many attempts.'
    );
  });

  it('maps a refused bot check to its own key, not the server sentence', () => {
    // The API's detail is an English constant. Showing it would put English in a
    // Czech UI and tie the app to wording the server is free to change.
    const refused = new ForbiddenError(
      'Could not confirm you are human. Reload the page and try again.',
      TURNSTILE_REFUSED_CODE
    );
    expect(describeError(refused, t, 'fallback')).toBe('errors.turnstileRefused');
  });

  it.each([
    ['late', 'en', 'The check that you are human has not finished yet. If it asks you for something, do that first, then try again.'],
    ['late', 'cs', 'Ověření, že nejste robot, ještě neskončilo. Pokud po vás něco chce, nejdřív to dokončete a pak to zkuste znovu.'],
    ['failed', 'en', "We couldn't confirm you are human. Try again, and reload the page if it keeps failing."],
    ['failed', 'cs', 'Nepodařilo se ověřit, že nejste robot. Zkuste to znovu, a pokud to nepomůže, načtěte stránku znovu.'],
  ] as const)('says why a %s bot check sent nothing, in %s', (reason, language, message) => {
    const error = new TurnstileUnfinishedError(reason);
    expect(describeError(error, i18n.getFixedT(language, 'common'), 'fallback')).toBe(message);
  });

  it.each([
    ['invitee_not_found', 404, 'errors.inviteeNotFound'],
    ['already_invited', 409, 'errors.alreadyInvited'],
    ['already_member', 409, 'errors.alreadyMember'],
    ['example_project_not_invitable', 409, 'errors.exampleProjectNotInvitable'],
    ['invitation_not_found', 404, 'errors.invitationNotFound'],
    ['admin_cannot_leave', 409, 'errors.adminCannotLeave'],
    ['photo_type_not_allowed', 400, 'errors.photoTypeNotAllowed'],
    ['photo_too_large', 400, 'errors.photoTooLarge'],
    ['photo_content_mismatch', 400, 'errors.photoContentMismatch'],
    ['photo_unreadable', 400, 'errors.photoUnreadable'],
    ['photo_dimensions_too_large', 400, 'errors.photoDimensionsTooLarge'],
    ['csrf_invalid', 403, 'errors.sessionChanged'],
    ['invalid_credentials', 401, 'errors.invalidCredentials'],
    ['disposable_email_domain', 400, 'errors.disposableEmailDomain'],
    ['unresolvable_email_domain', 400, 'errors.unresolvableEmailDomain'],
    ['values_out_of_range', 422, 'errors.valuesOutOfRange'],
    ['scale_excludes_opinions', 409, 'errors.scaleExcludesOpinions'],
    ['scale_range_invalid', 422, 'errors.scaleRangeInvalid'],
    ['invalid_project_disposition', 422, 'errors.invalidProjectDisposition'],
    ['account_has_owned_projects', 409, 'errors.accountHasOwnedProjects'],
    ['current_password_incorrect', 400, 'errors.currentPasswordIncorrect'],
  ])('maps the %s code (status %s) to the %s key, not the server sentence', (code, status, key) => {
    expect(
      describeError(new HttpError('English server detail', status, code), t, 'fallback')
    ).toBe(key);
  });

  it('lets a service failure or rate limit win over a code carried by the same error', () => {
    expect(
      describeError(new ServerError('boom', 500, 'invitee_not_found'), t, 'fallback')
    ).toBe('errors.serviceUnavailable');
    expect(
      describeError(
        new RateLimitError('slow down', undefined, 'photo_too_large'),
        t,
        'fallback'
      )
    ).toBe('errors.tooManyAttempts');
  });

  it.each(['something_else', 'constructor'])(
    'returns the fallback, not the English server message, for a 4xx whose code (%s) is not a known refusal',
    (code) => {
      expect(describeError(new HttpError('Conflict', 409, code), t, 'fallback')).toBe('fallback');
    }
  );

  it('returns the fallback for a 4xx with no code, whatever English detail it carries', () => {
    expect(describeError(new ForbiddenError('Email not verified'), t, 'fallback')).toBe(
      'fallback'
    );
    expect(describeError(new UnauthorizedError('Invalid credentials'), t, 'fallback')).toBe(
      'fallback'
    );
    expect(describeError(new HttpError('Conflict', 409), t, 'fallback')).toBe('fallback');
    expect(describeError(new HttpError('Project not found', 404), t, 'fallback')).toBe('fallback');
  });

  it('uses the error message for a plain Error', () => {
    expect(describeError(new Error('Something broke'), t, 'fallback')).toBe('Something broke');
  });

  it('returns the fallback for a plain Error with an empty message', () => {
    expect(describeError(new Error(''), t, 'fallback')).toBe('fallback');
  });

  it('returns the fallback for a non-Error value', () => {
    expect(describeError('a string was thrown', t, 'fallback')).toBe('fallback');
    expect(describeError(undefined, t, 'fallback')).toBe('fallback');
    expect(describeError({ message: 'not an Error instance' }, t, 'fallback')).toBe('fallback');
  });
});
