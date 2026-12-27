import '@/i18n/english/all';
import { describe, it, expect } from 'vitest';
import { useState } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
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

/** A page with one controlled question that has no trigger of its own, as every one here. */
function Page() {
  const [open, setOpen] = useState(false);

  return (
    <I18nextProvider i18n={i18n}>
      <button type="button" onClick={() => setOpen(true)}>opener</button>
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogTitle>Title</AlertDialogTitle>
          <AlertDialogDescription>Description</AlertDialogDescription>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
        </AlertDialogContent>
      </AlertDialog>
    </I18nextProvider>
  );
}

/** Presses the opener by keyboard and waits for the question. */
async function openByKeyboard(user: ReturnType<typeof userEvent.setup>) {
  screen.getByRole('button', { name: 'opener' }).focus();
  await user.keyboard('{Enter}');
  await screen.findByRole('alertdialog');
}

describe('AlertDialogContent', () => {
  it.each([
    ['Escape', async (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      'the cross',
      async (user: ReturnType<typeof userEvent.setup>) => {
        screen.getByRole('button', { name: 'Close' }).focus();
        await user.keyboard('{Enter}');
      },
    ],
    // The focus is on Cancel from the opening.
    ['Cancel', async (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Enter}')],
  ])('gives the focus back to the opener after %s', async (_way, close) => {
    const user = userEvent.setup();
    render(<Page />);
    await openByKeyboard(user);

    await close(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('button', { name: 'opener' })).toHaveFocus());
  });

  it('stays open after a press outside it', async () => {
    const user = userEvent.setup();
    render(<Page />);
    await openByKeyboard(user);
    // Radix starts to listen for presses outside a tick after the opening.
    await new Promise((resolve) => setTimeout(resolve, 0));
    const overlay = document.querySelector('[data-state="open"].inset-0') as HTMLElement;

    await user.click(overlay);

    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
  });
});
