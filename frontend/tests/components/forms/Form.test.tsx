import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useForm } from 'react-hook-form';
import { useTranslation } from 'react-i18next';
import { render } from '@tests/utils';
import { deferred } from '@tests/support/deferred';
import { Form, FormField, FormProblem, SubmitButton, useRefusal } from '@/components/forms';
import { Toaster } from '@/components/ui/toaster';
import { useSubmitOnce } from '@/hooks/use-submit-once';
import { useToast } from '@/hooks/use-toast';
import i18n from '@/i18n';
import { describeError } from '@/lib/errorMessages';
import {
  CSRF_INVALID_CODE,
  ForbiddenError,
  HttpError,
  NetworkError,
  RateLimitError,
  ServerError,
  TurnstileUnfinishedError,
  TURNSTILE_REFUSED_CODE,
  UnauthorizedError,
} from '@/lib/errors';

interface Values {
  name: string;
  city: string;
}

interface HarnessProps {
  readonly send?: (values: Values) => Promise<void>;
  /** The message of a server's error that the handler puts at the name field. */
  readonly serverError?: string;
  readonly untilSubmit?: boolean;
  /** A link that the described answer carries. */
  readonly link?: string;
}

function Harness({ send = async () => {}, serverError, untilSubmit, link }: HarnessProps) {
  const { t: tCommon } = useTranslation();
  const refusal = useRefusal((error) => (
    <>
      {describeError(error, tCommon, 'Could not save.')}
      {link && <a href="/again">{link}</a>}
    </>
  ));
  const [instance, setInstance] = useState(0);
  const { register, handleSubmit, setError, reset, formState } = useForm<Values>({
    mode: 'onTouched',
    shouldFocusError: false,
    defaultValues: { name: '', city: '' },
  });
  const { isLoading, run } = useSubmitOnce(async (values: Values) => {
    if (serverError !== undefined) {
      setError('name', { type: 'server', message: serverError });
      return;
    }
    try {
      await send(values);
    } catch (error) {
      refusal.refuse(error, { untilSubmit });
    }
  });
  const submit = handleSubmit(run);

  return (
    <>
      <button type="button" onClick={() => setInstance((count) => count + 1)}>
        remount
      </button>
      <button type="button" onClick={() => reset()}>
        reset
      </button>
      <button type="button" onClick={() => refusal.refuse(new ServerError())}>
        refuse
      </button>
      <Form key={instance} state={formState} refusal={refusal} onSubmit={submit}>
        <FormField
          label="Name"
          aria-describedby="name-hint"
          error={formState.errors.name}
          {...register('name', {
            required: 'Name is required',
            pattern: { value: /^\D*$/, message: 'Name cannot hold digits' },
          })}
        />
        <p id="name-hint">As on your card.</p>
        <FormField
          label="City"
          error={formState.errors.city}
          {...register('city', { required: 'City is required' })}
        />
        <FormProblem />
        <SubmitButton isLoading={isLoading}>Send</SubmitButton>
      </Form>
    </>
  );
}

const name = () => screen.getByLabelText('Name');
const city = () => screen.getByLabelText('City');
const send = () => screen.getByRole('button', { name: 'Send' });
const alerts = () => screen.queryAllByRole('alert');
const strip = (count: number) =>
  count === 1
    ? "This form can't be sent yet. Check the field marked above."
    : `This form can't be sent yet. Check the ${count} fields marked above.`;

/** Every element put on the page as an alert from now on, gone again or not. */
function recordAlerts() {
  const inserted: (string | null)[] = [];
  new MutationObserver((records) =>
    records.forEach((record) =>
      record.addedNodes.forEach((node) => {
        if (node instanceof Element && node.matches('[role="alert"]')) inserted.push(node.textContent);
      })
    )
  ).observe(document.body, { childList: true, subtree: true });
  return inserted;
}

/** Enter in the first wrong field, which has the focus, so that its error speaks. */
async function pressEnterInTheEmptyName(user: ReturnType<typeof userEvent.setup>) {
  await user.click(name());
  await user.keyboard('{Enter}');
  await screen.findByRole('alert');
}

async function fillAndSend(user: ReturnType<typeof userEvent.setup>) {
  await user.type(name(), 'Ada');
  await user.type(city(), 'Prague');
  await user.click(send());
}

