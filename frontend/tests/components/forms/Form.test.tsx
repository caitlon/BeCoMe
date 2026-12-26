import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useForm } from 'react-hook-form';
import { render } from '@tests/utils';
import { Form, FormField, FormProblem, useRefusal } from '@/components/forms';
import {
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
  readonly say?: string;
  readonly onChange?: () => void;
}

function Harness({ send = async () => {}, serverError, say, onChange }: HarnessProps) {
  const refusal = useRefusal();
  const [instance, setInstance] = useState(0);
  const {
    register,
    handleSubmit,
    setError,
    formState,
  } = useForm<Values>({
    mode: 'onTouched',
    shouldFocusError: false,
    defaultValues: { name: '', city: '' },
  });
  const submit = handleSubmit(async (values) => {
    if (serverError !== undefined) {
      setError('name', { type: 'server', message: serverError });
      return;
    }
    if (say !== undefined) {
      refusal.say(<a href="/again">{say}</a>);
      return;
    }
    try {
      await send(values);
    } catch (error) {
      refusal.refuse(error, 'Could not save.');
    }
  });

  return (
    <>
      <button type="button" onClick={() => setInstance((count) => count + 1)}>
        remount
      </button>
      <Form key={instance} state={formState} refusal={refusal} onSubmit={submit} onChange={onChange}>
        <FormField
          label="Name"
          aria-describedby="name-hint"
          error={formState.errors.name}
          {...register('name', { required: 'Name is required' })}
        />
        <p id="name-hint">As on your card.</p>
        <FormField
          label="City"
          error={formState.errors.city}
          {...register('city', { required: 'City is required' })}
        />
        <FormProblem />
        <button type="submit">Send</button>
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

describe('Form: an error on leaving a field', () => {
  it('is an alert', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(name());
    await user.tab();

    expect(await screen.findByRole('alert')).toHaveTextContent('Name is required');
  });
});

describe('Form: a form that is mounted anew', () => {
  it('says nothing of the errors it already has', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(send());
    await screen.findByText(strip(2));

    await user.click(screen.getByRole('button', { name: 'remount' }));

    expect(screen.getByText('Name is required')).toBeInTheDocument();
    expect(screen.getByText(strip(2))).toBeInTheDocument();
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
});

describe('Form: the answer of the server', () => {
  const stays = [
    ['an outage', new ServerError(), /service is temporarily unavailable/i],
    ['a lost connection', new NetworkError(), /service is temporarily unavailable/i],
    ['a rate limit', new RateLimitError(), /too many attempts/i],
    ['a refused bot check', new ForbiddenError('no', TURNSTILE_REFUSED_CODE), /confirm you are human/i],
    ['a check that is late', new TurnstileUnfinishedError('late'), /has not finished yet/i],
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

  it('keeps a ready message, a link and all, until the next submit', async () => {
    const user = userEvent.setup();
    render(<Harness say="Ask for a new link" />);
    await fillAndSend(user);
    await screen.findByRole('alert');

    await user.type(name(), 'x');

    expect(screen.getByRole('alert')).toContainElement(screen.getByRole('link', { name: 'Ask for a new link' }));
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

  it('passes each change on to the form of the caller', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await user.type(name(), 'Ada');

    expect(onChange).toHaveBeenCalledTimes(3);
  });
});
