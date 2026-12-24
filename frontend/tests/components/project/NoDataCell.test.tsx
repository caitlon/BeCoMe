import { describe, it, expect } from 'vitest';
import { screen } from '@testing-library/react';
import { render } from '@tests/utils';
import { NoDataCell } from '@/components/project/NoDataCell';

describe('NoDataCell', () => {
  it('shows a dash and tells a screen reader that there is no data', () => {
    render(
      <table>
        <tbody>
          <tr>
            <NoDataCell className="text-right" />
          </tr>
        </tbody>
      </table>,
    );

    expect(screen.getByRole('cell', { name: 'No data yet' })).toHaveClass('text-right');
    expect(screen.getByText('—')).toHaveAttribute('aria-hidden', 'true');
  });
});