describe('Form: a submit that the rules stop', () => {
  it('turns the browser check off, so that the messages are ours', () => {
    render(<Harness />);

    expect(send().closest('form')).toHaveAttribute('novalidate');
  });

  it('says nothing: the errors and the strip are silent, and the first wrong field takes the focus', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    send().focus();
    await user.keyboard('{Enter}');

    await waitFor(() => expect(name()).toHaveFocus());
    expect(screen.getByText('Name is required')).toBeInTheDocument();
    expect(screen.getByText('City is required')).toBeInTheDocument();
    expect(screen.getByText(strip(2))).toBeInTheDocument();
    expect(alerts()).toHaveLength(0);
  });

  it('has the error to read by the time the focus arrives, ahead of the hint of the field', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    let heard: string[] = [];
    name().addEventListener('focus', () => {
      heard = (name().getAttribute('aria-describedby') ?? '')
        .split(' ')
        .map((id) => document.getElementById(id)?.textContent ?? '');
    });

    send().focus();
    await user.keyboard('{Enter}');

    await waitFor(() => expect(name()).toHaveFocus());
    expect(heard).toEqual(['Name is required', 'As on your card.']);
  });

  it('speaks through the error when the first wrong field has the focus already, and again on a second press', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(name());

    await user.keyboard('{Enter}');

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Name is required'));
    const first = screen.getByRole('alert');
    expect(name()).toHaveFocus();

    await user.keyboard('{Enter}');

    await waitFor(() => expect(screen.getByRole('alert')).not.toBe(first));
    expect(screen.getByRole('alert')).toHaveTextContent('Name is required');
    expect(alerts()).toHaveLength(1);
  });

  it('says nothing on a later press made from the button', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await pressEnterInTheEmptyName(user);
    const inserted = recordAlerts();

    await user.click(send());

    await waitFor(() => expect(name()).toHaveFocus());
    expect(inserted).toEqual([]);
    expect(alerts()).toHaveLength(0);
  });

  it('says nothing on a press after a reset, the field it spoke for forgotten', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await pressEnterInTheEmptyName(user);
    await user.click(screen.getByRole('button', { name: 'reset' }));
    await waitFor(() => expect(screen.queryByText('Name is required')).not.toBeInTheDocument());
    const inserted = recordAlerts();

    await user.click(send());

    await waitFor(() => expect(name()).toHaveFocus());
    expect(inserted).toEqual([]);
    expect(alerts()).toHaveLength(0);
  });

  it('shows no strip for an error that comes up after a submit has gone through', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await fillAndSend(user);

    await user.clear(city());
    await user.tab();

    expect(await screen.findByText('City is required')).toBeInTheDocument();
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
  });

  it('counts the fields that are left, and drops the strip with the last error', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(send());
    await screen.findByText(strip(2));

    await user.type(name(), 'Ada');

    expect(await screen.findByText(strip(1))).toBeInTheDocument();

    await user.type(city(), 'Prague');

    await waitFor(() => expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument());
  });

  it('moves no focus when a field breaks again after the repair', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(send());
    await screen.findByText(strip(2));
    await user.type(name(), 'Ada');
    await user.type(city(), 'Prague');
    await waitFor(() => expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument());

    await user.clear(city());
    await user.tab();

    await screen.findByText(strip(1));
    expect(send()).toHaveFocus();
  });
});

// react-hook-form counts a submit only once its handler has finished, so what broke while the request
// ran looks like what stopped it.
describe('Form: a field that breaks while the request is out', () => {
  it.each([
    ['that goes through', null],
    ['that is refused', new ServerError()],
  ] as const)('is left where it is by a send %s', async (_case, refusal) => {
    const user = userEvent.setup();
    const answer = deferred<void>();
    render(<Harness send={() => answer.promise} />);
    await fillAndSend(user);
    await user.clear(city());
    await user.click(name());
    await screen.findByText('City is required');
    const inserted = recordAlerts();

    await act(async () => (refusal ? answer.reject(refusal) : answer.resolve()));

    expect(name()).toHaveFocus();
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
    expect(inserted.filter((text) => text === 'City is required')).toEqual([]);
  });

  it('stops the next press all the same', async () => {
    const user = userEvent.setup();
    const answer = deferred<void>();
    const sent = vi.fn(() => answer.promise);
    render(<Harness send={sent} />);
    await fillAndSend(user);
    await user.clear(city());
    await user.click(name());
    await act(async () => answer.resolve());

    await user.click(send());

    await waitFor(() => expect(city()).toHaveFocus());
    expect(screen.getByText(strip(1))).toBeInTheDocument();
    expect(sent).toHaveBeenCalledOnce();
  });
});

