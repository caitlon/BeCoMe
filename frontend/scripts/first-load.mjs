// The JavaScript a browser downloads to show a page to a first visitor, compressed with gzip:
// the entry file, the page's own chunk and everything the two import. A chunk that the app asks
// for once it runs, by itself or on a click, is not counted: the page does not wait for it.
// A Czech visitor needs the Czech texts on top, which have a line of their own.
//
//   npm run size              the sizes; exits with 1 when the landing page is over its limit
//   npm run size -- --parts   and what the landing page's JavaScript is made of
//
// It makes a production build in memory and writes nothing to disk. The build has error
// reporting and the assistant on, as the deployed ones do, with an address that is never used.
import path from "node:path";
import { gzipSync } from "node:zlib";
import { build } from "vite";

const LANDING_LIMIT_KB = 270;
const PAGES = ["Landing", "Login", "Projects", "ProjectDetail"];

const root = path.resolve(import.meta.dirname, "..");
process.chdir(root);
Object.assign(process.env, {
  NODE_ENV: "production",
  VITE_API_URL: "https://api.example.invalid/api/v1",
  VITE_APP_ENV: "prod",
  VITE_ASSISTANT_ENABLED: "true",
  VITE_SENTRY_DSN: "https://key@example.invalid/1",
  VITE_TURNSTILE_SITE_KEY: "",
});

const { output } = await build({ root, logLevel: "error", build: { write: false, reportCompressedSize: false } });
const chunks = new Map(output.filter((file) => file.type === "chunk").map((chunk) => [chunk.fileName, chunk]));
const entry = [...chunks.values()].find((chunk) => chunk.isEntry);

function withImports(fileName, found = new Set()) {
  const chunk = chunks.get(fileName);
  if (chunk && !found.has(chunk)) {
    found.add(chunk);
    for (const imported of chunk.imports) withImports(imported, found);
  }
  return found;
}

function chunksOf(page) {
  const own = [...chunks.values()].find((chunk) => chunk.facadeModuleId?.endsWith(`/src/pages/${page}.tsx`));
  if (!own) throw new Error(`The build has no chunk for the page ${page}`);
  return withImports(own.fileName, withImports(entry.fileName));
}

const kb = (bytes) => bytes / 1024;
const sum = (numbers) => numbers.reduce((total, number) => total + number, 0);
const gzipKb = (files) => kb(sum([...files].map((chunk) => gzipSync(chunk.code).length)));
const rawKb = (files) => kb(sum([...files].map((chunk) => Buffer.byteLength(chunk.code))));

console.log(`${"Page".padEnd(14)}${"gzip KB".padStart(9)}${"raw KB".padStart(9)}${"files".padStart(7)}`);
const rows = PAGES.map((page) => [page, chunksOf(page)]);
rows.push(["Czech texts", new Set([...chunks.values()].filter((chunk) => chunk.facadeModuleId?.endsWith("/src/i18n/cs.ts")))]);
for (const [name, files] of rows) {
  const columns = [gzipKb(files).toFixed(1).padStart(9), rawKb(files).toFixed(0).padStart(9), String(files.size).padStart(7)];
  console.log(name.padEnd(14) + columns.join(""));
}

/** The package a module comes from, or the folder of our own code it sits in. */
function partOf(id) {
  const [file] = id.replace(/^\0/, "").split("?");
  const installed = file.split("node_modules/").at(-1);
  if (installed !== file) return installed.split("/").slice(0, installed.startsWith("@") ? 2 : 1).join("/");
  return path.isAbsolute(file) ? path.relative(root, file).split("/").slice(0, 4).join("/") : file;
}

if (process.argv.includes("--parts")) {
  const parts = new Map();
  for (const chunk of chunksOf("Landing")) {
    for (const [id, module] of Object.entries(chunk.modules)) {
      parts.set(partOf(id), (parts.get(partOf(id)) ?? 0) + module.renderedLength);
    }
  }
  console.log("\nParts of the landing page, KB before minifying");
  for (const [part, bytes] of [...parts].sort((a, b) => b[1] - a[1]).slice(0, 30)) {
    console.log(`${kb(bytes).toFixed(0).padStart(6)}  ${part}`);
  }
}

const landing = gzipKb(chunksOf("Landing"));
if (landing > LANDING_LIMIT_KB) {
  console.error(
    `\nThe landing page needs ${landing.toFixed(1)} KB of JavaScript and the limit is ${LANDING_LIMIT_KB} KB. ` +
      "See what grew with `npm run size -- --parts`, and raise LANDING_LIMIT_KB in scripts/first-load.mjs " +
      "only when the page is worth the longer wait.",
  );
  process.exit(1);
}
