import { describe, it, expect } from 'vitest';
import { screen } from '@testing-library/react';
import { render } from '@tests/utils';
import { LegalList } from '@/components/LegalList';

describe('LegalList', () => {
  it('renders one bullet per item', () => {
    render(<LegalList items={['first', 'second']} />);

    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['first', 'second']);
  });

  it('renders an empty list for the key a missed lookup returns', () => {
    render(<LegalList items="rules.items" />);

    expect(screen.getByRole('list')).toBeEmptyDOMElement();
  });
});
