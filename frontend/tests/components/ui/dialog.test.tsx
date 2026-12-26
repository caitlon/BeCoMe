import { describe, it, expect, vi } from 'vitest';
import { useEffect, useRef, useState, type ComponentProps } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import i18n from '@/i18n';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet';

function renderDialog() {
  return render(
    <I18nextProvider i18n={i18n}>
      <Dialog open>
        <DialogContent>
          <DialogTitle>Title</DialogTitle>
          <DialogDescription>Description</DialogDescription>
        </DialogContent>
      </Dialog>
    </I18nextProvider>,
  );
}

describe('DialogContent close button', () => {
  it('is named "Close" in English', () => {
    renderDialog();

    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
  });

  it('is named "Zavřít" in Czech', async () => {
    await i18n.changeLanguage('cs');
    try {
      const { unmount } = renderDialog();

      expect(screen.getByRole('button', { name: 'Zavřít' })).toBeInTheDocument();

      // Unmount before reverting the language so the change below does not
      // re-render this already-asserted dialog outside act().
      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });
});

interface PageProps {
  /** How the dialog is opened: by a plain button, or by a row of a dropdown menu. */
  readonly from?: 'button' | 'menu';
  /** Sends focus to another button as the dialog closes, as a page change does. */
  readonly movesFocusOnClose?: boolean;
  readonly onCloseAutoFocus?: ComponentProps<typeof DialogContent>['onCloseAutoFocus'];
}

/** A page with one controlled dialog that has no trigger of its own, as every dialog here. */
function Page({ from = 'button', movesFocusOnClose, onCloseAutoFocus }: PageProps) {
  const [open, setOpen] = useState(false);
  const [opener, setOpener] = useState<'present' | 'removed' | 'disabled'>('present');
  const elsewhereRef = useRef<HTMLButtonElement>(null);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open) wasOpenRef.current = true;
    else if (wasOpenRef.current && movesFocusOnClose) elsewhereRef.current?.focus();
  }, [open, movesFocusOnClose]);

  return (
    <I18nextProvider i18n={i18n}>
      <main id="main-content" tabIndex={-1}>
        {from === 'menu' ? (
          <DropdownMenu>
            <DropdownMenuTrigger>opener</DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onSelect={() => setOpen(true)}>row</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : (
          opener !== 'removed' && (
            <button
              type="button"
              disabled={opener === 'disabled'}
              onClick={(event) => {
                event.stopPropagation();
                setOpen(true);
              }}
              onKeyDown={(event) => event.key === 'o' && setOpen(true)}
            >
              opener
            </button>
          )
        )}
        <button type="button" ref={elsewhereRef}>elsewhere</button>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent onCloseAutoFocus={onCloseAutoFocus}>
            <DialogTitle>Title</DialogTitle>
            <DialogDescription>Description</DialogDescription>
            <button type="button" onClick={() => setOpener('removed')}>remove the opener</button>
            <button type="button" onClick={() => setOpener('disabled')}>disable the opener</button>
          </DialogContent>
        </Dialog>
      </main>
    </I18nextProvider>
  );
}

/** Presses the opener by keyboard and waits for the dialog. */
async function openByKeyboard(user: ReturnType<typeof userEvent.setup>) {
  screen.getByRole('button', { name: 'opener' }).focus();
  await user.keyboard('{Enter}');
  await screen.findByRole('dialog');
}

/** Closes the dialog with Escape and waits until it has left the page. */
async function escape(user: ReturnType<typeof userEvent.setup>) {
  await user.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
}

describe('DialogContent focus after closing', () => {
  it('goes back to the button that opened it', async () => {
    const user = userEvent.setup();
    render(<Page />);
    await openByKeyboard(user);

    await escape(user);

    await waitFor(() => expect(screen.getByRole('button', { name: 'opener' })).toHaveFocus());
  });

  it('goes back to a button that took no focus when it was clicked, as in Safari', async () => {
    const user = userEvent.setup();
    render(<Page />);
    const opener = screen.getByRole('button', { name: 'opener' });
    // Safari hands the focus of such a click to the nearest ancestor that can take it.
    opener.addEventListener('mousedown', (event) => {
      event.preventDefault();
      screen.getByRole('main').focus();
    });
    await user.click(opener);
    await screen.findByRole('dialog');

    await escape(user);

    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('goes back without scrolling, and not to a control pressed earlier', async () => {
    const user = userEvent.setup();
    render(<Page />);
    const opener = screen.getByRole('button', { name: 'opener' });
    await user.click(screen.getByRole('button', { name: 'elsewhere' }));
    opener.focus();
    await user.keyboard('o');
    await screen.findByRole('dialog');
    const focus = vi.spyOn(opener, 'focus');

    await escape(user);

    await waitFor(() => expect(opener).toHaveFocus());
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
  });

  it('goes back to the menu trigger when a menu row opened it', async () => {
    const user = userEvent.setup();
    render(<Page from="menu" />);
    const trigger = screen.getByRole('button', { name: 'opener' });
    trigger.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'row' })).toHaveFocus());
    await user.keyboard('{Enter}');
    await screen.findByRole('dialog');

    await escape(user);

    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it.each([
    ['removed from the page', 'remove the opener'],
    ['disabled', 'disable the opener'],
  ])('goes to the main content when the opener was %s', async (_case, action) => {
    const user = userEvent.setup();
    render(<Page />);
    await openByKeyboard(user);
    await user.click(screen.getByRole('button', { name: action }));

    await escape(user);

    await waitFor(() => expect(screen.getByRole('main')).toHaveFocus());
  });

  it('stays where the page moved it', async () => {
    const user = userEvent.setup();
    render(<Page movesFocusOnClose />);
    await openByKeyboard(user);

    await escape(user);
    // The dialog hands focus back a tick after it unmounts.
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.getByRole('button', { name: 'elsewhere' })).toHaveFocus();
  });

  it('is left to a caller that prevents the default', async () => {
    const user = userEvent.setup();
    render(<Page onCloseAutoFocus={(event) => event.preventDefault()} />);
    await openByKeyboard(user);

    await escape(user);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.body).toHaveFocus();
  });
});

describe('SheetContent focus after closing', () => {
  it('goes to the main content when nothing opened it', async () => {
    const user = userEvent.setup();
    function SheetPage() {
      const [open, setOpen] = useState(true);
      return (
        <main id="main-content" tabIndex={-1}>
          <Sheet open={open} onOpenChange={setOpen}>
            <SheetContent>
              <SheetTitle>Title</SheetTitle>
              <SheetDescription>Description</SheetDescription>
            </SheetContent>
          </Sheet>
        </main>
      );
    }
    render(<SheetPage />);

    await escape(user);

    await waitFor(() => expect(screen.getByRole('main')).toHaveFocus());
  });
});
