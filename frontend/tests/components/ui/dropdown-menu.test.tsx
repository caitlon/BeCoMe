import { afterEach, describe, it, expect, vi } from 'vitest';
import { useState, type ComponentProps } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import i18n from '@/i18n';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

interface MenuProps {
  readonly content?: ComponentProps<typeof DropdownMenuContent>;
  readonly row?: ComponentProps<typeof DropdownMenuItem>;
}

/** A menu of one row. */
function Menu({ content, row }: MenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger>opener</DropdownMenuTrigger>
      <DropdownMenuContent {...content}>
        <DropdownMenuItem {...row}>row</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** A menu whose row opens a dialog of the given kind. */
function MenuWithDialog({ kind }: { readonly kind: 'dialog' | 'alertdialog' }) {
  const [open, setOpen] = useState(false);

  return (
    <I18nextProvider i18n={i18n}>
      <Menu row={{ onSelect: () => setOpen(true) }} />
      {kind === 'dialog' ? (
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent>
            <DialogTitle>Title</DialogTitle>
            <DialogDescription>Description</DialogDescription>
            <button type="button">control</button>
          </DialogContent>
        </Dialog>
      ) : (
        <AlertDialog open={open} onOpenChange={setOpen}>
          <AlertDialogContent>
            <AlertDialogTitle>Title</AlertDialogTitle>
            <AlertDialogDescription>Description</AlertDialogDescription>
            <AlertDialogCancel>control</AlertDialogCancel>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </I18nextProvider>
  );
}

/** Opens the menu by keyboard, which puts the focus on its row. */
async function openMenu(user: ReturnType<typeof userEvent.setup>) {
  const trigger = screen.getByRole('button', { name: 'opener' });
  trigger.focus();
  await user.keyboard('{Enter}');
  const row = await screen.findByRole('menuitem', { name: 'row' });
  await waitFor(() => expect(row).toHaveFocus());
  return { trigger, row, menu: screen.getByRole('menu') };
}

/**
 * Brings the pointer onto the row and off it. The move comes first, as in a browser: until the
 * pointer moves, Radix takes the person to be on the keyboard and keeps the focus on a row.
 */
function pointerPasses(row: HTMLElement, pointerType: 'mouse' | 'touch') {
  fireEvent.pointerMove(row, { pointerType });
  fireEvent.pointerLeave(row, { pointerType });
}

/**
 * Gives the menu a closing animation, which happy-dom has none of, so that it stays mounted. Radix
 * keeps the style object of the menu that appeared and reads the name from it later, so the name is
 * worked out at each read, as in a browser.
 */
function holdTheClosingMenu() {
  const real = window.getComputedStyle.bind(window);
  vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) => {
    const style = real(element, pseudo);
    if (element.getAttribute('role') !== 'menu') return style;
    return new Proxy(style, {
      get: (target, key) => {
        if (key !== 'animationName') return Reflect.get(target, key);
        return element.getAttribute('data-state') === 'closed' ? 'exit' : 'enter';
      },
    });
  });
}

/** A menu that has closed hands the focus on a tick after it unmounts. */
const afterTheMenuHasClosed = () => new Promise((resolve) => setTimeout(resolve, 0));

afterEach(() => {
  vi.restoreAllMocks();
});

describe('DropdownMenuItem as the pointer leaves it', () => {
  it('gives the focus to the menu without scrolling it', async () => {
    const user = userEvent.setup();
    render(<Menu />);
    const { row, menu } = await openMenu(user);
    const focus = vi.spyOn(menu, 'focus');

    pointerPasses(row, 'mouse');

    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    expect(menu).toHaveFocus();
    expect(row).not.toHaveAttribute('data-highlighted');
  });

  it('leaves the focus alone for a finger', async () => {
    const user = userEvent.setup();
    render(<Menu />);
    const { row, menu } = await openMenu(user);
    const focus = vi.spyOn(menu, 'focus');

    pointerPasses(row, 'touch');

    expect(focus).not.toHaveBeenCalled();
    expect(row).toHaveFocus();
  });

  it('still calls the handler of the caller', async () => {
    const user = userEvent.setup();
    const onPointerLeave = vi.fn();
    render(<Menu row={{ onPointerLeave }} />);
    const { row, menu } = await openMenu(user);

    pointerPasses(row, 'mouse');

    expect(onPointerLeave).toHaveBeenCalledTimes(1);
    expect(menu).toHaveFocus();
  });

  it('keeps the focus when the caller prevents the default', async () => {
    const user = userEvent.setup();
    render(<Menu row={{ onPointerLeave: (event) => event.preventDefault() }} />);
    const { row } = await openMenu(user);

    pointerPasses(row, 'mouse');

    expect(row).toHaveFocus();
  });

  it('takes no focus from a dialog while the menu is still closing', async () => {
    const user = userEvent.setup();
    holdTheClosingMenu();
    render(<MenuWithDialog kind="dialog" />);
    const { row, menu } = await openMenu(user);
    const focus = vi.spyOn(menu, 'focus');
    await user.keyboard('{Enter}');
    await screen.findByRole('dialog');
    expect(menu).toBeInTheDocument();
    expect(menu).toHaveAttribute('data-state', 'closed');

    pointerPasses(row, 'mouse');

    expect(focus).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'control' })).toHaveFocus();
  });
});

describe('DropdownMenuContent focus after closing', () => {
  it('goes back to the trigger', async () => {
    const user = userEvent.setup();
    render(<Menu />);
    const { trigger } = await openMenu(user);

    await user.keyboard('{Escape}');

    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it('is left to a caller that prevents the default', async () => {
    const user = userEvent.setup();
    const onCloseAutoFocus = vi.fn((event: Event) => event.preventDefault());
    render(<Menu content={{ onCloseAutoFocus }} />);
    const { trigger } = await openMenu(user);

    await user.keyboard('{Escape}');
    await afterTheMenuHasClosed();

    expect(onCloseAutoFocus).toHaveBeenCalledTimes(1);
    expect(trigger).not.toHaveFocus();
  });

  it.each(['dialog', 'alertdialog'] as const)('is not taken from the %s that a row opened', async (kind) => {
    const user = userEvent.setup();
    render(<MenuWithDialog kind={kind} />);
    const { trigger } = await openMenu(user);
    const focus = vi.spyOn(trigger, 'focus');

    await user.keyboard('{Enter}');
    await screen.findByRole(kind);
    await afterTheMenuHasClosed();

    expect(focus).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'control' })).toHaveFocus();
  });

  it('goes back to the trigger of a menu inside a dialog', async () => {
    const user = userEvent.setup();
    render(
      <I18nextProvider i18n={i18n}>
        <Dialog open>
          <DialogContent>
            <DialogTitle>Title</DialogTitle>
            <DialogDescription>Description</DialogDescription>
            <Menu />
          </DialogContent>
        </Dialog>
      </I18nextProvider>,
    );
    const { trigger } = await openMenu(user);

    await user.keyboard('{Escape}');

    await waitFor(() => expect(trigger).toHaveFocus());
  });
});
