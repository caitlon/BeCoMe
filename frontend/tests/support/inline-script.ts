import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/**
 * Runs the inline script of index.html against the browser state that a test has set up. It runs before
 * the bundle, so it cannot be imported.
 */
export function runInlineScript(): void {
  const html = readFileSync(resolve(import.meta.dirname, "../../index.html"), "utf-8");
  const inline = [...html.matchAll(/<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g)];
  if (inline.length !== 1) throw new Error(`index.html has ${inline.length} inline scripts, not one`);
  new Function(inline[0][1])();
}
