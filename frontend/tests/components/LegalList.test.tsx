import { describe, it, expect } from 'vitest';
import { screen } from '@testing-library/react';
import { render } from '@tests/utils';
import { LegalList } from '@/components/LegalList';

describe('LegalList', () => {
  it('renders one bullet per text and skips anything else', () => {
    render(<LegalList items={['first', { nested: 'text' }, 'second']} />);

    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['first', 'second']);
  });

  it('renders an empty list for the key a missed lookup returns', () => {
    render(<LegalList items="rules.items" />);

    expect(screen.getByRole('list')).toBeEmptyDOMElement();
  });
});
