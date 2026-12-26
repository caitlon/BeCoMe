import { describe, it, expect } from 'vitest';
import { useState } from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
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
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet';
import { Toast, ToastClose, ToastProvider, ToastTitle, ToastViewport } from '@/components/ui/toast';
import { Toaster } from '@/components/ui/toaster';
import { toast } from '@/hooks/use-toast';
import { isReloadHeld } from '@/lib/reload-hold';

function renderToast() {
  return render(
    <I18nextProvider i18n={i18n}>
      <ToastProvider>
        <Toast open>
          <ToastTitle>Saved</ToastTitle>
          <ToastClose />
        </Toast>
        <ToastViewport />
      </ToastProvider>
    </I18nextProvider>,
  );
}

describe('Toast accessible names', () => {
  it('names the close button and the region in English', () => {
    renderToast();

    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Notifications (F8)' })).toBeInTheDocument();
  });

  it('names the close button and the region in Czech', async () => {
    await i18n.changeLanguage('cs');
    try {
      const { unmount } = renderToast();

      expect(screen.getByRole('button', { name: 'Zavřít' })).toBeInTheDocument();
      expect(screen.getByRole('region', { name: 'Oznámení (F8)' })).toBeInTheDocument();

      // Unmount before reverting the language so the change below does not
      // re-render this already-asserted toast outside act().
      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });
});

const MODALS = {
  Dialog: (open: boolean, onOpenChange: (open: boolean) => void) => (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>Title</DialogTitle>
        <DialogDescription>Description</DialogDescription>
      </DialogContent>
    </Dialog>
  ),
  AlertDialog: (open: boolean, onOpenChange: (open: boolean) => void) => (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogTitle>Title</AlertDialogTitle>
        <AlertDialogDescription>Description</AlertDialogDescription>
        <AlertDialogCancel>Cancel</AlertDialogCancel>
      </AlertDialogContent>
    </AlertDialog>
  ),
  Sheet: (open: boolean, onOpenChange: (open: boolean) => void) => (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent>
        <SheetTitle>Title</SheetTitle>
        <SheetDescription>Description</SheetDescription>
      </SheetContent>
    </Sheet>
  ),
};

/** A page whose modal layer and toast appear one after the other, at the press of a button each. */
function Page({ modal }: { readonly modal: (typeof MODALS)[keyof typeof MODALS] }) {
  const [modalOpen, setModalOpen] = useState(false);
  const [toastOpen, setToastOpen] = useState(false);

  return (
    <I18nextProvider i18n={i18n}>
      <button type="button" onClick={() => setModalOpen(true)}>show modal</button>
      <button type="button" onClick={() => setToastOpen(true)}>show toast</button>
      {modal(modalOpen, setModalOpen)}
      <ToastProvider>
        <Toast open={toastOpen} onOpenChange={setToastOpen} duration={Infinity}>
          <ToastTitle>Saved</ToastTitle>
          <ToastClose />
        </Toast>
        <ToastViewport />
      </ToastProvider>
    </I18nextProvider>
  );
}

/**
 * Puts the toast and the modal layer on screen in the given order. The second button is
 * clicked past the pointer check, which a modal layer on screen would fail.
 */
async function show(modal: keyof typeof MODALS, first: 'toast' | 'modal') {
  const user = userEvent.setup();
  render(<Page modal={MODALS[modal]} />);
  const order = first === 'toast' ? ['show toast', 'show modal'] : ['show modal', 'show toast'];
  for (const name of order) {
    act(() => screen.getByText(name).click());
    // Radix starts to listen for presses outside a tick after a layer mounts.
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
  }
  return user;
}

const modalLayer = () => document.querySelector<HTMLElement>('[role="dialog"], [role="alertdialog"]');

describe('Toast over a modal layer', () => {
  it.each(
    (Object.keys(MODALS) as (keyof typeof MODALS)[]).flatMap((modal) =>
      (['toast', 'modal'] as const).map((first) => [modal, first] as const),
    ),
  )('is closed by its cross and leaves the %s open, the %s shown first', async (modal, first) => {
    const user = await show(modal, first);
    expect(screen.getByText('Saved')).toBeInTheDocument();

    await user.click(document.querySelector('[toast-close]') as HTMLElement);

    await waitFor(() => expect(screen.queryByText('Saved')).not.toBeInTheDocument());
    expect(modalLayer()).toBeInTheDocument();
    expect(modalLayer()).toContainElement(document.activeElement as HTMLElement);
  });

  it('does not keep a press beside it from closing a dialog', async () => {
    const user = await show('Dialog', 'toast');

    await user.click(document.querySelector('[data-state="open"].inset-0') as HTMLElement);

    await waitFor(() => expect(modalLayer()).not.toBeInTheDocument());
    expect(screen.getByText('Saved')).toBeInTheDocument();
  });
});

describe('Toaster', () => {
  it.each([
    ['destructive', true],
    ['default', false],
  ] as const)('with a %s message on screen, holds a reload of the app: %s', (variant, held) => {
    render(<Toaster />);

    let message!: ReturnType<typeof toast>;
    act(() => {
      message = toast({ title: 'Message', variant });
    });
    expect(screen.getByText('Message')).toBeInTheDocument();
    expect(isReloadHeld()).toBe(held);

    act(() => message.dismiss());
    expect(isReloadHeld()).toBe(false);
  });
});
