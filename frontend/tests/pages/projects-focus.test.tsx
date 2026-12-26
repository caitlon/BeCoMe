import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useFocusAfterAnswer, useFocusAfterLoadMore, useFocusAfterRetry } from '@/pages/projects-focus';

const list = document.createElement('div');
const listRef = { current: list };

const card = (id: string) => {
  const item = document.createElement('div');
  item.id = `project-${id}`;
  item.innerHTML = `<a href="/projects/${id}">${id}</a>`;
  list.append(item);
};

const loseFocus = () => (document.activeElement as HTMLElement | null)?.blur();

beforeEach(() => {
  list.replaceChildren();
  list.tabIndex = 0;
  document.body.append(list);
  loseFocus();
});

afterEach(() => list.remove());

describe('useFocusAfterAnswer', () => {
  const invitations = (...ids: string[]) => ids.map((id) => ({ id }));

  it('gives the list the focus once, when an answered invitation has left', () => {
    const { result, rerender } = renderHook((props) => useFocusAfterAnswer(props, listRef), {
      initialProps: invitations('a', 'b', 'c'),
    });
    result.current('a');
    result.current('b');
    rerender(invitations('b', 'c'));
    expect(list).toHaveFocus();

    // The second answer is still owed, the first is not.
    loseFocus();
    rerender(invitations('b', 'c'));
    expect(document.body).toHaveFocus();
    rerender(invitations('c'));
    expect(list).toHaveFocus();
  });

  it('does nothing when an invitation leaves that was not answered here', () => {
    const { rerender } = renderHook((props) => useFocusAfterAnswer(props, listRef), {
      initialProps: invitations('a'),
    });

    rerender(invitations());

    expect(document.body).toHaveFocus();
  });
});

describe('useFocusAfterLoadMore', () => {
  const page = (ids: string[], hasNextPage: boolean, isFetchingNextPage = false) => ({
    ids,
    hasNextPage,
    isFetchingNextPage,
  });

  const load = (after: ReturnType<typeof page>) => {
    const hook = renderHook((props) => useFocusAfterLoadMore(props, listRef), {
      initialProps: page(['a'], true),
    });
    hook.result.current();
    hook.rerender(page(['a'], true, true));
    after.ids.forEach(card);
    hook.rerender(after);
    return hook;
  };

  it('goes to the first card of the last page', () => {
    load(page(['a', 'b', 'c'], false));

    expect(document.activeElement).toHaveTextContent('b');
  });

  it('goes to the list when the last page is empty', () => {
    load(page(['a'], false));

    expect(list).toHaveFocus();
  });

  it('leaves the focus alone while there is more to load, and forgets the press', () => {
    const { rerender } = load(page(['a', 'b'], true));
    expect(document.body).toHaveFocus();

    // A later read of the list that ends it is no answer to that press.
    rerender(page(['a', 'b'], false));

    expect(document.body).toHaveFocus();
  });
});

describe('useFocusAfterRetry', () => {
  const failed = () =>
    renderHook((isLoaded: boolean) => useFocusAfterRetry(isLoaded, listRef), { initialProps: false });

  it('goes to the part of the page once, when it has loaded after a press', () => {
    const { result, rerender } = failed();
    result.current();
    rerender(true);
    expect(list).toHaveFocus();

    loseFocus();
    rerender(false);
    rerender(true);

    expect(document.body).toHaveFocus();
  });

  it('does nothing when the part has loaded without a press', () => {
    failed().rerender(true);

    expect(document.body).toHaveFocus();
  });

  it('leaves the focus where the person has taken it meanwhile', () => {
    const { result, rerender } = failed();
    card('a');
    const link = list.querySelector('a');
    result.current();
    link?.focus();

    rerender(true);

    expect(link).toHaveFocus();
  });
});
