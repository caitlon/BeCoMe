import AxeBuilder from '@axe-core/playwright';
import { type Page } from '@playwright/test';

/** What the accessibility specs share: the rules of axe, the wait for the fades and what a failure says. */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

/** The pages a visitor reaches without a sign-in, each with the text of its first heading. */
export const PUBLIC_PAGES = [
  { name: 'landing page', path: '/', title: /Many expert opinions/ },
  { name: 'about page', path: '/about', title: 'About BeCoMe' },
  { name: 'docs page', path: '/docs', title: 'Documentation' },
  { name: 'FAQ page', path: '/faq', title: 'Frequently Asked Questions' },
  { name: 'Privacy page', path: '/privacy', title: 'Privacy' },
  { name: 'Terms page', path: '/terms', title: 'Terms of use' },
  { name: 'case studies page', path: '/case-studies', title: 'Case Studies' },
  { name: 'case study detail page', path: '/case-study/budget', title: 'COVID-19 Budget Support' },
  { name: 'login page', path: '/login', title: 'Welcome Back' },
  { name: 'register page', path: '/register', title: 'Create Account' },
  { name: 'forgot password page', path: '/forgot-password', title: 'Reset your password' },
  { name: 'reset password page without a link', path: '/reset-password', title: 'Choose a new password' },
  { name: 'email confirmation page without a link', path: '/verify-email', title: 'Confirm your email' },
  { name: '404 page', path: '/nonexistent-route', title: '404' },
];

// A part that fades in has a contrast of its own while it is half there. An empty element holds no
// text, and the confetti of the last step of the tour ends at an opacity of 0.
export async function faded(page: Page) {
  await page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]:not(:empty)')].every(
      (element) => element.style.opacity === '1',
    ),
  );
}

/** `faded` for a whole page: some parts fade in only once they are in view, so it scrolls through first. */
export async function settle(page: Page) {
  await page.evaluate(async () => {
    for (let y = 0; y < document.body.scrollHeight; y += window.innerHeight / 2) {
      window.scrollTo(0, y);
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
  });
  await faded(page);
}

/** One line for each element that breaks a rule, so that a failure names it without axe's whole report. */
async function broken(audit: AxeBuilder) {
  const { violations } = await audit.analyze();
  return violations.flatMap(({ id, nodes }) =>
    nodes.map(
      ({ target, failureSummary }) =>
        `${id} at ${target.join(' ')}: ${failureSummary?.replace(/^Fix [^\n]*:\n/, '').replace(/\s+/g, ' ')}`,
    ),
  );
}

/** What breaks the WCAG rules, on the whole page or inside `include`. */
export function violationsOf(page: Page, include?: string) {
  const audit = new AxeBuilder({ page }).withTags(WCAG_TAGS);
  return broken(include ? audit.include(include) : audit);
}

/** `heading-order` is a best-practice rule of axe, so the WCAG tags leave it out. */
export function headingOrderViolations(page: Page) {
  return broken(new AxeBuilder({ page }).withRules(['heading-order']));
}
