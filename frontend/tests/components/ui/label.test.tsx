import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { Label } from '@/components/ui/label';

describe('Label', () => {
  it('carries its size and line height as one class when the caller sets no size', () => {
    render(<Label>Name</Label>);

    const label = screen.getByText('Name');
    expect(label).toHaveClass('text-sm/none');
    expect(label).not.toHaveClass('leading-none');
  });

  it('lets a caller font size replace the base size and its line height', () => {
    render(<Label className="text-xs">Name</Label>);

    const label = screen.getByText('Name');
    expect(label).toHaveClass('text-xs');
    expect(label).not.toHaveClass('text-sm/none');
    expect(label).not.toHaveClass('leading-none');
    expect(label.className).not.toMatch(/\/none\b/);
  });
});
