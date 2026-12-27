import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useRef, useState } from 'react';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { deferred } from '@tests/support/deferred';
import { render } from '@tests/utils';
import i18n from '@/i18n';
import { HttpError, ServerError } from '@/lib/errors';
import { listenToTheFocus } from '@tests/support/focus';
import { CreateProjectModal, DESCRIPTION_MAX_LENGTH } from '@/components/modals/CreateProjectModal';

// Mock api
const mockCreateProject = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    createProject: (data: unknown) => mockCreateProject(data),
  },
}));

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

describe('CreateProjectModal', () => {
  const defaultProps = {
    open: true,
    onOpenChange: vi.fn(),
    onSuccess: vi.fn(),
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getNameInput = () => screen.getByPlaceholderText('Enter project name');
  const getUnitInput = () => screen.getByPlaceholderText(/e\.g\., CZK/i);
  const getSubmitButton = () => screen.getByRole('button', { name: 'Create Project' });

  it('renders form fields when open', () => {
    render(<CreateProjectModal {...defaultProps} />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(getNameInput()).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Min')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Max')).toBeInTheDocument();
  });

  it('shows a hint that an empty unit makes an agreement project', () => {
    render(<CreateProjectModal {...defaultProps} />);

    const hint = screen.getByText(/leave the unit empty on a 0 to 100 scale/i);
    expect(hint).toBeInTheDocument();
    expect(getUnitInput()).toHaveAccessibleDescription(/leave the unit empty on a 0 to 100 scale/i);
  });

  it('has default scale values', () => {
    render(<CreateProjectModal {...defaultProps} />);

    const minInput = screen.getByPlaceholderText('Min') as HTMLInputElement;
    const maxInput = screen.getByPlaceholderText('Max') as HTMLInputElement;

    expect(minInput.value).toBe('0');
    expect(maxInput.value).toBe('100');
  });

  it('shows validation error when name is empty', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/name is required/i)).toBeInTheDocument();
    });
  });

  it('treats a name of only spaces as missing and does not call the API', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), '   ');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/name is required/i)).toBeInTheDocument();
    });
    expect(mockCreateProject).not.toHaveBeenCalled();
  });

  // An empty unit on a 0-100 scale is what makes a project a Likert agreement project,
  // so the form must let it through and send the empty string as it is.
  it('creates a project with an empty unit and shows no unit error', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockResolvedValueOnce({ id: '1', name: 'Agreement' });
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'Agreement');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Agreement',
          scale_min: 0,
          scale_max: 100,
          scale_unit: '',
        })
      );
    });
    expect(screen.queryByText(/unit is required/i)).not.toBeInTheDocument();
  });

  it('shows validation error when max is not greater than min', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'Test Project');

    const minInput = screen.getByPlaceholderText('Min');
    const maxInput = screen.getByPlaceholderText('Max');

    await user.clear(minInput);
    await user.type(minInput, '100');
    await user.clear(maxInput);
    await user.type(maxInput, '50');
    await user.type(getUnitInput(), '%');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/max.*greater.*min/i)).toBeInTheDocument();
    });
  });

  it('sends fractional bounds', async () => {
    mockCreateProject.mockResolvedValueOnce({ id: 'new-project' });
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'Fractional');
    await user.clear(screen.getByPlaceholderText('Min'));
    await user.type(screen.getByPlaceholderText('Min'), '0.25');
    await user.clear(screen.getByPlaceholderText('Max'));
    await user.type(screen.getByPlaceholderText('Max'), '1.5');
    await user.click(getSubmitButton());

    await waitFor(() =>
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({ scale_min: 0.25, scale_max: 1.5 })
      )
    );
  });

  it('sends bounds typed with a decimal comma', async () => {
    mockCreateProject.mockResolvedValueOnce({ id: 'new-project' });
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);
    const minimum = screen.getByRole('textbox', { name: 'Minimum' });
    const maximum = screen.getByRole('textbox', { name: 'Maximum' });

    await user.type(getNameInput(), 'Comma');
    await user.clear(minimum);
    await user.type(minimum, '-2,5');
    await user.clear(maximum);
    await user.type(maximum, '7,5');
    await user.click(getSubmitButton());

    await waitFor(() =>
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({ scale_min: -2.5, scale_max: 7.5 })
      )
    );
  });

  it.each([
    ['1,000', 'A comma can stand for thousands or for decimals. Write 1234 or 1.234.'],
    ['abc', 'This is not a number. Enter one such as 12.5.'],
    ['-', 'This is not a number. Enter one such as 12.5.'],
  ])('says at Maximum what is wrong with "%s" and creates nothing', async (typed, expected) => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);
    const maximum = screen.getByRole('textbox', { name: 'Maximum' });

    await user.type(getNameInput(), 'New Project');
    await user.clear(maximum);
    await user.type(maximum, typed);
    await user.click(getSubmitButton());

    await waitFor(() => expect(maximum).toHaveAccessibleDescription(expected));
    expect(maximum).toHaveValue(typed);
    expect(screen.getByRole('textbox', { name: 'Minimum' })).toHaveAttribute('aria-invalid', 'false');
    expect(mockCreateProject).not.toHaveBeenCalled();
  });

  // A minus is not on the decimal keypad of an iPhone.
  it('asks for no keypad of its own at either bound', () => {
    render(<CreateProjectModal {...defaultProps} />);

    for (const name of ['Minimum', 'Maximum']) {
      expect(screen.getByRole('textbox', { name })).not.toHaveAttribute('inputmode');
    }
  });

  it('drops the message under Maximum once Minimum is corrected', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);
    const minInput = screen.getByPlaceholderText('Min');

    // The empty name takes the focus, so Maximum is never visited.
    await user.clear(minInput);
    await user.type(minInput, '200');
    await user.click(getSubmitButton());
    expect(await screen.findByText(/max.*greater.*min/i)).toBeInTheDocument();

    await user.clear(minInput);
    await user.type(minInput, '0');
    await waitFor(() => expect(screen.queryByText(/max.*greater.*min/i)).not.toBeInTheDocument());
  });

  it('checks Maximum on an edit of Minimum only after Maximum was visited', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);
    const minInput = screen.getByPlaceholderText('Min');

    await user.type(getNameInput(), 'Test Project');
    await user.clear(minInput);
    await user.type(minInput, '200');
    await act(async () => {});
    expect(screen.queryByText(/max.*greater.*min/i)).not.toBeInTheDocument();

    await user.click(screen.getByPlaceholderText('Max'));
    await user.tab();
    expect(await screen.findByText(/max.*greater.*min/i)).toBeInTheDocument();

    await user.clear(minInput);
    await user.type(minInput, '0');
    await waitFor(() => expect(screen.queryByText(/max.*greater.*min/i)).not.toBeInTheDocument());
  });

  it('marks the invalid scale field and describes it by its error', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);
    const maxInput = screen.getByRole('textbox', { name: 'Maximum' });
    expect(maxInput).toHaveAttribute('aria-invalid', 'false');
    expect(maxInput).not.toHaveAttribute('aria-describedby');

    await user.type(getNameInput(), 'Test Project');
    await user.clear(maxInput);
    await user.type(maxInput, '-1');
    await user.click(getSubmitButton());

    await waitFor(() => expect(maxInput).toHaveAccessibleDescription(/max.*greater.*min/i));
    expect(maxInput).toHaveAttribute('aria-invalid', 'true');
    expect(maxInput).toHaveClass('border-destructive');
    expect(screen.getByRole('textbox', { name: 'Minimum' })).toHaveAttribute('aria-invalid', 'false');
  });

  it('describes a too long unit by its error first and its hint second', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.click(getUnitInput());
    await user.paste('a'.repeat(51));
    await user.tab();

    await waitFor(() =>
      expect(getUnitInput()).toHaveAccessibleDescription(
        /^unit must be at most 50 characters leave the unit empty/i
      )
    );
  });

  it('shows each scale caption right after its field, hidden from a screen reader', () => {
    render(<CreateProjectModal {...defaultProps} />);

    for (const caption of ['Minimum', 'Maximum', 'Unit']) {
      const shown = screen.getByLabelText(caption).nextElementSibling;
      expect(shown).toHaveTextContent(caption);
      expect(shown).toHaveAttribute('aria-hidden', 'true');
    }
  });

  // zod's own length text is English whatever the interface language, so a rule
  // without a message of its own shows it in the Czech interface too.
  it.each([
    ['en', 'name', 256, 'Name must be at most 255 characters'],
    ['cs', 'name', 256, 'Název může mít maximálně 255 znaků'],
    ['en', 'description', DESCRIPTION_MAX_LENGTH + 1, 'Description must be at most 2000 characters'],
    ['cs', 'description', DESCRIPTION_MAX_LENGTH + 1, 'Popis může mít maximálně 2000 znaků'],
    ['en', 'unit', 51, 'Unit must be at most 50 characters'],
    ['cs', 'unit', 51, 'Jednotka může mít maximálně 50 znaků'],
  ])(
    'shows the translated message in %s for the %s over the length limit',
    async (language, field, length, expected) => {
      const user = userEvent.setup();
      render(<CreateProjectModal {...defaultProps} />);
      const inputs: Record<string, HTMLElement> = {
        name: getNameInput(),
        description: screen.getByPlaceholderText('Describe your project...'),
        unit: getUnitInput(),
      };
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      try {
        await user.click(inputs[field]);
        await user.paste('a'.repeat(length));
        await user.tab();

        expect(await screen.findByText(expected)).toBeInTheDocument();
        expect(screen.queryByText(/too big|expected string/i)).not.toBeInTheDocument();
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    }
  );

  it.each([
    ['en', 'Minimum', 'Enter a number'],
    ['cs', 'Minimum', 'Zadejte číslo'],
    ['en', 'Maximum', 'Enter a number'],
    ['cs', 'Maximum', 'Zadejte číslo'],
  ])(
    'asks in %s for a number when the %s is cleared and creates nothing',
    async (language, field, expected) => {
      const user = userEvent.setup();
      render(<CreateProjectModal {...defaultProps} />);
      const inputs: Record<string, HTMLElement> = {
        Minimum: screen.getByRole('textbox', { name: 'Minimum' }),
        Maximum: screen.getByRole('textbox', { name: 'Maximum' }),
      };
      const nameInput = getNameInput();
      const submitButton = getSubmitButton();
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      try {
        await user.type(nameInput, 'New Project');
        // A negative minimum lets a cleared maximum read as 0 pass the max > min rule.
        if (field === 'Maximum') {
          await user.clear(inputs.Minimum);
          await user.type(inputs.Minimum, '-10');
        }
        await user.clear(inputs[field]);
        await user.click(submitButton);

        await waitFor(() => expect(inputs[field]).toHaveAccessibleDescription(expected));
        // A press is answered by the focus: the field is read with its error.
        expect(inputs[field]).toHaveFocus();
        expect(mockCreateProject).not.toHaveBeenCalled();
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    }
  );

  it.each([
    ['en', 'Maximum', '10000000000000000', 'Minimum', 'Enter a number between -10¹⁵ and 10¹⁵'],
    ['cs', 'Maximum', '10000000000000000', 'Minimum', 'Zadejte číslo od -10¹⁵ do 10¹⁵'],
    ['en', 'Minimum', '-10000000000000000', 'Maximum', 'Enter a number between -10¹⁵ and 10¹⁵'],
    ['cs', 'Minimum', '-10000000000000000', 'Maximum', 'Zadejte číslo od -10¹⁵ do 10¹⁵'],
  ])(
    'says in %s that the %s of %s is out of range and creates nothing',
    async (language, field, value, otherField, expected) => {
      const user = userEvent.setup();
      render(<CreateProjectModal {...defaultProps} />);
      const input = screen.getByRole('textbox', { name: field });
      const otherInput = screen.getByRole('textbox', { name: otherField });
      const nameInput = getNameInput();
      const submitButton = getSubmitButton();
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      try {
        await user.type(nameInput, 'New Project');
        await user.clear(input);
        await user.type(input, value);
        await user.click(submitButton);

        await waitFor(() => expect(input).toHaveAccessibleDescription(expected));
        expect(input).toHaveFocus();
        expect(input).toHaveAttribute('aria-invalid', 'true');
        expect(otherInput).toHaveAttribute('aria-invalid', 'false');
        expect(mockCreateProject).not.toHaveBeenCalled();
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    }
  );

  it('sends bounds of exactly -1e15 and 1e15', async () => {
    mockCreateProject.mockResolvedValueOnce({ id: 'new-project' });
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'Widest');
    await user.clear(screen.getByPlaceholderText('Min'));
    await user.type(screen.getByPlaceholderText('Min'), '-1000000000000000');
    await user.clear(screen.getByPlaceholderText('Max'));
    await user.type(screen.getByPlaceholderText('Max'), '1000000000000000');
    await user.click(getSubmitButton());

    await waitFor(() =>
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({ scale_min: -1e15, scale_max: 1e15 })
      )
    );
  });

  it.each([
    ['Maximum', '-10', '0', -10, 0],
    ['Minimum', '0', '100', 0, 100],
  ])(
    'accepts a typed 0 as the %s',
    async (_field, min, max, scaleMin, scaleMax) => {
      const user = userEvent.setup();
      mockCreateProject.mockResolvedValueOnce({ id: '1', name: 'Test' });
      render(<CreateProjectModal {...defaultProps} />);
      const minInput = screen.getByRole('textbox', { name: 'Minimum' });
      const maxInput = screen.getByRole('textbox', { name: 'Maximum' });

      await user.type(getNameInput(), 'New Project');
      await user.clear(minInput);
      await user.type(minInput, min);
      await user.clear(maxInput);
      await user.type(maxInput, max);
      await user.click(getSubmitButton());

      await waitFor(() => {
        expect(mockCreateProject).toHaveBeenCalledWith(
          expect.objectContaining({ scale_min: scaleMin, scale_max: scaleMax })
        );
      });
    }
  );

  it('calls api.createProject on valid submission', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockResolvedValueOnce({ id: '1', name: 'Test' });

    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'New Project');
    await user.type(getUnitInput(), '%');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'New Project',
          scale_min: 0,
          scale_max: 100,
          scale_unit: '%',
        })
      );
    });
  });

  it('accepts a description of exactly the maximum length', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockResolvedValueOnce({ id: '1', name: 'Test' });

    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'New Project');
    await user.type(getUnitInput(), '%');
    await user.click(screen.getByPlaceholderText('Describe your project...'));
    await user.paste('a'.repeat(DESCRIPTION_MAX_LENGTH));
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockCreateProject).toHaveBeenCalledWith(
        expect.objectContaining({ description: 'a'.repeat(DESCRIPTION_MAX_LENGTH) })
      );
    });
    expect(screen.queryByText(/at most/i)).not.toBeInTheDocument();
  });

  it('shows loading state during submission', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockImplementation(() => new Promise(() => {}));

    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'New Project');
    await user.type(getUnitInput(), '%');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/creating/i)).toBeInTheDocument();
    });
  });

  it('stays open while the project is sent, and keeps what was typed after a refusal', async () => {
    const creation = deferred<void>();
    mockCreateProject.mockReturnValueOnce(creation.promise);
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'Slow project');
    await user.click(getSubmitButton());
    await waitFor(() => expect(mockCreateProject).toHaveBeenCalledTimes(1));

    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(defaultProps.onOpenChange).not.toHaveBeenCalled();

    await act(async () => creation.reject(new Error('boom')));
    expect(getNameInput()).toHaveValue('Slow project');
    expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
    await user.keyboard('{Escape}');
    expect(defaultProps.onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('ignores a re-entrant submit from a double-click (calls the API only once)', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockImplementation(() => new Promise(() => {}));

    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'New Project');
    await user.type(getUnitInput(), '%');

    const button = getSubmitButton();
    // Two synchronous submits, mirroring a rapid double-click: the isLoading
    // state update from the first submit has not re-rendered (and disabled
    // the button) by the time the second submit event fires.
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => {
      expect(mockCreateProject).toHaveBeenCalledTimes(1);
    });
  });

  it('calls onSuccess and onOpenChange on successful creation', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockResolvedValueOnce({ id: '1' });

    render(<CreateProjectModal {...defaultProps} />);

    await user.type(getNameInput(), 'New Project');
    await user.type(getUnitInput(), '%');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(defaultProps.onSuccess).toHaveBeenCalled();
      expect(defaultProps.onOpenChange).toHaveBeenCalledWith(false);
    });
  });

  it('cancel button closes modal', async () => {
    const user = userEvent.setup();
    render(<CreateProjectModal {...defaultProps} />);

    await user.click(screen.getByRole('button', { name: /cancel/i }));

    expect(defaultProps.onOpenChange).toHaveBeenCalledWith(false);
  });
});

