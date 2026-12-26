/**
 * The control that stays at hand when an item leaves its list: the first of the next item,
 * or of the one before when the item is the last. `among` narrows which items count.
 */
export function neighbourControl(item: Element | null, among = "*"): HTMLElement | null {
  const neighbour = [item?.nextElementSibling, item?.previousElementSibling].find((sibling) =>
    sibling?.matches(among),
  );
  return neighbour?.querySelector<HTMLElement>("a[href], button") ?? null;
}