describe('Form: an error on leaving a field', () => {
  it('is an alert', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(name());
    await user.tab();

    expect(await screen.findByRole('alert')).toHaveTextContent('Name is required');
  });

  it('is a new alert when the field has another thing wrong with it', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(name());
    await user.tab();
    const first = (await screen.findByText('Name is required')).closest('p');
    expect(first).toHaveAttribute('role', 'alert');

    await user.type(name(), '1');

    const second = (await screen.findByText('Name cannot hold digits')).closest('p');
    expect(second).toHaveAttribute('role', 'alert');
    expect(second).not.toBe(first);
  });
});

describe('Form: a form that is mounted anew', () => {
  it('says nothing of the errors it already has, and leaves the focus alone', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(send());
    await screen.findByText(strip(2));

    await user.click(screen.getByRole('button', { name: 'remount' }));

    expect(screen.getByRole('button', { name: 'remount' })).toHaveFocus();
    expect(screen.getByText('Name is required')).toBeInTheDocument();
    expect(screen.getByText(strip(2))).toBeInTheDocument();
    expect(alerts()).toHaveLength(0);
  });

  it("says nothing of a server's error it already has", async () => {
    const user = userEvent.setup();
    render(<Harness serverError="That name is taken." />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.click(screen.getByRole('button', { name: 'remount' }));

    expect(screen.getByText('That name is taken.')).toBeInTheDocument();
    expect(alerts()).toHaveLength(0);
  });

  it('says nothing of an answer it already holds', async () => {
    const user = userEvent.setup();
    render(<Harness send={() => Promise.reject(new ServerError())} />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.click(screen.getByRole('button', { name: 'remount' }));

    expect(screen.getByText(/service is temporarily unavailable/i)).toBeInTheDocument();
    expect(alerts()).toHaveLength(0);
  });
});

describe('Form: a server error at a field', () => {
  it('is told by its own alert, with no strip and no moved focus', async () => {
    const user = userEvent.setup();
    render(<Harness serverError="That name is taken." />);

    await fillAndSend(user);

    expect(await screen.findByRole('alert')).toHaveTextContent('That name is taken.');
    expect(alerts()).toHaveLength(1);
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
    expect(name()).toHaveAttribute('aria-invalid', 'true');
    expect(send()).toHaveFocus();
  });

  it('brings no strip when another field breaks while it stands', async () => {
    const user = userEvent.setup();
    render(<Harness serverError="That name is taken." />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.clear(city());
    await user.tab();

    // Two fields are marked now, and a count of one would be wrong.
    expect(await screen.findByText('City is required')).toBeInTheDocument();
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
  });
});

describe('Form: the answer of the server', () => {
  const stays = [
    ['an outage', new ServerError(), /service is temporarily unavailable/i],
    ['a lost connection', new NetworkError(), /service is temporarily unavailable/i],
    ['a rate limit', new RateLimitError(), /too many attempts/i],
    ['a refused bot check', new ForbiddenError('no', TURNSTILE_REFUSED_CODE), /confirm you are human/i],
    ['a check that is late', new TurnstileUnfinishedError('late'), /has not finished yet/i],
    ['a session that changed', new ForbiddenError('no', CSRF_INVALID_CODE), /session has changed/i],
  ] as const;
  const goes = [
    ['wrong credentials', new UnauthorizedError('no', 'invalid_credentials'), /incorrect email or password/i],
    ['a refused value', new HttpError('no', 422), /could not save/i],
  ] as const;

  it('stands in an alert above the button, with the focus left where it was', async () => {
    const user = userEvent.setup();
    render(<Harness send={() => Promise.reject(new ServerError())} />);

    await fillAndSend(user);

    expect(await screen.findByRole('alert')).toHaveTextContent(/service is temporarily unavailable/i);
    expect(send()).toHaveFocus();
  });

  it.each(stays)('about %s stays while the person types', async (_case, error, text) => {
    const user = userEvent.setup();
    render(<Harness send={() => Promise.reject(error)} />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.type(name(), 'x');

    expect(screen.getByRole('alert')).toHaveTextContent(text);
  });

  it.each(goes)('about %s goes with the next change', async (_case, error, text) => {
    const user = userEvent.setup();
    render(<Harness send={() => Promise.reject(error)} />);
    await fillAndSend(user);
    expect(await screen.findByRole('alert')).toHaveTextContent(text);

    await user.type(name(), 'x');

    expect(alerts()).toHaveLength(0);
  });

  it('goes with the next submit, before the next answer is there', async () => {
    const user = userEvent.setup();
    const answer = vi
      .fn<(values: Values) => Promise<void>>()
      .mockRejectedValueOnce(new ServerError())
      .mockImplementationOnce(() => new Promise(() => {}));
    render(<Harness send={answer} />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.click(send());

    await waitFor(() => expect(answer).toHaveBeenCalledTimes(2));
    expect(alerts()).toHaveLength(0);
  });

  it('keeps an answer about what was typed, a link and all, when told to until the next submit', async () => {
    const user = userEvent.setup();
    render(
      <Harness send={() => Promise.reject(new HttpError('no', 400))} untilSubmit link="Ask for a new link" />
    );
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.type(name(), 'x');

    expect(screen.getByRole('alert')).toContainElement(screen.getByRole('link', { name: 'Ask for a new link' }));
  });

  it('follows a switch of the language', async () => {
    const user = userEvent.setup();
    render(<Harness send={() => Promise.reject(new ServerError())} />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent('Služba je dočasně nedostupná.');
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('gives the strip of a stopped submit way to the answer as another element', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(send());
    const stopped = (await screen.findByText(strip(2))).parentElement;

    await user.click(screen.getByRole('button', { name: 'refuse' }));

    const answer = await screen.findByRole('alert');
    expect(answer).toHaveTextContent(/service is temporarily unavailable/i);
    expect(answer).not.toBe(stopped);
    expect(stopped).not.toBeInTheDocument();
  });

  it('says nothing of a failed bot check, which the widget tells itself', async () => {
    const user = userEvent.setup();
    const answer = vi.fn(() => Promise.reject(new TurnstileUnfinishedError('failed')));
    render(<Harness send={answer} />);

    await fillAndSend(user);
    await waitFor(() => expect(answer).toHaveBeenCalled());
    await act(async () => {});

    expect(alerts()).toHaveLength(0);
  });
});

describe('Form: an answer that comes after the form has gone', () => {
  // The toasts are held outside React, so one would still be open in the next test.
  afterEach(() => {
    const { result } = renderHook(() => useToast());
    act(() => result.current.dismiss());
  });

  it.each([
    ['an outage', new ServerError(), /service is temporarily unavailable/i],
    ['a failed bot check whose widget is gone', new TurnstileUnfinishedError('failed'), /confirm you are human/i],
  ] as const)('tells %s in a destructive toast', async (_case, error, text) => {
    const user = userEvent.setup();
    let fail: (reason: unknown) => void = () => {};
    const answer = () => new Promise<void>((_resolve, reject) => (fail = reject));
    const { rerender } = render(
      <>
        <Toaster />
        <Harness send={answer} link="Ask for a new link" />
      </>
    );
    await fillAndSend(user);

    rerender(<Toaster />);
    await act(async () => fail(error));

    const toast = screen.getByRole('listitem');
    expect(toast).toHaveTextContent(text);
    expect(toast).toHaveClass('destructive');
    expect(toast).toContainElement(screen.getByRole('link', { name: 'Ask for a new link' }));
  });

  it('keeps the answer of a form that is there in its strip alone, under StrictMode too', async () => {
    const user = userEvent.setup();
    render(
      <>
        <Toaster />
        <Harness send={() => Promise.reject(new ServerError())} />
      </>,
      { reactStrictMode: true }
    );

    await fillAndSend(user);

    expect(await screen.findByRole('alert')).toHaveTextContent(/service is temporarily unavailable/i);
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument();
  });
});
