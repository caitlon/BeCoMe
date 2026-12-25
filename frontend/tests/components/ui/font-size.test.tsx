import { describe, it, expect } from 'vitest';
import { render, screen } from '@tests/utils';
import { CardTitle } from '@/components/ui/card';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';

const heading = () => screen.getByRole('heading', { name: 'Title' });

describe.each([
  {
    component: 'CardTitle',
    base: 'text-2xl/none',
    override: 'text-lg',
    element: (className?: string) => <CardTitle className={className}>Title</CardTitle>,
    find: heading,
  },
  {
    component: 'DialogTitle',
    base: 'text-lg/none',
    override: 'text-xl',
    element: (className?: string) => (
      <Dialog open>
        <DialogContent>
          <DialogTitle className={className}>Title</DialogTitle>
          <DialogDescription>Description</DialogDescription>
        </DialogContent>
      </Dialog>
    ),
    find: heading,
  },
  {
    component: 'Label',
    base: 'text-sm/none',
    override: 'text-xs',
    element: (className?: string) => <Label className={className}>Name</Label>,
    find: () => screen.getByText('Name'),
  },
])('$component', ({ base, override, element, find }) => {
  it('carries its size and line height as one class when the caller sets no size', () => {
    render(element());

    expect(find()).toHaveClass(base);
    expect(find()).not.toHaveClass('leading-none');
  });

  it('lets a caller font size replace the base size and its line height', () => {
    render(element(override));

    const text = find();
    expect(text).toHaveClass(override);
    expect(text).not.toHaveClass(base);
    expect(text).not.toHaveClass('leading-none');
    expect(text.className).not.toMatch(/\/none\b/);
  });
});