describe('CreateProjectModal - focusAfter', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCreateProject.mockResolvedValue({});
  });

  const Harness = () => {
    const [open, setOpen] = useState(false);
    const elsewhere = useRef<HTMLButtonElement>(null);
    return (
      <>
        <button onClick={() => setOpen(true)}>Opener</button>
        <button ref={elsewhere}>Elsewhere</button>
        <CreateProjectModal
          open={open}
          onOpenChange={setOpen}
          onSuccess={() => {}}
          focusAfter={() => elsewhere.current}
        />
      </>
    );
  };

  it('takes the focus there after a success, and not after the next cancel', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const opener = screen.getByRole('button', { name: 'Opener' });

    await user.click(opener);
    await user.type(screen.getByLabelText(/project name/i), 'My Project');
    await user.click(screen.getByRole('button', { name: 'Create Project' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus());

    await user.click(opener);
    await screen.findByRole('dialog');
    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });
});

describe('CreateProjectModal - a project sent wrongly', () => {
  const onOpenChange = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getName = () => screen.getByPlaceholderText('Enter project name');
  const getCreate = () => screen.getByRole('button', { name: 'Create Project' });
  const renderOpen = () =>
    render(<CreateProjectModal open onOpenChange={onOpenChange} onSuccess={vi.fn()} />);

  function Opener() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open the dialog
        </button>
        <CreateProjectModal open={open} onOpenChange={setOpen} onSuccess={vi.fn()} />
      </>
    );
  }

  it('requires the name and both ends of the scale, and says what the star means', () => {
    renderOpen();

    expect(getName()).toBeRequired();
    expect(screen.getByRole('textbox', { name: 'Minimum' })).toBeRequired();
    expect(screen.getByRole('textbox', { name: 'Maximum' })).toBeRequired();
    expect(screen.getByLabelText('Description')).not.toBeRequired();
    expect(screen.getByLabelText('Unit')).not.toBeRequired();
    expect(screen.getByText('Fields marked * are required.')).toBeInTheDocument();
    const starred = screen.getAllByText(/ \*$/).map((node) => node.textContent);
    expect(starred).toEqual(['Project Name *', 'Minimum *', 'Maximum *']);
  });

  it('shows the missing name on a press of the empty form and keeps the focus in the dialog', async () => {
    const user = userEvent.setup();
    renderOpen();
    const heard = listenToTheFocus();

    await user.click(getCreate());

    await waitFor(() => expect(getName()).toHaveFocus());
    expect(heard[heard.length - 1]).toBe('Name is required');
    expect(
      screen.getByText("This form can't be sent yet. Check the field marked above.")
    ).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockCreateProject).not.toHaveBeenCalled();
  });

  it('counts a cleared end of the scale with the missing name, each error with its icon', async () => {
    const user = userEvent.setup();
    renderOpen();
    const minimum = screen.getByRole('textbox', { name: 'Minimum' });
    await user.clear(minimum);

    await user.click(getCreate());

    expect(
      await screen.findByText("This form can't be sent yet. Check the 2 fields marked above.")
    ).toBeInTheDocument();
    const message = document.getElementById(minimum.getAttribute('aria-describedby')!)!;
    expect(message).toHaveTextContent('Enter a number');
    expect(message.querySelector('svg')).toBeInTheDocument();
    // The field has an icon of its own at its end.
    expect(minimum).toHaveClass('pr-10');
    expect(minimum.parentElement?.querySelector(':scope > span > svg')).toBeInTheDocument();
  });

  it.each([
    ['an error with words of its own', new Error('boom'), 'boom'],
    ['a refusal of the API', new HttpError('boom', 400), 'Failed to create project'],
  ])('says %s above the buttons, without a toast', async (_case, error, text) => {
    const user = userEvent.setup();
    mockCreateProject.mockRejectedValueOnce(error);
    renderOpen();
    await user.type(getName(), 'New Project');

    await user.click(getCreate());

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(text);
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement);
    // Right above the row that holds both buttons.
    expect(alert.nextElementSibling).toContainElement(getCreate());
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('drops a refusal once the name is changed, and keeps an outage', async () => {
    const user = userEvent.setup();
    mockCreateProject
      .mockRejectedValueOnce(new HttpError('boom', 409))
      .mockRejectedValueOnce(new ServerError());
    renderOpen();
    await user.type(getName(), 'New Project');

    await user.click(getCreate());
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await user.type(getName(), 'a');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(getCreate());
    const outage = await screen.findByRole('alert');
    await user.type(getName(), 'a');
    expect(outage).toBeInTheDocument();
  });

  // Browser Back takes the page and its dialog away with the request still out.
  it('tells a refusal that comes after the dialog has gone in a toast', async () => {
    const user = userEvent.setup();
    const creation = deferred<never>();
    mockCreateProject.mockReturnValueOnce(creation.promise);
    const { unmount } = renderOpen();
    await user.type(getName(), 'New Project');
    await user.click(getCreate());

    unmount();
    await act(async () => creation.reject(new HttpError('boom', 400)));

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      description: 'Failed to create project',
      variant: 'destructive',
    });
  });

  it.each([
    ['Escape', (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      'Cancel',
      (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Cancel' })),
    ],
    [
      'the cross',
      (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Close' })),
    ],
  ])('opens without the old refusal after it was closed by %s', async (_case, close) => {
    const user = userEvent.setup();
    mockCreateProject.mockRejectedValueOnce(new ServerError());
    render(<Opener />);
    await user.click(screen.getByRole('button', { name: 'Open the dialog' }));
    await user.type(getName(), 'New Project');
    await user.click(getCreate());
    expect(await screen.findByRole('alert')).toBeInTheDocument();

    await close(user);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Open the dialog' }));

    expect(getName()).toHaveValue('New Project');
    expect(screen.queryByText(/temporarily unavailable/i)).not.toBeInTheDocument();
  });

  it('opens after a stopped submit with what was typed, and without its errors', async () => {
    const user = userEvent.setup();
    render(<Opener />);
    await user.click(screen.getByRole('button', { name: 'Open the dialog' }));
    await user.type(screen.getByLabelText('Description'), 'Typed');
    await user.click(getCreate());
    expect(await screen.findByText(/can't be sent yet/)).toBeInTheDocument();

    await user.keyboard('{Escape}');
    await user.click(await screen.findByRole('button', { name: 'Open the dialog' }));

    expect(screen.getByLabelText('Description')).toHaveValue('Typed');
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
    expect(getName()).toHaveAttribute('aria-invalid', 'false');
  });
});
