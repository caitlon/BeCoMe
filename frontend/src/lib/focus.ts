/**
 * The control that stays at hand when an item leaves its list: the first of the next item,
 * or of the one before when the item is the last.
 */
export function neighbourControl(item: Element | null): HTMLElement | null {
  const neighbour = item?.nextElementSibling ?? item?.previousElementSibling;
  return neighbour?.querySelector<HTMLElement>("a[href], button") ?? null;
}
