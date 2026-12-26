import { describe, it, expect, vi, afterEach } from 'vitest';
import { createRef, useState } from 'react';
import { fireEvent, render, screen } from '@tests/utils';
import userEvent from '@testing-library/user-event';
import i18n from '@/i18n';
import { AssistantComposer, MAX_QUESTION_LENGTH } from '@/components/assistant/AssistantComposer';
import '@/components/assistant/i18n';

// The Czech texts hold the assistant's only in a build that has it.
vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

function setup(overrides: Partial<React.ComponentProps<typeof AssistantComposer>> = {}) {
  const props = {
    value: '',
    onChange: vi.fn(),
    onSend: vi.fn(),
    onCancel: vi.fn(),
    isPending: false,
    ...overrides,
  };
  render(<AssistantComposer {...props} />);
  return props;
}

const box = () => screen.getByRole('textbox', { name: 'Your question' });
const send = () => screen.getByRole('button', { name: 'Send' });
const TOO_LONG = 'This question is too long. Shorten it to 4000 characters or fewer to send it.';

/** The composer with a draft of its own, for the tests that change the text. */
function Harness({ initial, onSend = vi.fn() }: { readonly initial: string; readonly onSend?: () => void }) {
  const [value, setValue] = useState(initial);
  return <AssistantComposer value={value} onChange={setValue} onSend={onSend} onCancel={vi.fn()} isPending={false} />;
}

