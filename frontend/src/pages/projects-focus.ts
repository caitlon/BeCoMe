import { useEffect, useRef, type RefObject } from "react";

type List = RefObject<HTMLElement | null>;

const focusIsLost = () => document.activeElement === document.body;

/**
 * An answered invitation leaves the list and takes the pressed button with it. The focus then
 * goes to the list. Returns the function that notes whose button was pressed.
 */
export function useFocusAfterAnswer(invitations: readonly { id: string }[] | undefined, list: List) {
  const answered = useRef(new Set<string>());

  useEffect(() => {
    const gone = [...answered.current].filter((id) => !invitations?.some((one) => one.id === id));
    if (gone.length === 0) return;
    gone.forEach((id) => answered.current.delete(id));
    if (focusIsLost()) list.current?.focus({ preventScroll: true });
  }, [invitations, list]);

  return (id: string) => {
    answered.current.add(id);
  };
}

interface LoadedCards {
  readonly ids: readonly string[];
  readonly hasNextPage: boolean;
  readonly isFetchingNextPage: boolean;
}

/**
 * "Load more" leaves with the last page. The focus then goes to the first card that came with
 * it, or to the list when the page was empty. Returns the function that notes the press.
 */
export function useFocusAfterLoadMore(
  { ids, hasNextPage, isFetchingNextPage }: LoadedCards,
  list: List,
) {
  const before = useRef<number | null>(null);

  useEffect(() => {
    const from = before.current;
    if (from === null || isFetchingNextPage) return;
    before.current = null;
    if (hasNextPage || !focusIsLost()) return;
    const card = ids[from] && document.getElementById(`project-${ids[from]}`)?.querySelector("a");
    (card || list.current)?.focus({ preventScroll: true });
  }, [ids, hasNextPage, isFetchingNextPage, list]);

  return () => {
    before.current = ids.length;
  };
}

/**
 * "Try again" leaves with the error it stands in once the part of the page has loaded. The
 * focus then goes to that part. Returns the function that notes the press.
 */
export function useFocusAfterRetry(isLoaded: boolean, part: RefObject<HTMLElement | null>) {
  const pressed = useRef(false);

  useEffect(() => {
    if (!pressed.current || !isLoaded) return;
    pressed.current = false;
    if (focusIsLost()) part.current?.focus({ preventScroll: true });
  }, [isLoaded, part]);

  return () => {
    pressed.current = true;
  };
}
