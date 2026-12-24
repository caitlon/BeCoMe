import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Link, MemoryRouter } from 'react-router';
import { LanguageRetry } from '@/components/LanguageRetry';

const retryLanguage = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock('@/i18n', () => ({ retryLanguage }));

describe('LanguageRetry', () => {
  beforeEach(() => {
    retryLanguage.mockClear();
  });

  it('asks once on every new page, and not on the first one', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/']}>
        <LanguageRetry />
        <Link to="/about">About</Link>
        <Link to="/about?tab=2">Same page</Link>
      </MemoryRouter>,
    );
    expect(retryLanguage).not.toHaveBeenCalled();

    await user.click(screen.getByRole('link', { name: 'About' }));
    expect(retryLanguage).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('link', { name: 'Same page' }));
    expect(retryLanguage).toHaveBeenCalledTimes(1);
  });
});
