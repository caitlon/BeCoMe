// How long a first visitor on a slow connection waits until they can read the heading of a page and
// until the page answers. The kilobytes of `npm run size` do not show it: text can be in the HTML
// and still be invisible.
//
//   npm run first-read -- https://www.becomify.app            medians of three visits
//   npm run first-read -- http://localhost:3000 / /about      only these pages
//
// Every visit has an empty cache and the "Slow 4G" of the browser's developer tools. The heading
// counts as readable once it is more than half opaque. Only a build shows real numbers: the dev
// server sends hundreds of files.
import { chromium } from "@playwright/test";

const SLOW_4G = { offline: false, latency: 562.5, downloadThroughput: 180_000, uploadThroughput: 84_375 };
const VISITS = 3;

const median = (numbers) => [...numbers].sort((a, b) => a - b)[Math.floor(numbers.length / 2)];

/** Runs in the page from its first moment and looks at the heading in every frame. */
function watchHeading() {
  window.firstRead = {};
  const look = () => {
    // While this class is on, a Czech visitor waits for Czech, and the heading under it is English.
    const waiting = document.documentElement.classList.contains("lang-pending");
    const heading = waiting ? null : document.querySelector("#root h1");
    if (heading?.getClientRects().length && getComputedStyle(heading).visibility === "visible") {
      let opacity = 1;
      for (let node = heading; node; node = node.parentElement) opacity *= Number(getComputedStyle(node).opacity);
      if (opacity > 0.5) window.firstRead.readable ??= performance.now();
    }
    const button = document.querySelector("nav button");
    if (button && Object.keys(button).some((key) => key.startsWith("__reactProps"))) {
      window.firstRead.answers ??= performance.now();
    }
    if (!window.firstRead.readable || !window.firstRead.answers) requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
}

async function visit(browser, address, language) {
  const context = await browser.newContext({ locale: language === "cs" ? "cs-CZ" : "en-US" });
  try {
    const page = await context.newPage();
    await page.addInitScript(watchHeading);
    const session = await context.newCDPSession(page);
    await session.send("Network.enable");
    await session.send("Network.emulateNetworkConditions", SLOW_4G);
    await page.goto(address, { waitUntil: "commit", timeout: 60_000 });
    await page.waitForFunction(() => window.firstRead?.readable && window.firstRead.answers, null, { timeout: 60_000 });
    return await page.evaluate(() => window.firstRead);
  } finally {
    await context.close();
  }
}

const [origin, ...pages] = process.argv.slice(2);
if (!origin) {
  console.error("Usage: npm run first-read -- <origin> [page ...]");
  process.exit(2);
}

const browser = await chromium.launch();
const rows = [];
for (const language of ["en", "cs"]) {
  for (const page of pages.length > 0 ? pages : ["/", "/about", "/faq", "/login"]) {
    const address = new URL(page, origin).href;
    const visits = await Promise.all(Array.from({ length: VISITS }, () => visit(browser, address, language)));
    const seconds = (name) => Number((median(visits.map((times) => times[name])) / 1000).toFixed(1));
    rows.push({ page: `${language} ${page}`, "readable, s": seconds("readable"), "answers, s": seconds("answers") });
  }
}
await browser.close();
console.table(rows);
