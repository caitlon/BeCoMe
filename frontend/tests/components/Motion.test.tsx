import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';

let chunk: { arrive: () => void; fail: () => void };

// Taken anew for each test, so that the chunk is asked for again.
let motion: typeof import('framer-motion').m;
let AnimatePresence: typeof import('@/components/Motion').AnimatePresence;
let Entrances: typeof import('@/components/Motion').Entrances;
let Motion: typeof import('@/components/Motion').Motion;
let useMotionLoaded: typeof import('@/components/Motion').useMotionLoaded;

const Block = ({ name }: { name: string }) => (
  <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
    {name}
  </motion.p>
);
const Loaded = () => <output>{String(useMotionLoaded())}</output>;

beforeEach(async () => {
  vi.resetModules();
  const request = new Promise<void>((resolve, reject) => {
    chunk = { arrive: resolve, fail: () => reject(new Error('no such file')) };
  });
  vi.doMock('@/lib/motion-features', async (importOriginal) => {
    await request;
    return importOriginal();
  });
  ({ m: motion } = await import('framer-motion'));
  ({ AnimatePresence, Entrances, Motion, useMotionLoaded } = await import('@/components/Motion'));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.doUnmock('@/lib/motion-features');
});

describe('Motion', () => {
  it('shows an element before its animations are there, and leaves it alone when they come', async () => {
    const animate = vi.spyOn(Element.prototype, 'animate');
    render(<Motion><Entrances><Block name="First" /><Loaded /></Entrances></Motion>);
    expect(screen.getByText('First')).toHaveStyle({ opacity: 1 });
    expect(screen.getByRole('status')).toHaveTextContent('false');

    act(() => chunk.arrive());

    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('true'));
    expect(screen.getByText('First')).toHaveStyle({ opacity: 1 });
    expect(animate).not.toHaveBeenCalled();
  });

  it('does not play the steps of an element that was there before', async () => {
    const animate = vi.spyOn(Element.prototype, 'animate');
    render(
      <Motion>
        <Entrances>
          <motion.i initial={{ opacity: 0 }} animate={{ opacity: [0, 1, 0] }} transition={{ duration: 0.1 }} />
          <Loaded />
        </Entrances>
      </Motion>,
    );

    act(() => chunk.arrive());
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('true'));
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));

    expect(animate).not.toHaveBeenCalled();
  });

  it('shows an element that nothing below it puts at rest', () => {
    render(<Motion><Block name="Alone" /></Motion>);

    expect(screen.getByText('Alone')).toHaveStyle({ opacity: 1 });
  });

  it('lets an element that comes later play its entrance', async () => {
    const page = (name: string) => (
      <Motion><Entrances key={name}><Block name={name} /><Loaded /></Entrances></Motion>
    );
    const { rerender } = render(page('First'));
    act(() => chunk.arrive());
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('true'));

    rerender(page('Second'));

    expect(Number(screen.getByText('Second').style.opacity)).toBeLessThan(0.5);
    await waitFor(() => expect(screen.getByText('Second')).toHaveStyle({ opacity: 1 }));
  });

  it('keeps an element at rest where it is asked to, with the animations there', async () => {
    const page = (name: string) => (
      <Motion><Entrances key={name} atRest><Block name={name} /><Loaded /></Entrances></Motion>
    );
    const { rerender } = render(page('First'));
    act(() => chunk.arrive());
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('true'));

    rerender(page('Second'));

    expect(screen.getByText('Second')).toHaveStyle({ opacity: 1 });
  });

  it('fades in what opens and fades out what closes once the animations are there', async () => {
    const page = (open: boolean) => (
      <Motion><AnimatePresence>{open && <Block key="menu" name="Menu" />}</AnimatePresence><Loaded /></Motion>
    );
    const { rerender } = render(page(false));
    act(() => chunk.arrive());
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('true'));

    rerender(page(true));
    const menu = screen.getByText('Menu');
    expect(Number(menu.style.opacity)).toBeLessThan(0.5);
    await waitFor(() => expect(menu).toHaveStyle({ opacity: 1 }));

    rerender(page(false));
    expect(menu).toBeInTheDocument();
    await waitFor(() => expect(menu).not.toBeInTheDocument());
  });

  it('shows what opens and takes away what closes when the animations do not come', async () => {
    const page = (open: boolean) => (
      <Motion><AnimatePresence>{open && <Block key="menu" name="Menu" />}</AnimatePresence><Loaded /></Motion>
    );
    const { rerender } = render(page(false));
    await act(async () => chunk.fail());

    rerender(page(true));
    expect(screen.getByText('Menu')).toHaveStyle({ opacity: 1 });

    rerender(page(false));
    await waitFor(() => expect(screen.queryByText('Menu')).not.toBeInTheDocument());
    expect(screen.getByRole('status')).toHaveTextContent('false');
  });
});