describe('AssistantComposer', () => {
  afterEach(async () => {
    vi.restoreAllMocks();
    await i18n.changeLanguage('en');
  });

  describe('keyboard', () => {
    it('sends on Enter', async () => {
      const props = setup({ value: 'hello' });

      await userEvent.type(box(), '{Enter}');

      expect(props.onSend).toHaveBeenCalledTimes(1);
    });

    it('keeps Shift+Enter as a newline and does not send', async () => {
      const props = setup({ value: 'hello' });
      box().focus();

      await userEvent.keyboard('{Shift>}{Enter}{/Shift}');

      expect(props.onSend).not.toHaveBeenCalled();
      expect(props.onChange).toHaveBeenCalledWith('hello\n');
    });

    it('does nothing for the Enter Safari reports after the composition ended (keyCode 229)', () => {
      const props = setup({ value: 'hello' });

      const notPrevented = fireEvent.keyDown(box(), { key: 'Enter', keyCode: 229 });

      expect(notPrevented).toBe(true);
      expect(props.onSend).not.toHaveBeenCalled();
    });

    it('sends one request for two Enters in a row', async () => {
      const onSend = vi.fn();
      function Harness() {
        const [value, setValue] = useState('hello');
        return (
          <AssistantComposer
            value={value}
            onChange={setValue}
            onSend={() => {
              onSend();
              setValue('');
            }}
            onCancel={vi.fn()}
            isPending={false}
          />
        );
      }
      render(<Harness />);
      box().focus();

      await userEvent.keyboard('{Enter}{Enter}');

      expect(onSend).toHaveBeenCalledTimes(1);
    });

    it('does nothing for an Enter that confirms an IME candidate', () => {
      const props = setup({ value: 'hello' });

      const notPrevented = fireEvent.keyDown(box(), { key: 'Enter', isComposing: true });

      expect(notPrevented).toBe(true);
      expect(props.onSend).not.toHaveBeenCalled();
    });

    it('does not send an empty or whitespace-only draft on Enter, and adds no newline', () => {
      const props = setup({ value: '  \n ' });

      const notPrevented = fireEvent.keyDown(box(), { key: 'Enter' });

      expect(props.onSend).not.toHaveBeenCalled();
      expect(notPrevented).toBe(false);
    });

    it('does not send on Enter while a turn is pending', () => {
      const props = setup({ value: 'next question', isPending: true });

      fireEvent.keyDown(box(), { key: 'Enter' });

      expect(props.onSend).not.toHaveBeenCalled();
    });

    it('ignores other keys', async () => {
      const props = setup({ value: 'hello' });

      await userEvent.type(box(), 'a');

      expect(props.onSend).not.toHaveBeenCalled();
    });
  });

  describe('send button', () => {
    // A `disabled` button drops the focus in a browser, so it is marked and does nothing instead.
    it.each([['empty', ''], ['whitespace-only', '   \n']])(
      'is marked unavailable for an %s draft and stays focusable',
      async (_name, value) => {
        const props = setup({ value });

        expect(send()).toHaveAttribute('aria-disabled', 'true');
        expect(send()).not.toBeDisabled();
        fireEvent.click(send());

        expect(props.onSend).not.toHaveBeenCalled();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      }
    );

    it('ignores the pointer and looks faded while the draft is empty', () => {
      setup({ value: '' });

      expect(send()).toHaveClass('aria-disabled:pointer-events-none', 'aria-disabled:opacity-50');
    });

    it('is not marked unavailable for a draft it can send', () => {
      setup({ value: 'hello' });

      expect(send()).not.toHaveAttribute('aria-disabled');
    });

    it('sends the draft on click', async () => {
      const props = setup({ value: 'hello' });

      await userEvent.click(screen.getByRole('button', { name: 'Send' }));

      expect(props.onSend).toHaveBeenCalledTimes(1);
    });
  });

  describe('while a turn is pending', () => {
    it('shows Stop in place of Send, and Stop cancels', async () => {
      const props = setup({ value: '', isPending: true });

      expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Stop' }));

      expect(props.onCancel).toHaveBeenCalledTimes(1);
      expect(props.onSend).not.toHaveBeenCalled();
    });

    it('keeps the box enabled so the next question can be typed', async () => {
      const props = setup({ isPending: true });

      expect(box()).toBeEnabled();
      await userEvent.type(box(), 'x');

      expect(props.onChange).toHaveBeenCalledWith('x');
    });
  });

  describe('a question over the limit', () => {
    const atLimit = 'a'.repeat(4000);
    const over = 'a'.repeat(4001);

    it('keeps the whole text, as the box does not cut it', () => {
      const long = 'a'.repeat(4500);
      setup({ value: long });

      expect(MAX_QUESTION_LENGTH).toBe(4000);
      expect(box()).not.toHaveAttribute('maxlength');
      expect(box()).toHaveValue(long);
    });

    it('says nothing at the limit', () => {
      setup({ value: atLimit });

      expect(box()).not.toHaveAttribute('aria-invalid');
      expect(box()).not.toHaveAttribute('aria-describedby');
      expect(box()).not.toHaveClass('border-destructive');
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('4000 / 4000')).not.toHaveClass('text-destructive');
      expect(send()).not.toHaveAttribute('aria-disabled');
    });

    it('marks the box, explains why and colours the counter', () => {
      setup({ value: over });

      expect(box()).toHaveAttribute('aria-invalid', 'true');
      expect(box()).toHaveClass('border-destructive');
      expect(box()).toHaveAccessibleDescription(TOO_LONG);
      expect(screen.getByRole('alert')).toHaveTextContent(TOO_LONG);
      expect(screen.getByRole('alert').querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
      expect(screen.getByText('4001 / 4000')).toHaveClass('text-destructive');
      expect(send()).toHaveAttribute('aria-disabled', 'true');
      expect(send()).not.toBeDisabled();
      expect(send()).toHaveAccessibleDescription(TOO_LONG);
    });

    it('keeps the changing number out of every live region', () => {
      setup({ value: over });

      expect(screen.getByText('4001 / 4000').closest('[role="alert"], [role="status"], [aria-live]')).toBeNull();
    });

    // A click on the button must arrive, so it can say the message again.
    it('leaves the button open to the pointer', () => {
      setup({ value: over });

      expect(send()).not.toHaveClass('aria-disabled:pointer-events-none');
    });

    it('announces once while the text stays over the limit', async () => {
      render(<Harness initial={over} />);
      const announced = screen.getByRole('alert');

      await userEvent.type(box(), 'bc');

      expect(screen.getByRole('alert')).toBe(announced);
    });

    it.each([
      ['Enter', () => fireEvent.keyDown(box(), { key: 'Enter' })],
      ['the button', () => fireEvent.click(send())],
    ])('sends nothing on %s and announces the message again', (_name, press) => {
      const props = setup({ value: over });
      const first = screen.getByRole('alert');

      press();
      const second = screen.getByRole('alert');
      press();

      expect(props.onSend).not.toHaveBeenCalled();
      expect(second).not.toBe(first);
      expect(screen.getByRole('alert')).not.toBe(second);
      expect(box()).toHaveAccessibleDescription(TOO_LONG);
    });

    it('announces on Enter while a turn is pending too', () => {
      setup({ value: over, isPending: true });
      const first = screen.getByRole('alert');

      fireEvent.keyDown(box(), { key: 'Enter' });

      expect(screen.getByRole('alert')).not.toBe(first);
    });

    it('takes the message away once the text is short enough, and sends it', async () => {
      const onSend = vi.fn();
      render(<Harness initial={over} onSend={onSend} />);

      await userEvent.type(box(), '{Backspace}');

      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(box()).not.toHaveAttribute('aria-invalid');
      expect(box()).not.toHaveAttribute('aria-describedby');
      await userEvent.click(send());
      expect(onSend).toHaveBeenCalledTimes(1);
    });

    // The API counts code points of what it receives, and the hook sends the draft trimmed.
    it.each([
      ['4000 characters of two UTF-16 units each', '\u{1F600}'.repeat(4000)],
      ['4000 characters and white space around them', ` \n${atLimit} \n`],
    ])('sends %s, which the API accepts', (_name, value) => {
      const props = setup({ value });

      fireEvent.keyDown(box(), { key: 'Enter' });

      expect(props.onSend).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('4000 / 4000')).toBeInTheDocument();
    });

    it('holds back 4001 characters of two UTF-16 units each, which the API refuses', () => {
      const props = setup({ value: '\u{1F600}'.repeat(4001) });

      fireEvent.keyDown(box(), { key: 'Enter' });

      expect(props.onSend).not.toHaveBeenCalled();
      expect(screen.getByText('4001 / 4000')).toBeInTheDocument();
    });

    it('says it in Czech too', async () => {
      await i18n.changeLanguage('cs');
      setup({ value: over });

      expect(screen.getByRole('alert')).toHaveTextContent(
        'Otázka je příliš dlouhá. Zkraťte ji nejvýše na 4000 znaků, pak ji půjde odeslat.'
      );
    });
  });

  describe('box', () => {
    it('has a name of its own and keeps the placeholder', () => {
      setup();

      expect(box()).toHaveAttribute('placeholder', 'Ask a question…');
    });

    it('grows to the height of its text and scrolls past six lines', () => {
      // No border: the two heights are equal, as they are when happy-dom reports none.
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(96);
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(96);
      vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(96);
      const { rerender } = render(
        <AssistantComposer value="a" onChange={vi.fn()} onSend={vi.fn()} onCancel={vi.fn()} isPending={false} />
      );
      expect(box().style.height).toBe('96px');

      vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(200);
      rerender(
        <AssistantComposer value={'a\n'.repeat(10)} onChange={vi.fn()} onSend={vi.fn()} onCancel={vi.fn()} isPending={false} />
      );

      expect(box().style.height).toBe('200px');
      expect(box()).toHaveClass('max-h-[8.5rem]', 'overflow-y-auto');
    });

    it('adds the border to the height of its text, as the box is border-box', () => {
      vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(96);
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(98);
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(96);

      render(
        <AssistantComposer value="a" onChange={vi.fn()} onSend={vi.fn()} onCancel={vi.fn()} isPending={false} />
      );

      expect(box().style.height).toBe('98px');
    });

    it('hands the ref to a callback ref as well', () => {
      const refCallback = vi.fn();
      setup({ textareaRef: refCallback });

      expect(refCallback).toHaveBeenCalledWith(box());
    });

    it('counts the characters against the limit', () => {
      setup({ value: 'hello' });

      expect(screen.getByText('5 / 4000')).toBeInTheDocument();
    });

    it('shows the keyboard hint', () => {
      setup();

      expect(screen.getByText('Enter to send · Shift+Enter for a new line')).toBeInTheDocument();
    });

    it('hands its element to the ref it is given', () => {
      const textareaRef = createRef<HTMLTextAreaElement>();
      setup({ textareaRef });

      expect(textareaRef.current).toBe(box());
    });

    it('speaks Czech when the language is Czech', async () => {
      await i18n.changeLanguage('cs');
      setup({ isPending: true });

      expect(screen.getByRole('textbox', { name: 'Vaše otázka' })).toHaveAttribute('placeholder', 'Napište otázku…');
      expect(screen.getByRole('button', { name: 'Zastavit' })).toBeInTheDocument();
    });
  });
});
