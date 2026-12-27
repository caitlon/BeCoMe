# BeCoMe frontend

React frontend for BeCoMe (Best Compromise Mean), the system that aggregates expert opinions.

## Contents

- [Tech stack](#tech-stack)
- [Development](#development)
- [API proxy](#api-proxy)
- [Environment variables](#environment-variables)
- [Docker](#docker)
- [Internationalisation](#internationalisation)
- [Accessibility](#accessibility)
- [Layout](#layout)
- [Open tabs and deploys](#open-tabs-and-deploys)
- [Assistant](#assistant)
- [Size of the first visit](#size-of-the-first-visit)
- [Animations](#animations)
- [Server rendering](#server-rendering)
- [Testing](#testing)

## Tech stack

- React 19 + TypeScript
- Vite (build tool)
- Tailwind CSS + shadcn/ui
- Radix UI primitives, wrapped as the shadcn/ui components in `src/components/ui`
- React Query (data fetching)
- React Hook Form with Zod (forms and schema validation)
- Recharts (the round values of a chart axis; the charts themselves are drawn by hand)
- Framer Motion (animation)
- React Router (routing)
- i18next with react-i18next (English and Czech)
- Sentry (`@sentry/react`, browser error tracking)
- react-markdown (assistant answers, rendered from an allowlist of elements)
- Cloudflare Turnstile (bot check on the sign-in, registration, password reset and resend-verification forms)
- Vitest with Testing Library (unit tests)
- Playwright with axe-core (end-to-end and accessibility tests)

## Development

Run these from `frontend/`.

```bash
# Install dependencies
npm install

# Start dev server (port 8080)
npm run dev

# Build for production
npm run build

# JavaScript of a first visit, by page; add `-- --parts` for what the landing page's is made of
npm run size

# Lint and type check
npm run lint
npm run typecheck

# Unit tests: watch mode, one run, one run with the coverage gate
npm test
npm run test:run
npm run test:coverage

# End-to-end tests (see Testing before a bare run)
npm run test:e2e
```

## API proxy

The dev server proxies `/api/v1/*` requests to `http://localhost:8000` (FastAPI backend).

Start the backend first:
```bash
cd .. && SECRET_KEY=dev-secret uv run uvicorn api.main:app --reload
```

## Environment variables

- `VITE_API_URL`: base URL of the API. Falls back to `/api/v1` when unset, which the dev
  server proxies. The Dockerfile also copies its origin into the Content-Security-Policy.
- `VITE_SENTRY_DSN`: DSN for browser error tracking. Tracking stays off when it is absent. The tracker is
  a chunk of its own that loads once the first page is on screen, or at the first error.
  `src/lib/error-reporting.ts` keeps the errors that come before it, uncaught ones included, and sends
  them then, with the time and address of that moment and without the steps before it. An error whose tab
  is closed before the tracker has loaded is lost. Report an error with `reportError` from that module, never
  with the SDK, which would pull it back into
  what a page waits for.
- `VITE_APP_ENV`: the `dev` or `prod` tag on Sentry events.
- `VITE_TURNSTILE_SITE_KEY`: Cloudflare Turnstile site key. When it is empty, the forms draw
  no widget and submit without a token.
- `VITE_ASSISTANT_ENABLED`: build flag for the assistant panel. Only the exact string `true`
  includes it in the bundle; the dev and prod frontend services set it to `true`. See the
  Assistant section.

Declare every one of them as both an `ARG` and an `ENV` in `Dockerfile`, before
`RUN npm run build`. Railway passes service variables to the build as build args, but Docker
only exposes the ones the Dockerfile declares, and Vite inlines `undefined` for anything it
cannot see, with no error and no warning. That is how `VITE_SENTRY_DSN` stayed set on all
three Railway services while the bundler tree-shook `Sentry.init` out of every deployed bundle.
A new `VITE_*` variable means editing three places: `Dockerfile`, the Railway service, and the
`ImportMetaEnv` interface in `src/vite-env.d.ts`.

`CLOUDFLARE_ORIGIN_SECRET` is not a `VITE_*` variable: the container reads it at start, so it
is no build arg and needs no `Dockerfile` or `vite-env.d.ts` entry. On Railway it is a reference
to the same variable of the backend service, and outside Railway the origin check is off when it
is unset (`docker-entrypoint.d/40-origin-lock.sh`, rotation in `docs/secrets.md`).

`GET /healthz` answers 200 with an empty body, as the health path for Railway's check on dev and
prod. It needs no secret when the request is addressed to `healthcheck.railway.app`, and no other
path is exempt.

## Docker

Build and run with Docker:
```bash
docker build -t become-frontend .
docker run -p 3000:8080 become-frontend
```

To reproduce a deployed build locally, pass the build args explicitly:
```bash
docker build --build-arg VITE_API_URL=https://api.becomify.app/api/v1 --build-arg VITE_APP_ENV=prod -t become-frontend .
```

Or use Docker Compose from the `docker/` directory:
```bash
cd ../docker
SECRET_KEY=$(openssl rand -hex 32) docker compose up --build
```

The stack serves the app on http://localhost:3000 and the API on http://localhost:8000. Sign in with Chrome or Firefox: the session cookies are always Secure, and Safari does not store a Secure cookie set over plain HTTP on localhost.

## Internationalisation

The interface is in English (`en`) and Czech (`cs`). The strings live in
`src/i18n/locales/en/` and `src/i18n/locales/cs/`, one JSON file per namespace, with
`common` as the default.

English is what the prerendered pages show and what every missing text falls back to. `common` is part of
the app, and a page brings its own texts: it imports `@/i18n/english/<namespace>`, which registers them,
so they are in the page's chunk and the two arrive together. A new namespace needs such a file, a line in
`src/i18n/cs.ts` and its name in `src/i18n/index.ts`. `tests/i18n/page-texts.test.ts` fails when a page
reads a namespace it does not bring, or when something outside the pages reads any but `common`. It
follows static imports and knows `useTranslation("<namespace>")` alone, so it refuses every other way to
name one. A lazy chunk inside a page is not followed: it brings its texts itself, as the assistant does.

Czech is a chunk of its own that a backend plugin of i18next (`src/i18n/index.ts`) loads for a Czech
visitor before the first render, and on a switch. `i18n.changeLanguage("cs")` waits for it, so the page
changes from complete English to complete Czech. When the chunk does not load, or takes longer
than five seconds where the visitor has no Czech page to read meanwhile, the page is English in every way (its texts, its dates, `lang` and `i18n.language`),
the choice stays stored, `LanguageRetry` asks again on the next page, and the switcher says what happened.

Both locales must carry the same keys. `tests/i18n/key-parity.test.ts` compares the key set of
every namespace, and the set of namespaces itself.

A string that depends on a count uses i18next plural suffixes: `key_one`, `key_other` and so on,
called with `t("key", { count })`. English carries `_one` and `_other`, Czech `_one`, `_few`,
`_many` and `_other`, which are the categories `Intl.PluralRules` reports for each language. The
parity test folds the suffixes into one key before it compares the locales, and checks that every
group has exactly the categories of its language.

The language is taken from `localStorage` under the key `become-language`, then from the page itself
when the server wrote it in a language (`data-page-language`), then from the browser's language list,
and falls back to English. Only a choice made with the language switcher is stored, under the same
key (`chooseLanguage`). Only `en` and `cs` are supported, and a regional tag such as
`cs-CZ` resolves to Czech. The `lang` attribute of `<html>` follows the interface language.

The three calls that send a localised email, `register`, `resendVerification` and
`forgotPassword`, pass the interface language in the `Accept-Language` header.
`languageHeaders()` in `src/lib/api.ts` builds it and `get_email_language` in
`api/dependencies.py` reads it.

## Accessibility

- **Skip link.** It is defined in `index.html`, outside the React root, so it exists before
  React mounts and is the first Tab stop. `.skip-to-content` in `src/index.css` keeps it off
  screen until it has focus. Its text comes from the `a11y.skipToContent` key and is updated
  when the language changes (`src/i18n/index.ts`).
- **Route changes.** On a change of pathname, `RouteAnnouncer` scrolls to the top, moves focus
  to `#main-content`, and announces `document.title` in a polite live region, once for each path
  and only when the title is final (see "Page titles"). It does nothing
  on the first load, so the skip link stays the first Tab stop. When the form of an
  `AuthLayout` page gives way to another screen under the same pathname, the new heading takes
  the focus and the title of the page follows it.
- **The focus stays in sight.** `scroll-padding-block` on `html` (`src/index.css`) keeps a control that gets
  the focus clear of the fixed header, and in the tour of its two bars (`data-tour-bar`). `e2e/focus-in-view.spec.ts` goes through a long page and the tour in both
  directions. A new fixed bar needs its own padding there.
- **Small, turned and enlarged screens.** Every page fits 320 px and everything on it can be reached in a
  window of 320 by 256, a zoom of 400%. The variant `low` in `src/index.css` is a window under 30rem
  high: there the progress bar of the tour scrolls with the page, and the assistant's panel scrolls
  as a whole. `e2e/page-width.spec.ts`, `e2e/small-screens.spec.ts`, `e2e/menus-low-window.spec.ts`,
  `e2e/tour.spec.ts` and `e2e/assistant-keys.spec.ts` check it.
- **The phone menu.** While it is open, Tab pressed in the header stays there
  (`src/components/layout/Navbar.tsx`) and Escape closes the menu. A link that opens no other page
  in this tab gives the focus back to the menu's button, as Escape does. A page that listens for Escape itself skips an event that is
  `defaultPrevented`, as the tour does.
- **Contents buttons.** `useScrollSpy` scrolls to the section and gives its heading the focus. A
  scroll started in JavaScript asks `scrollBehavior()` (`src/hooks/scroll-behavior.ts`), because the
  CSS rule for less motion does not reach it.
- **The tour.** Each new step starts at the top of the page and is read out once from a live region that
  stays through all steps. Every step has one `h1`.
- **The assistant beside the page.** On a desktop Tab past either end of the open panel goes to the
  page, and the end of the page leads back into it. The panel lies over the right 440 px. Escape
  pressed on the page closes it and uncovers the control that has the focus; a running answer goes on. On
  a phone the panel is modal.
- **The conversation of the assistant.** Each message starts with its author in hidden text. The log is
  busy while an answer comes, and a screen reader may skip what arrives in that time: `AssistantPendingStatus`
  says "Answer ready" or "Stopped", and a failure has its alert.
- **Small targets.** The checkbox is drawn at 16 px and takes a press on 24 by a pseudo-element. A link in
  the lists of the footer reaches 24 px by its padding.
- **Names of repeated buttons.** The buttons of a project card and of an invitation go on with the name
  of the project for a screen reader.
- **Dialogs.** Closing a dialog or a sheet gives the focus back to what opened it, the menu's
  button when a menu row did (`src/hooks/use-return-focus.ts`). When that is gone or disabled as
  the dialog closes, the focus goes to `#main-content`. The dialogs that ask before something is
  destroyed are `alertdialog` (`src/components/ui/alert-dialog.tsx`) and open with the focus on
  Cancel. A toast over a dialog can be pressed without closing the dialog.
- **After an action.** The focus stays on the pressed button while it is there, except on a contents
  button, which leads to its section. When the button
  leaves, the focus goes to what the person goes on with: the next item, the list, or the control
  that does the same. `useFocusAfter` (`src/hooks/use-focus-after.ts`) holds that target for a
  dialog, `neighbourControl` (`src/lib/focus.ts`) finds the next item, and
  `src/pages/projects-focus.ts` does it for the invitations, "Load more" and the retry of a
  project's results.
- **Form errors.** `Form` (`src/components/forms/Form.tsx`) moves the focus to the first wrong field
  of a stopped submit, once its error is on the page. A submit whose handler ran is not a stopped
  one, which `Form` knows from its `SubmitButton` turning busy. `FormProblem` is the strip above the
  button: how many fields keep the form from being sent, or the server's answer, held by
  `useRefusal` until the next submit or until what it is about is changed. One press is announced
  once: by the focused field, or by its error when it had the focus already, or by the strip, or by
  the error of the field that the server refused. A refusal that comes after its form has gone is
  told in a toast, also one the page would show at a field or as a screen of its own
  (`tellIfGone`). Releasing where a submit button was pressed counts as a click even when the error
  of the field just left has moved the button (`SubmitButton`), also under the bot check's frame,
  unless the wheel was turned meanwhile.
  The submit button stays enabled while a field is missing or wrong, so that the press shows what
  is. Every required field of a `Form` has `required`; a `Form` that stars its labels explains the star
  with `RequiredNote`.
- **Typed numbers.** Every number a person types, in an opinion, in the scale of a new project and
  in the tour, goes into a `NumberField`, never a number input, and is read with `useNumberReader`
  by the rules of `src/lib/readNumber.ts`: a comma and a point are both decimal marks, and a comma
  that may stand for thousands is not guessed at. The opinion form and the tour judge the three
  numbers of an estimate by `src/components/project/estimate.ts`; the tour tells a fault when a field
  is left, not while a number is typed.
- **Loading placeholder.** While a page or the session check loads, `PageLoader` is the skip
  link's target and, if it held focus when the page replaces it, hands focus to that page's `main`.
  The "service unavailable" panel stays with the focus on its button while a retry checks the
  session, and hands the focus on in the same way.
- **Page titles.** `useDocumentTitle` sets the title to `<page> - BeCoMe`; the home page passes
  `suffix: false` and is titled "BeCoMe - Best Compromise Mean". Every component in `src/pages`
  calls it. A page whose title comes from its data passes `ready: false` until the data is there,
  and a placeholder of a page calls `useTitleWait(true)`: `RouteAnnouncer` waits for both.
- **Tables.** A cell that names its row and looks like the ones beside it is a `TableRowHeader`. It is
  named by its content, and a screen reader repeats that in every cell of the row, so it holds what the eye
  sees there and no longer label. A `Table` has a `TableCaption` or `aria-labelledby`: while it is wider
  than its place, `src/components/ui/table.tsx` makes it a Tab stop with that name, so that the arrow keys
  scroll it. `e2e/table-names.spec.ts` covers both.
- **English words on a Czech page.** The roles and the units of the case studies are English in both
  languages, and carry `lang="en"` (`src/components/ScaleUnit.tsx` for a unit).
- **Control names.** The close buttons of dialogs and toasts and the toast region take their
  names from the `a11y.close` and `a11y.notifications` keys (`src/components/ui/dialog.tsx`,
  `src/components/ui/alert-dialog.tsx`, `src/components/ui/toast.tsx`). The language switcher's
  accessible name comes from the `switchToLanguage` key, for example "EN, switch to Czech".
- **Contrast.** Borders of fields and outline buttons take `--input` and `--button-outline`, which keep
  3:1 against the page, a card and a muted surface. `text-destructive` and `text-success` read
  `--destructive-text` and `--success-text`, while `bg-destructive` and `bg-success` stay the darker
  fills under white text. `e2e/wcag-audit-contrast.spec.ts` computes the ratios from the rendered
  colours in both themes.
- **Marks of focus and selection.** `e2e/wcag-audit-marks.spec.ts` reads them from the pixels of the
  page: the ring of the buttons on the black bands, the row of a menu, the selected tab and the dots
  of the tour. `TabsList` draws an underline for the tabs of a page and, with
  `variant="segmented"`, a bordered segment for a switch inside a card.
- **Windows high contrast.** The system drops fills and shadows, so the last block of `src/index.css`
  draws the focus as an outline. An element that speaks by its fill takes the class `solid-mark` or
  `outlined-mark`. `e2e/wcag-audit-forced-colours.spec.ts` checks both in Chromium's emulation.
  What is `aria-disabled` turns grey there, as `disabled` does by itself
  (`e2e/wcag-audit-waiting.spec.ts`).
- **Audit.** axe-core runs with the WCAG 2.0 and 2.1 A and AA tags and the 2.2 AA tag
  (`e2e/axe.ts`). `e2e/wcag-audit.spec.ts` covers the public pages in the light and dark theme, at
  1280 px and at 390 px. `e2e/wcag-audit-signed-in.spec.ts` covers, in both themes and at both
  widths: the projects page, full and empty, with the menu of the header or of the phone, the menu
  of a card and the dialogs that create and delete a project; a project with its result and charts,
  without an opinion and as its expert sees it, with its dialogs and the export menu; the profile
  with and without a photo, with the questions that delete the photo and the account; and the steps
  of the tour, the assistant's step only in a build with the assistant. Routes answer its requests,
  so it needs no API. The `e2e/wcag-audit-forms*.spec.ts` specs audit forms with their errors.
  Those tags do not cover skipped heading levels: the signed-in pages are checked for them in the
  same spec, the public pages in `e2e/wcag-audit-headings.spec.ts`. `e2e/assistant-panel.spec.ts`
  audits the assistant panel, its privacy card and its tour step, in a build with the assistant.

## Layout

The navigation bar shows its full row from the `xl` breakpoint (1280 px) and a menu button
below it, and a long signed-in name is truncated.

`AppLayout` (`src/components/layout/AppLayout.tsx`) draws the bar once and the current page below it.
Every route in `src/App.tsx` sits in one of three groups of that component, so the bar stays in the
DOM while the pages change. A click on a link that stays in its place still counts when a page
arrives between the press and the release. The `guard` prop puts `ProtectedRoute` or `GuestRoute`
around the pages of the group: while the guard holds a page back, the bar is absent too.
On a change of pathname `Navbar` closes the mobile menu and the profile menu, drops the scrolled
look and gives an assistant button that failed to load or to render a new try.
`PageShell` draws the rest of a page's frame: the background, `main` and the footer.

## Open tabs and deploys

Every page is a chunk of its own with a hash in its name. A deploy removes the old files, and nginx
answers 404 for them, so a tab that was open before the deploy cannot load its next page.

`lazyPage` (`src/lib/lazy-page.ts`), which `src/App.tsx` uses for every page in place of `React.lazy`,
turns that failure into `MissingPage`. It shows the loading placeholder, after a second asks the
server for the current address with a `HEAD` request and, when the server answers, reloads. The
address is already the one the person asked for, and its HTML names the new chunks. The person sees
the page after one full load.

A navigation that the person starts while a chunk is still on its way aborts its import. That chunk is
not gone, so while they are leaving (`beforeunload`, or `navigate` of the Navigation API) `MissingPage`
shows no error screen and does not reload, for the first page of a document too. If the document is
still there 25 seconds later, after a download or with a slow navigation, the error screen appears and
nothing reloads by itself. A document that is back from the back/forward cache before that is
reloaded as above. Where the browser gives no sign of the navigation (an address typed by hand on
iOS, any navigation on iOS before 26.2), only a navigation answered within about a second is safe from
the error screen, which a slower one shows until it arrives and the first page of a document shows at
once.

The error screen with its reload button appears instead in these cases:

- The page fails again after that load. The first page of a document that fails on its own is not
  reloaded, because the document is fresh and would ask for the same file. This is what rules out a
  loop, and it needs no record in the browser's storage.
- The server does not answer within ten seconds, or answers with a 5xx status. A reload would replace
  the app with the browser's own offline page or a proxy's error page.
- Something that a reload would lose holds it for more than ten seconds. `MissingPage` waits that long
  for it to end. It can be a mutation, a download or a session refresh that is still running
  (`finishBeforeReload` in `src/lib/api.ts`), the check of a session that seems to have ended
  (`AuthContext`), an error message on screen (`Toaster`), or the assistant, when it is answering or
  its open panel holds a typed question. The last two stay on
  screen through a navigation and use `useReloadHold` (`src/lib/reload-hold.ts`). Any other part that
  outlives a page and holds unsaved input should do the same.

For a page, Sentry gets an event only when the error screen appears.

The sign-in page loads the chunk of the projects page ahead, once its form is on screen. A failure of
that load is ignored, and `lazyPage` asks for the chunk again when the page is opened.

Only pages reload the document. A chunk that belongs to no navigation must not, because the person is
still on the page and may be typing. The assistant's chunks use `retriedChunk`
(`src/lib/retried-chunk.ts`) instead. A chunk that failed to load leaves its button, card or section
out and is tried again on the next page. `React.lazy` would keep the failure until a reload.
Chromium, Firefox and WebKit ask the server again for the chunk that the assistant imports (the
browser tests show it). A module that this chunk imports itself, such as its texts, is different:
once the server has answered it with an error, WebKit does not ask again, and the button stays absent
until a reload. After a deploy the old name stays gone in every browser, so the button stays absent
until the next page chunk that fails brings a fresh document. Attempts that fail in a row are one event in Sentry.

## Assistant

The assistant panel is behind the build flag `VITE_ASSISTANT_ENABLED`. It is off by default,
and a default build carries no assistant code, strings, i18n keys or endpoint paths. CI checks this
with `scripts/ci/check-assistant-bundle.sh` on a build without the flag and a build with it. The
panel, its triggers, the privacy card on the profile page, the documentation section and the
onboarding tour step are lazy chunks that exist only when the flag is set. The panel and the header
button are downloaded only once somebody has signed in.

Build with the flag to include it:
```bash
VITE_ASSISTANT_ENABLED=true npm run build
```

The feature lives in `src/components/assistant/`. Its backend half needs `ASSISTANT_ENABLED`
on the API and runs on a developer machine and on the dev and prod services (`api/assistant/README.md`).

A panel that failed to render is tried again on the next page, and a healthy one keeps its typed
question and running answer across pages. A typed question belongs to its conversation: what is typed
about a project does not show in the general window or in another project, and waits until the person
comes back. Only "Ask without the project" takes it along, in place of what waited in the general window.
It is in memory and nowhere else, so a reload or a sign-out ends it.

The specs `e2e/assistant-*.spec.ts` need no backend, and `e2e/assistant-outbound.spec.ts` aborts and
records any request to another origin. They are skipped unless the flag is in the environment when
Playwright starts its dev server; in CI the `chromium-assistant` shard of the E2E job sets it:
```bash
VITE_ASSISTANT_ENABLED=true npx playwright test e2e/assistant- --project=chromium
```

## Size of the first visit

`npm run size` (`scripts/first-load.mjs`) prints the JavaScript a browser downloads to show the
landing page, the sign-in form, the project list and a project to a first visitor, compressed with
gzip. It counts the entry file, the page's own chunk and everything the two import. A chunk the app
asks for by itself once it runs, such as the animations or the assistant's after a sign-in, is not
in the numbers: the page does not wait for it. The numbers come from a production build in memory,
with error reporting and the assistant on.

The script exits with an error when the landing page passes `LANDING_LIMIT_KB`, and CI runs it, so a
dependency update that pushes the page past the limit fails in its own pull request. Find what grew
with `npm run size -- --parts`. Lower the limit after a change that makes the page smaller.

`npm run first-read -- <origin>` (`scripts/first-read.mjs`) opens pages of a deployed site, or of a
local build behind nginx, on a slow connection in both languages, and prints when a visitor can read
the heading and when the page answers. It runs by hand only, because the times depend on the machine.

## Animations

Animated elements are framer-motion's light `m` elements (`import { m as motion } from "framer-motion"`).
What moves them is a chunk of its own (`src/lib/motion-features.ts`), which `<Motion>` in
`src/components/Motion.tsx` asks for once the app runs, and no page waits for it. Until it has loaded,
and for good when it does not, an element stands where its entrance ends, so nothing can stay hidden: a
page that is there before it is shown at rest, and the ones after it play their entrances. Take `AnimatePresence` from
`@/components/Motion` too, which holds to the same rule. ESLint refuses the full `motion` element, which
would put about 40 KB back into every first visit. `e2e/animations.spec.ts` looks at a build whose animations
never come, come late, or meet a visitor who asked for reduced motion.

## Server rendering

A prerendered page is written at rest: its elements stand where their entrance animation ends
(`<Entrances atRest>` in `src/App.tsx`), so the text can be read as soon as the HTML is there. The app starts the
same way over such a page, whether it hydrates it or replaces it (Czech, the 404 page). Before it replaces
a page that the visitor can already read, `mountApp` loads the chunk of the page that takes its place, so
the two change in one frame. The pages a person goes to afterwards play their entrances. `scripts/prerender.mjs`
fails the build on an element whose `style` has an opacity below one half, and `e2e/prerendered-page.spec.ts` looks
at the pages in a browser.

The FAQ's answers are in the prerendered HTML while they are closed (`src/components/ui/accordion.tsx`), so a
search engine reads them and a reader without JavaScript sees them all (in a browser that knows `@media
(scripting: none)`). Each one sits in a box with `hidden="until-found"`, which the browser's find in page
searches and opens. React cannot write that value, so the box renders a `data-until-found` marker,
`scripts/prerender.mjs` replaces it in the HTML, and the app sets the attribute itself on the boxes it draws.

A link to a text in an answer (`/faq#:~:text=...`, as search engines write it) can open the answer before the
app is there: the row of a box that is no longer hidden takes its height from CSS, and at hydration the app
reads the box and marks its question open. Two things keep this working. Do not hide a closed answer with
`content-visibility: hidden` in CSS: Chromium then never searches the text, also after the attribute is added.
Do not put `transition-all` on the questions: Firefox looks for the text while the page is still taking its
styles, and questions that change size afterwards leave the answer outside the window.
`e2e/prerendered-page.spec.ts` holds this with text fragments, on a page that is open and on first loads with
the scripts on time and late.

`npm run build` renders the public pages to HTML at build time, and the browser hydrates them.
It runs three steps: `vite build` (the client), `vite build --ssr src/entry-server.tsx --outDir dist-ssr`
(the renderer, never shipped: the Dockerfile copies `dist/` only) and `node scripts/prerender.mjs`.

- `src/entry-server.tsx` exports `render(url, language)`, which returns the HTML of one route as a
  signed-out visitor sees it in that language and the default theme. It rejects when React reports any error, a
  failure inside a Suspense boundary included, so a broken page fails the build instead of shipping
  its loader. `pageMeta(path, language)` returns the texts of a public route outside the app: the title and
  the description, built from the same i18n keys and the same `documentTitle()` rule the page uses at
  runtime, the skip link and the text of the preview picture. `App.tsx` exports
  `AppWithRouter`, the same tree with the router passed in, so the server can use a static one.
- `src/seo/publicRoutes.ts` lists the routes that need no login, with the keys of their title and
  description. A route added there gets a prerendered page, and `tests/seo/page-titles.test.tsx`
  fails when its title differs from the one the page sets in a browser. The 404 page gets the same
  check through `notFoundMeta()`, but it is not in `publicRoutes`, which would list it for indexing.
- `scripts/prerender.mjs` takes the built `dist/index.html` as the template and renders the routes one
  after another, because `render` shares an i18n instance and a query client between calls. Each page
  gets its HTML inside `#root` and its own `<title>`, description, `og:` and `twitter:` text (the
  preview picture's `og:image:alt` among them), a canonical link and `og:url` on
  `https://www.becomify.app`. Its root is
  `<div id="root" data-route="/about">`, the route the HTML was rendered for. It writes
  `dist/index.html` for `/` and `dist/<path>/index.html` for the rest, and the same pages in Czech as
  `index.cs.html` beside them, with the same canonical link. A page says its language on `<html>`, in
  `lang` and `data-page-language`. It fails the build on an empty
  root, a `<script>` in the rendered HTML or a render error. It also writes two pages that are not
  routes and are not indexed. `dist/spa.html` is the template with
  `<meta name="robots" content="noindex" />` and an empty root, the page nginx serves for the routes
  behind a login. `dist/404.html` is the not-found page (`render(notFoundPath)`), with its own title,
  the noindex tag, no canonical link and no `data-route`.
- `nginx.conf` serves a request from `dist/` as `$uri`, then as the page of that route, and answers 404
  otherwise, with `404.html` as the body, so a crawler never meets a soft 404. A short allowlist of
  the routes behind a login (`/login`, `/register`, `/forgot-password`, `/reset-password`,
  `/verify-email`, `/projects`, `/projects/<id>`, `/profile`, `/onboarding`, with or without a
  trailing slash) gets `spa.html` with status 200. The asset location comes first and wins for any
  path with an asset extension, so a missing `/assets/x.js` is a 404. The HTML sends
  `Cache-Control: no-cache`, except the 404 page, where `expires` does nothing. Trying the directory
  itself (`$uri/`) would answer `/about` with a redirect to the container's port 8080. The 404
  page and the app routes set no `add_header` of their own, so they get the server-level security
  headers; the asset location repeats them, because a location with its own `add_header` stops
  inheriting.
- nginx also chooses the language of a public page: by the cookie `become_language`, then by the first
  of the two languages in `Accept-Language`, then English. A crawler sends neither and gets English.
  The answer names both headers in `Vary`. The two files of a page have dates one second apart in the
  image (`Dockerfile`), so a browser is never told that its copy in the other language still holds.
  The language switcher writes the cookie, which ends with the browser session. The choice itself
  stays in `localStorage`. When it differs from the first page of a later session, the app draws that
  page anew and writes the cookie again. A visitor with nothing in `localStorage` gets no cookie for
  looking at a page. An earlier build may have stored a detected language there, and that counts as a
  choice. `tests/shared/reader_languages.json` lists what browsers send, and both nginx
  (`check-prerender.sh --docker`) and the inline script of `index.html` are held to it.
- `tests/seo/routes-in-nginx.test.ts` reads the `<Route path>` values from `src/App.tsx` and the
  allowlist from `nginx.conf`. Each route must be either in `publicRoutes` or in the allowlist, never
  both, and neither list may hold a path `App.tsx` lacks. A route added to `App.tsx` alone fails
  there instead of shipping as a 404. The allowlist is case-sensitive, so `/Login` is a 404 for nginx,
  but the browser mounts fresh over the 404 page and the router, which ignores case, shows the page.
- `src/lib/mount.ts`, called from `src/main.tsx`, hydrates when `#root` has prerendered content, the
  page is in the language of the app and `data-route` equals the current path (a trailing slash ignored),
  and mounts a fresh tree otherwise. The 404 page is served at any unknown address, such as
  `/case-study/unknown`, which the router renders differently, so it has no `data-route` and always
  mounts fresh. So does a page in another language than the reader's: the pre-paint script
  keeps `#root` hidden then, until `RevealOnCommit` clears `lang-pending` after the first commit. The
  app over a Czech page starts once the Czech texts are there. When they do not load, the app is English
  and takes the place of the page in one frame.
- `src/lib/hydration.ts` holds a flag `mountApp` sets right before `hydrateRoot` and never
  clears: it says this page load started from server HTML. While it is set, the first render must
  match the server's HTML: `ThemeProvider` starts from its default theme
  and applies the stored one afterwards, inside `startTransition`. Updates that can arrive while a lazy
  page is still hydrating, such as the session probe in `AuthContext`, are transitions too, because a
  plain update makes React discard the server HTML of that page. The assistant's panel
  reads the session outside the page's Suspense boundary. React passes a new session on to a page that is
  not hydrated yet only when a component of its own stands around that boundary, which is `Entrances` in
  `src/App.tsx`. The copyright year in the
  footer is the one text allowed to differ (`suppressHydrationWarning`).
- A prerendered page can be read a second or two before its code is there. The inline script in
  `index.html` keeps the last click on a button from that time, and `src/lib/early-click.ts` makes it
  again once React holds the page. On a page that React draws anew, a click on the language button is
  left out when the page is in the wanted language by then. A link needs no help, because the browser follows it by itself.
- A small inline script in `index.html` runs before first paint. It adds the stored (or system) theme
  class to `<html>` and, when the page is not in the reader's language, a `lang-pending` class that
  `index.css` uses to hide `#root` until React has committed its first render (`RevealOnCommit` removes
  it; a CSS animation reveals the page after three seconds if the bundle never loads). For Czech readers it also starts the download of
  the Czech texts, whose address `scripts/prerender.mjs` writes on `<html>` as `data-czech-texts`, so
  they arrive together with the app and not after it. `nginx.conf` allows the script by its sha256
  hash, so editing the script means updating the hash there; `tests/integration/test_frontend_csp.py`
  checks it.

`scripts/ci/check-prerender.sh` checks a build: every public route has its file in both languages
with a non-empty root that names its route, its language, title, description, skip link, preview
picture text (`og:image:alt`, which in Czech must differ from the English one) and canonical link,
`spa.html` has the noindex tag and an empty root, `404.html` has its title, the English preview text,
the noindex tag, no canonical link and no `data-route`, every answer of the FAQ is in `/faq` in both languages,
in a box with `hidden="until-found"`, and every inline script of every built page has
its hash in the Content-Security-Policy. With `--docker` it also builds the image, runs it and
fetches `/`, `/about`, `/about/`, a case study and every app route of the nginx allowlist
(`/projects/123` for the project page, `/profile/` for the trailing slash), expecting status 200
with no redirect, the security headers, `no-cache` and the right page (the shell for the app
routes). It then fetches `/no-such-page` and `/case-study/unknown`, expecting status 404 with the
not-found page and the security headers, and `/assets/missing.js` and `/projects/x.js`, expecting
404 with the security headers and no app shell. It asks for `/about` once for every list of
languages and for the cookie, expecting the page in the right one and `Vary`, and once more with the date of an English
copy, expecting 304 for an English reader and the page for a Czech one. The script reads the app
routes from the allowlist line in `nginx.conf`, so a route added there is fetched too, and stops
with an error when it cannot read that line. CI runs both after the frontend build.

## Testing

Unit tests live in `tests/` and run under Vitest with happy-dom. The subdirectories are
`components`, `contexts`, `data`, `hooks`, `i18n`, `lib`, `pages`, `seo` and `ssr`, plus `factories` and
`support` for shared test data and test helpers, such as the hydration ones.

A unit test sends no network request. `tests/setup.ts` installs the guard in
`tests/support/network-guard.ts` over `fetch`, `XMLHttpRequest`, `WebSocket` and
`navigator.sendBeacon`, in the happy-dom and the node environment alike. A call that reaches it fails
with the URL in the message, and the attempt is recorded, so a test also fails when the code under
test swallowed the refusal. A test mocks a request with `vi.stubGlobal('fetch', vi.fn(...))`, and
likewise for `XMLHttpRequest` and `WebSocket`. `vi.stubGlobal` does not replace
`navigator.sendBeacon`, so use `vi.spyOn(navigator, 'sendBeacon').mockReturnValue(true)` there.
`vi.unstubAllGlobals()` brings the guard back after a `vi.stubGlobal`, `vi.restoreAllMocks()` after
a spy. The setup puts the guard back after every test, so a mock assigned to
`globalThis.fetch` does not leave its test, and a mock that must hold for a whole file goes in
`beforeEach`. A request recorded after the last test of a file fails the file. A test that triggers
the guard on purpose calls `takeBlockedRequests()` to clear the record, and
`tests/network-guard.test.ts` shows both sides.

`tests/ssr/entry-server.test.tsx` runs the server render in the node environment, with no DOM. The
hydration tests (`hydration.test.tsx`, and `hydration.reduced-motion.test.tsx` in a file of its own
because framer-motion reads that preference once per process) get their HTML from a separate Node
process, `tests/support/render-server-html.mjs`, which loads `src/entry-server.tsx` through Vite's SSR
loader. They put that HTML in the page, run `hydrateRoot` over it, and expect no recoverable error, no
console error and the server's own nodes still attached, for every public route in several browser
states and with the assistant flag on and off.

`npm run test:coverage` fails below these thresholds (`vitest.config.ts`): statements 98,
branches 95, functions 97, lines 98. `./scripts/ci/ci-local.sh fast` runs `npm run test:run`
and does not check them, while CI runs `npm run test:coverage`. Run the coverage command
before pushing a frontend change.

Playwright specs live in `e2e/`. The dev server for them runs over HTTPS, because the session
cookies carry the `__Host-` prefix. The specs register real users, so they need the API and a
database. `./scripts/ci/e2e-local.sh` starts PostgreSQL in Docker and the API, then runs them.
Each run takes its own free ports, and each checkout has its own database container, so two
checkouts do not test each other. In one checkout run one at a time. `E2E_PORT` (app) and
`E2E_API_PORT` (API) name the ports instead. Arguments after the mode go to Playwright:

```bash
./scripts/ci/e2e-local.sh playwright --project=firefox e2e/turnstile.spec.ts
```

A bare `npx playwright test` serves the app on 8080 and refuses a server that is already
there. Outside CI it also refuses an API on 8000 that it did not start, unless
`E2E_API_PORT=8000` names it.

The projects in `playwright.config.ts`:

- `chromium`, `firefox`, `webkit`: the functional specs.
- `wcag-audit`: the axe audit above.
- `visual-regression`: page screenshots of the landing hero, a case study and the
  project results charts, each in the light and dark theme, plus one 430 px light-theme
  shot of the results card (the triangle on a narrow screen).
- `docs-screenshots`: illustrations for the documentation site, not a check. It overwrites
  the tracked images in `docs/user/img/`, so name the project with `--project=` and do not
  rely on a bare `npm run test:e2e`.

`e2e/page-chunk.spec.ts` and `e2e/turnstile.spec.ts` do not use the dev server: the first needs
chunks, which the dev server does not make, and the second a build with a Turnstile site key. Each
builds the app into a temporary folder, once per browser, and serves that build
(`e2e/built-app.ts`). Neither needs an API:
```bash
npx playwright test page-chunk turnstile
```

CI repeats a failed test up to two times. A functional or `wcag-audit` test that passes only on a
retry leaves its shard green: the run shows a warning with the test, the browser and the first line
of the error, the job's summary lists all of them, and the shard uploads its HTML report as
`playwright-flaky-<shard>`. In Firefox and WebKit the report holds the trace of the attempt that
failed; in Chromium, where tracing every attempt is slow, it holds that attempt's screenshot and
the trace of the retry. Treat the warning as a bug in the test or in the app.
`scripts/ci/check_e2e_report.py` prints it.

The visual baselines live in `e2e/visual-regression.spec.ts-snapshots/`. The committed ones are
Linux renders (`*-linux.png`), and git ignores `*-darwin.png` (`frontend/.gitignore`). A render from a
Mac does not match what CI compares against, so do not regenerate them locally. After an
intended change of a page, render the new images on the CI runner with the
`regen-snapshots.yml` workflow instead. The comparison is exact (`maxDiffPixels: 0` and
`threshold: 0` in `playwright.config.ts`): any changed pixel fails the test, except one that
Playwright's comparator reads as anti-aliasing on an edge. Each test also changes one letter of a
word on its page and asserts that the shot no longer matches. CI fails the visual step when a test
passes only on a retry. The header of `.github/workflows/regen-snapshots.yml` lists the steps.
