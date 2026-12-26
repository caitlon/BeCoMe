/**
 * From here on, keeps the description each control has at the moment the focus reaches it, which is
 * what a screen reader reads out with it.
 */
export function listenToTheFocus() {
  const heard: string[] = [];
  document.addEventListener('focusin', (event) => {
    const ids = (event.target as Element).getAttribute('aria-describedby')?.split(' ') ?? [];
    heard.push(ids.map((id) => document.getElementById(id)?.textContent).join(' '));
  });
  return heard;
}
