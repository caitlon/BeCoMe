import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import i18n from '@/i18n';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';

function renderDialog(titleClassName?: string) {
  return render(
    <I18nextProvider i18n={i18n}>
      <Dialog open>
        <DialogContent>
          <DialogTitle className={titleClassName}>Title</DialogTitle>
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

describe('DialogTitle', () => {
  it('carries its size and line height as one class when the caller sets no size', () => {
    renderDialog();

    const title = screen.getByRole('heading', { name: 'Title' });
    expect(title).toHaveClass('text-lg/none');
    expect(title).not.toHaveClass('leading-none');
  });

  it('lets a caller font size replace the base size and its line height', () => {
    renderDialog('text-xl');

    const title = screen.getByRole('heading', { name: 'Title' });
    expect(title).toHaveClass('text-xl');
    expect(title).not.toHaveClass('text-lg/none');
    expect(title).not.toHaveClass('leading-none');
    expect(title.className).not.toMatch(/\/none\b/);
  });
});
