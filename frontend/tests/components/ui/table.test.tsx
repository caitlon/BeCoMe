import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { Table, TableBody, TableCaption, TableCell, TableRow, TableRowHeader } from '@/components/ui/table';

let frameWidth: number;
let contentWidth: number;
let resize: () => void;

const observed: Element[] = [];

/** happy-dom lays nothing out, so the two widths are given. */
function layOut(frame: number, content: number) {
  frameWidth = frame;
  contentWidth = content;
  observed.length = 0;
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => frameWidth);
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(() => contentWidth);
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) {
      resize = callback;
    }
    observe(element: Element) {
      observed.push(element);
    }
    disconnect() {}
  });
}

const rows = (
  <TableBody>
    <TableRow>
      <TableRowHeader>Ada</TableRowHeader>
      <TableCell>42</TableCell>
    </TableRow>
  </TableBody>
);

describe('Table', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('is a Tab stop with the name of the table while it scrolls sideways', () => {
    layOut(300, 500);

    render(<Table><TableCaption>Team members</TableCaption>{rows}</Table>);

    expect(screen.getByRole('region', { name: 'Team members' })).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('table', { name: 'Team members' })).toBeInTheDocument();
  });

  it('takes the name a table without a caption has', () => {
    layOut(300, 500);

    render(<><p id="opinion">Opinion</p><Table aria-labelledby="opinion">{rows}</Table></>);

    expect(screen.getByRole('region', { name: 'Opinion' })).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Opinion' })).toBeInTheDocument();
  });

  it.each([500, 501])('is no Tab stop when a content of %i px stands in 500 px', (content) => {
    layOut(500, content);

    const { container } = render(<Table><TableCaption>Team members</TableCaption>{rows}</Table>);

    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(container.querySelector('[tabindex]')).toBeNull();
  });

  it('follows the window and its own rows', () => {
    layOut(500, 500);
    render(<Table><TableCaption>Team members</TableCaption>{rows}</Table>);
    const table = screen.getByRole('table');
    expect(observed).toEqual([table.parentElement, table]);

    frameWidth = 300;
    act(() => resize());

    const area = screen.getByRole('region');
    act(() => area.focus());
    frameWidth = 500;
    act(() => resize());
    expect(area).toHaveFocus();
    expect(area).toHaveAttribute('tabindex', '0');

    act(() => area.blur());
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
  });
});
