import type { ReactElement, RefCallback } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen } from '@tests/utils';
import {
  AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet';
import {
  Toast, ToastAction, ToastClose, ToastDescription, ToastProvider, ToastTitle, ToastViewport,
} from '@/components/ui/toast';

/** Refs by wrapper name; a case passes only the one it checks. */
type Refs = Record<string, RefCallback<HTMLElement>>;

const dialog = (refs: Refs, open = true) => (
  <Dialog open={open}>
    <DialogContent ref={refs.DialogContent}>
      <DialogTitle ref={refs.DialogTitle}>Title</DialogTitle>
      <DialogDescription ref={refs.DialogDescription}>Description</DialogDescription>
    </DialogContent>
  </Dialog>
);

const alertDialog = (refs: Refs, open = true) => (
  <AlertDialog open={open}>
    <AlertDialogContent ref={refs.AlertDialogContent}>
      <AlertDialogTitle ref={refs.AlertDialogTitle}>Title</AlertDialogTitle>
      <AlertDialogDescription ref={refs.AlertDialogDescription}>Description</AlertDialogDescription>
    </AlertDialogContent>
  </AlertDialog>
);

const menu = (refs: Refs) => (
  <DropdownMenu open>
    <DropdownMenuTrigger>Open</DropdownMenuTrigger>
    <DropdownMenuContent ref={refs.DropdownMenuContent}>
      <DropdownMenuItem ref={refs.DropdownMenuItem}>Item</DropdownMenuItem>
      <DropdownMenuSeparator ref={refs.DropdownMenuSeparator} />
    </DropdownMenuContent>
  </DropdownMenu>
);

const select = (refs: Refs) => (
  <Select open value="apple">
    <SelectTrigger ref={refs.SelectTrigger}>
      <SelectValue />
    </SelectTrigger>
    <SelectContent ref={refs.SelectContent}>
      <SelectItem ref={refs.SelectItem} value="apple">Apple</SelectItem>
    </SelectContent>
  </Select>
);

const sheet = (refs: Refs, open = true) => (
  <Sheet open={open}>
    <SheetContent ref={refs.SheetContent}>
      <SheetTitle ref={refs.SheetTitle}>Title</SheetTitle>
      <SheetDescription ref={refs.SheetDescription}>Description</SheetDescription>
    </SheetContent>
  </Sheet>
);

const toast = (refs: Refs) => (
  <ToastProvider>
    <Toast ref={refs.Toast} open>
      <ToastTitle ref={refs.ToastTitle}>Title</ToastTitle>
      <ToastDescription ref={refs.ToastDescription}>Description</ToastDescription>
      <ToastAction ref={refs.ToastAction} altText="Undo the change">Undo</ToastAction>
      <ToastClose ref={refs.ToastClose} />
    </Toast>
    <ToastViewport ref={refs.ToastViewport} />
  </ToastProvider>
);

const cases: [string, (refs: Refs) => ReactElement, () => HTMLElement | null][] = [
  ['DialogContent', dialog, () => screen.getByRole('dialog')],
  ['DialogTitle', dialog, () => screen.getByRole('heading', { name: 'Title' })],
  ['DialogDescription', dialog, () => screen.getByText('Description')],
  ['AlertDialogContent', alertDialog, () => screen.getByRole('alertdialog')],
  ['AlertDialogTitle', alertDialog, () => screen.getByRole('heading', { name: 'Title' })],
  ['AlertDialogDescription', alertDialog, () => screen.getByText('Description')],
  ['DropdownMenuContent', menu, () => screen.getByRole('menu')],
  ['DropdownMenuItem', menu, () => screen.getByRole('menuitem', { name: 'Item' })],
  ['DropdownMenuSeparator', menu, () => screen.getByRole('separator')],
  // The open list hides the rest of the page, the trigger included, from assistive tools.
  ['SelectTrigger', select, () => screen.getByRole('combobox', { hidden: true })],
  ['SelectContent', select, () => screen.getByRole('listbox')],
  ['SelectItem', select, () => screen.getByRole('option', { name: 'Apple' })],
  ['SheetContent', sheet, () => screen.getByRole('dialog')],
  ['SheetTitle', sheet, () => screen.getByRole('heading', { name: 'Title' })],
  ['SheetDescription', sheet, () => screen.getByText('Description')],
  ['Toast', toast, () => screen.getByRole('listitem')],
  ['ToastViewport', toast, () => screen.getByRole('list')],
  ['ToastTitle', toast, () => screen.getByText('Title')],
  ['ToastDescription', toast, () => screen.getByText('Description')],
  ['ToastAction', toast, () => screen.getByRole('button', { name: 'Undo' })],
  ['ToastClose', toast, () => screen.getByRole('button', { name: 'Close' })],
];

describe('overlay components pass their ref to the DOM', () => {
  it.each(cases)('%s', (wrapper, overlay, node) => {
    const ref = vi.fn<RefCallback<HTMLElement>>();

    render(overlay({ [wrapper]: ref }));

    expect(ref.mock.lastCall?.[0]).toBe(node());
  });
});

describe('a closing modal', () => {
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ['Dialog', dialog, 'dialog'],
    ['AlertDialog', alertDialog, 'alertdialog'],
    ['Sheet', sheet, 'dialog'],
  ])('%s keeps its overlay and content for the exit animation', (_name, modal, role) => {
    // Report an animation named after data-state, so that closing starts a new one.
    // Radix Presence waits for it only if it holds the node, which it gets through the ref.
    const realStyle = window.getComputedStyle.bind(window);
    vi.spyOn(window, 'getComputedStyle').mockImplementation(
      (element, pseudo) =>
        new Proxy(realStyle(element, pseudo), {
          get: (style, property) =>
            property === 'animationName'
              ? (element.getAttribute('data-state') ?? 'none')
              : Reflect.get(style, property),
        }),
    );
    const { rerender } = render(modal({}));
    const [overlay, content] = document.querySelectorAll('[data-state="open"]');
    expect(overlay).toHaveClass('fixed', 'inset-0');
    expect(content).toBe(screen.getByRole(role));

    rerender(modal({}, false));

    for (const part of [overlay, content]) {
      expect(part).toBeInTheDocument();
      expect(part).toHaveAttribute('data-state', 'closed');
    }
  });
});
