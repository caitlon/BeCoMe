#!/usr/bin/env bash
set -euo pipefail

# Checks that the frontend build prerenders the public pages and that nginx serves them.
#
# The build (`npm run build` in frontend/) renders every public route to dist/<route>/index.html
# in English and to dist/<route>/index.cs.html in Czech, and writes dist/spa.html, the empty shell for the routes behind a login, and dist/404.html,
# the not-found page (see frontend/scripts/prerender.mjs). The route list and the expected
# titles come from the build's own renderer (frontend/dist-ssr), so a route added to the app
# is checked without touching this script. The app routes come from the allowlist line of
# frontend/nginx.conf, and the script stops when that line is missing, doubled, empty or holds
# a pattern it does not know.
#
# Build checks (always):
#   - every public route has its file in both languages, with a non-empty root that names its
#     route (data-route), its language on <html>, its own title, description, skip link,
#     preview picture text (og:image:alt) and canonical link, and no robots tag. The Czech preview
#     text must differ from the English one;
#   - spa.html has the noindex tag and an empty root;
#   - 404.html has a non-empty root with no data-route, the not-found title, the English preview
#     picture text, the noindex tag and no canonical link;
#   - every answer of the FAQ's locale file is in the text of /faq's root, in both languages,
#     because a closed answer has to be there for search engines and a reader without JavaScript,
#     and in a box with hidden="until-found", because a link to its text has to open it before the
#     app is there. The script stops when a locale file holds no answer;
#   - every inline script in every built page has its sha256 in each Content-Security-Policy
#     of frontend/nginx.conf, because a script the policy does not allow is blocked silently.
#
# Image checks (--docker): builds the frontend image, runs it, and fetches pages over HTTP to
# prove that nginx answers without a redirect, with the security headers, with no version in the
# Server header, with no-cache on the HTML, the prerendered page for a public route, the shell
# for each app route of the nginx allowlist (with a number in place of a project id) and for
# /profile/ with its trailing slash, a real 404 with the not-found page for an unknown path and an
# unknown case study, and a plain 404 with the security headers for a missing asset, also one
# under an allowlisted prefix (/projects/x.js), and a real 404 for an allowlisted route, a project
# id, a prerendered page and an asset path followed by a newline (/login%0A, /projects%0A,
# /projects/abc%0A, /privacy%0A, /assets/missing.js%0A). A public page comes in the language of the
# cookie, then of the browser's list (tests/shared/reader_languages.json), and names both in Vary;
# no other answer does. The container and the image are removed
# afterwards.
#
# Usage (after `cd frontend && npm run build`):
#   ./scripts/ci/check-prerender.sh
#   ./scripts/ci/check-prerender.sh --docker

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FRONTEND="$PROJECT_ROOT/frontend"
DIST="$FRONTEND/dist"
NGINX_CONF="$FRONTEND/nginx.conf"
ORIGIN="https://www.becomify.app"

DOCKER=false
case "${1:-}" in
  "") ;;
  --docker) DOCKER=true ;;
  *) echo "Usage: $0 [--docker]" >&2; exit 2 ;;
esac

if [ ! -f "$DIST/index.html" ] || [ ! -f "$FRONTEND/dist-ssr/entry-server.js" ]; then
  echo "error: no build found -- run 'npm run build' in frontend/ first" >&2
  exit 2
fi

WORK="$(mktemp -d)"
FAILURES=0
CONTAINER=""
IMAGE=""

cleanup() {
  if [ -n "$CONTAINER" ]; then docker rm -f "$CONTAINER" > /dev/null 2>&1 || true; fi
  if [ -n "$IMAGE" ]; then docker rmi -f "$IMAGE" > /dev/null 2>&1 || true; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1" >&2; FAILURES=$((FAILURES + 1)); }

# Every public route in both languages with the texts that prerender.mjs writes into its page
# (HTML-escaped), one "route<TAB>language<TAB>title<TAB>description<TAB>skip link<TAB>preview picture
# text" per line.
ROUTES="$WORK/routes.tsv"
NOT_FOUND_TITLE_FILE="$WORK/not-found-title.txt"
if ! node --input-type=module -e '
  const { publicRoutes, pageMeta, notFoundMeta } = await import(process.argv[1]);
  const { writeFileSync } = await import("node:fs");
  const escapeHtml = (text) =>
    text
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll("\"", "&quot;")
      .replaceAll("\u0027", "&#39;");
  const lines = [];
  for (const route of publicRoutes) {
    for (const language of ["en", "cs"]) {
      const { title, description, skipLink, imageAlt } = await pageMeta(route, language);
      lines.push([route, language, ...[title, description, skipLink, imageAlt].map(escapeHtml)].join("\t"));
    }
  }
  writeFileSync(process.argv[2], lines.join("\n") + "\n");
  writeFileSync(process.argv[3], escapeHtml((await notFoundMeta()).title));
' "$FRONTEND/dist-ssr/entry-server.js" "$ROUTES" "$NOT_FOUND_TITLE_FILE" 2> "$WORK/routes.err"; then
  echo "error: could not load the renderer frontend/dist-ssr/entry-server.js:" >&2
  cat "$WORK/routes.err" >&2
  exit 2
fi
[ "$(grep -c . "$ROUTES")" -gt 0 ] || { echo "error: the renderer listed no public routes" >&2; exit 2; }
NOT_FOUND_TITLE="$(cat "$NOT_FOUND_TITLE_FILE")"

# The paths of the nginx allowlist, one per line, with a number in place of a project id. Read in
# every run, so a config this script cannot read fails without building the image.
APP_ROUTES="$WORK/app-routes.txt"
node --input-type=module -e '
  const { readFileSync, writeFileSync } = await import("node:fs");
  const stop = (reason) => {
    console.error(`error: ${reason}`);
    process.exit(2);
  };
  const conf = readFileSync(process.argv[1], "utf8");
  const lines = [...conf.matchAll(/^[ \t]*location[ \t]+~[ \t]+\^\/\((.*)\)\/\?\\z\s*\{/gm)];
  if (lines.length === 0) stop("frontend/nginx.conf has no allowlist location line");
  if (lines.length > 1) stop(`frontend/nginx.conf has ${lines.length} allowlist location lines`);
  const [, allowlist] = lines[0];
  if (allowlist === "") stop("the allowlist in frontend/nginx.conf is empty");
  const paths = allowlist.split("|").map((entry) => {
    const path = entry.replaceAll("[^/\\s]+", "123");
    if (!/^[A-Za-z0-9_-]+(\/[A-Za-z0-9_-]+)*$/.test(path)) {
      stop(`the allowlist in frontend/nginx.conf has an entry this script does not know: "${entry}"`);
    }
    return `/${path}`;
  });
  writeFileSync(process.argv[2], paths.join("\n") + "\n");
' "$NGINX_CONF" "$APP_ROUTES" || exit 2

# page_file <route> <language>
page_file() {
  local name="index.html"
  if [ "$2" != "en" ]; then name="index.$2.html"; fi
  echo "$DIST${1%/}/$name"
}

title_for() {
  awk -F'\t' -v route="$1" '$1 == route && $2 == "en" { print $3 }' "$ROUTES"
}

# An empty root, with or without attributes (a prerendered page has data-route on it).
has_empty_root() { grep -qE '<div id="root"[^>]*></div>' "$1"; }

echo "=== Prerender build check ($(wc -l < "$ROUTES" | tr -d ' ') public pages) ==="

ENGLISH_IMAGE_ALT="$(awk -F'\t' '$2 == "en" { print $6; exit }' "$ROUTES")"

while IFS=$'\t' read -r route language title description skip_link image_alt; do
  file="$(page_file "$route" "$language")"
  if [ ! -f "$file" ]; then
    fail "$route ($language): $file does not exist"
    continue
  fi
  problems=""
  if has_empty_root "$file"; then problems="$problems empty-root"; fi
  grep -qF "<div id=\"root\" data-route=\"$route\">" "$file" || problems="$problems data-route"
  grep -qF "<html lang=\"$language\" data-page-language=\"$language\"" "$file" || problems="$problems language"
  grep -qF "class=\"skip-to-content\">$skip_link</a>" "$file" || problems="$problems skip-link"
  grep -qF "<title>$title</title>" "$file" || problems="$problems title"
  grep -qF "<meta name=\"description\" content=\"$description\" />" "$file" || problems="$problems description"
  if ! grep -qF "<meta property=\"og:image:alt\" content=\"$image_alt\" />" "$file" \
    || { [ "$language" != "en" ] && [ "$image_alt" = "$ENGLISH_IMAGE_ALT" ]; }; then
    problems="$problems image-alt"
  fi
  grep -qF "<link rel=\"canonical\" href=\"$ORIGIN$route\" />" "$file" || problems="$problems canonical"
  if grep -qF 'name="robots"' "$file"; then problems="$problems robots-tag"; fi
  if [ -n "$problems" ]; then fail "$route ($language):$problems"; else pass "$route ($language)"; fi
done < "$ROUTES"

if [ ! -f "$DIST/spa.html" ]; then
  fail "spa.html does not exist"
elif grep -qF '<meta name="robots" content="noindex" />' "$DIST/spa.html" && has_empty_root "$DIST/spa.html"; then
  pass "spa.html: noindex, empty root"
else
  fail "spa.html needs the noindex tag and an empty root"
fi

if [ ! -f "$DIST/404.html" ]; then
  fail "404.html does not exist"
else
  problems=""
  if has_empty_root "$DIST/404.html"; then problems="$problems empty-root"; fi
  if grep -qF 'data-route=' "$DIST/404.html"; then problems="$problems data-route"; fi
  grep -qF "<title>$NOT_FOUND_TITLE</title>" "$DIST/404.html" || problems="$problems title"
  grep -qF "<meta property=\"og:image:alt\" content=\"$ENGLISH_IMAGE_ALT\" />" "$DIST/404.html" || problems="$problems image-alt"
  grep -qF '<meta name="robots" content="noindex" />' "$DIST/404.html" || problems="$problems noindex"
  if grep -qF 'rel="canonical"' "$DIST/404.html"; then problems="$problems canonical"; fi
  if [ -n "$problems" ]; then fail "404.html:$problems"; else pass "404.html: not-found title, noindex, no canonical, no data-route"; fi
fi

# The SHA-256 of each inline script, as the Content-Security-Policy writes it.
inline_hashes() {
  node --input-type=module -e '
    import { createHash } from "node:crypto";
    import { readFileSync } from "node:fs";
    const html = readFileSync(process.argv[1], "utf8");
    for (const match of html.matchAll(/<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g)) {
      console.log(createHash("sha256").update(match[1]).digest("base64"));
    }
  ' "$1"
}

csp_lines="$WORK/csp.txt"
grep 'add_header Content-Security-Policy' "$NGINX_CONF" > "$csp_lines" || true
[ -s "$csp_lines" ] || { echo "error: no Content-Security-Policy in $NGINX_CONF" >&2; exit 2; }

while IFS= read -r html_file; do
  rel="${html_file#"$DIST"/}"
  count=0
  while IFS= read -r hash; do
    [ -n "$hash" ] || continue
    count=$((count + 1))
    missing="$(grep -vcF "'sha256-$hash'" "$csp_lines" || true)"
    if [ "$missing" != "0" ]; then fail "$rel: inline script sha256-$hash is missing from $missing Content-Security-Policy line(s)"; fi
  done < <(inline_hashes "$html_file")
  if [ "$count" -eq 0 ]; then fail "$rel: no inline script found, the pre-paint script is gone"; fi
done < <(find "$DIST" -name '*.html' | sort)
if [ "$FAILURES" -eq 0 ]; then pass "inline scripts of every page are allowed by the Content-Security-Policy"; fi

for language in en cs; do
  file="$(page_file /faq "$language")"
  if [ ! -f "$file" ]; then
    fail "/faq ($language): $file does not exist"
    continue
  fi
  # What is wrong with each answer, one "category.question<TAB>reason" per line.
  node --input-type=module -e '
    const { readFileSync } = await import("node:fs");
    const [localeFile, pageFile] = process.argv.slice(1);
    const answers = Object.entries(JSON.parse(readFileSync(localeFile, "utf8"))).flatMap(([category, entries]) =>
      Object.entries(entries)
        .filter(([, entry]) => typeof entry.answer === "string")
        .map(([question, entry]) => [`${category}.${question}`, entry.answer]),
    );
    if (answers.length === 0) {
      console.error(`error: ${localeFile} holds no answer`);
      process.exit(2);
    }
    // The characters React escapes in a text.
    const entities = { amp: "&", lt: "<", gt: ">", quot: "\"", "#x27": "\u0027" };
    const page = readFileSync(pageFile, "utf8");
    const root = page.indexOf("<div id=\"root\"");
    const app = (root < 0 ? "" : page.slice(root)).replace(/<script[\s\S]*?<\/script>/g, "");
    const textOf = (html) =>
      html.replace(/<[^>]*>/g, "").replace(/&(amp|lt|gt|quot|#x27);/g, (_, name) => entities[name]);
    const text = textOf(app);
    // The text of each box: the one element inside a tag with the attribute.
    const boxed = [...app.matchAll(/<div\b[^>]*\shidden="until-found"[^>]*><div\b[^>]*>([^<]*)<\/div>/g)]
      .map(([, inside]) => textOf(inside));
    for (const [key, answer] of answers) {
      if (!text.includes(answer)) console.log(`${key}\tis not in the page`);
      else if (!boxed.includes(answer)) console.log(`${key}\tis not in a box with hidden="until-found"`);
    }
  ' "$FRONTEND/src/i18n/locales/$language/faq.json" "$file" > "$WORK/wrong-answers.txt" || exit 2
  while IFS=$'\t' read -r key reason; do
    fail "/faq ($language): the answer of $key $reason"
  done < "$WORK/wrong-answers.txt"
  if [ ! -s "$WORK/wrong-answers.txt" ]; then pass "/faq ($language): every answer is in the page"; fi
done

if [ "$DOCKER" = true ]; then
  echo ""
  echo "=== Prerender image check ==="
  IMAGE="become-frontend-prerender-check:$$"
  docker build --quiet -t "$IMAGE" "$FRONTEND" > /dev/null
  CONTAINER="$(docker run -d --rm -p 127.0.0.1::8080 "$IMAGE")"
  PORT="$(docker port "$CONTAINER" 8080/tcp | head -n 1 | sed 's/.*://')"
  BASE="http://127.0.0.1:$PORT"

  for _ in $(seq 1 30); do
    curl -s -o /dev/null --max-time 2 "$BASE/" && break
    sleep 1
  done

  # fetch <path> [curl options] -> sets STATUS, and leaves the headers and body in $WORK/headers and
  # $WORK/body.
  fetch() {
    local target="$BASE$1"
    shift
    STATUS="$(curl -s -o "$WORK/body" -D "$WORK/headers" -w '%{http_code}' --max-time 10 "$@" "$target" || true)"
  }

  # check_response <label> [expected status, 200 by default]
  check_response() {
    local label="$1" expected="${2:-200}" problems=""
    [ "$STATUS" = "$expected" ] || problems="$problems status-$STATUS"
    if grep -qi '^location:' "$WORK/headers"; then problems="$problems redirect"; fi
    grep -qi '^content-security-policy:' "$WORK/headers" || problems="$problems no-csp"
    if grep -qiE '^server:.*[0-9]' "$WORK/headers"; then problems="$problems server-version"; fi
    if [ "$expected" = "200" ]; then
      grep -qi '^cache-control: no-cache' "$WORK/headers" || problems="$problems cache-control"
    elif grep -qiE '^(cache-control|last-modified):' "$WORK/headers"; then
      # nginx's `expires` skips a 404, so the page has no cache header. Without a
      # Last-Modified either, a cache has no freshness to work from and revalidates.
      problems="$problems cache-header"
    fi
    if [ -n "$problems" ]; then fail "$label:$problems"; return 1; fi
  }

  case_study="$(awk -F'\t' '$1 ~ /^\/case-study\// { print $1; exit }' "$ROUTES")"
  for request in / /about /about/ "$case_study"; do
    fetch "$request"
    route="${request%/}"
    [ -n "$route" ] || route="/"
    title="$(title_for "$route")"
    if check_response "GET $request"; then
      if ! grep -qF "<title>$title</title>" "$WORK/body"; then
        fail "GET $request: the title is not \"$title\""
      elif grep -qF 'name="robots"' "$WORK/body"; then
        fail "GET $request: a public page carries a robots tag"
      else
        pass "GET $request: 200, prerendered \"$title\""
      fi
    fi
  done

  # check_language <expected> <label> [curl options]
  check_language() {
    local expected="$1" label="$2" problems=""
    shift 2
    fetch /about "$@"
    check_response "GET /about for $label" || return 0
    grep -qF "<html lang=\"$expected\" data-page-language=\"$expected\"" "$WORK/body" || problems="$problems language"
    grep -qiE '^vary:.*cookie, accept-language' "$WORK/headers" || problems="$problems vary"
    if [ -n "$problems" ]; then fail "GET /about for $label:$problems"; else pass "GET /about for $label: $expected"; fi
  }

  node --input-type=module -e '
    const { readFileSync } = await import("node:fs");
    for (const { header, page } of JSON.parse(readFileSync(process.argv[1], "utf8"))) {
      console.log(`${page}\t${header}`);
    }' "$PROJECT_ROOT/tests/shared/reader_languages.json" > "$WORK/readers.tsv"
  while IFS=$'\t' read -r expected header; do
    check_language "$expected" "the list \"$header\"" -H "Accept-Language: $header"
  done < "$WORK/readers.tsv"

  check_language cs "the cookie cs in an English browser" -H "Accept-Language: en" -b "become_language=cs"
  check_language en "the cookie en in a Czech browser" -H "Accept-Language: cs" -b "a=1; become_language=en"
  check_language cs "a cookie with another value in a Czech browser" -H "Accept-Language: cs" -b "become_language=de"

  # A browser asks with the date of its copy: a copy in the same language still holds, and one in the
  # other language never does, although both files come from one build.
  fetch /about -H "Accept-Language: en"
  modified="$(sed -n 's/^[Ll]ast-[Mm]odified: *//p' "$WORK/headers" | tr -d '\r')"
  for expected in "304 en" "200 cs"; do
    fetch /about -H "Accept-Language: ${expected#* }" -H "If-Modified-Since: $modified"
    if [ -n "$modified" ] && [ "$STATUS" = "${expected% *}" ]; then
      pass "GET /about (${expected#* }) with an English copy: $STATUS"
    else
      fail "GET /about (${expected#* }) with an English copy of \"$modified\": expected ${expected% *}, got $STATUS"
    fi
  done

  for expected in "200 /login" "404 /no-such-page" "200 /sitemap.xml" "200 /healthz"; do
    request="${expected#* }"
    fetch "$request" -H "Accept-Language: cs" -b "become_language=cs"
    if [ "$STATUS" != "${expected% *}" ]; then
      fail "GET $request: expected ${expected% *}, got $STATUS"
    elif grep -qiE '^vary:.*(cookie|accept-language)' "$WORK/headers"; then
      fail "GET $request: names the cookie or the list in Vary, although it has one language for all"
    else
      pass "GET $request: the same for every language"
    fi
  done

  # /profile/ is added by hand: the allowlist does not spell out the trailing slash it accepts.
  while IFS= read -r request; do
    fetch "$request"
    if check_response "GET $request"; then
      if has_empty_root "$WORK/body" && grep -qF '<meta name="robots" content="noindex" />' "$WORK/body"; then
        pass "GET $request: 200, the app shell with noindex"
      else
        fail "GET $request: expected the app shell (empty root, noindex)"
      fi
    fi
  done < <(cat "$APP_ROUTES"; echo /profile/)

  for request in /no-such-page /case-study/unknown; do
    fetch "$request"
    if check_response "GET $request" 404; then
      if grep -qF "<title>$NOT_FOUND_TITLE</title>" "$WORK/body" && grep -qF '<meta name="robots" content="noindex" />' "$WORK/body"; then
        pass "GET $request: 404, the not-found page"
      else
        fail "GET $request: expected the not-found page (title \"$NOT_FOUND_TITLE\", noindex)"
      fi
    fi
  done

  # A trailing newline (%0A decodes to \n) must not turn an unknown path into a known one: PCRE's
  # `$` would match before it, which is why the locations end in \z, and a project id holds no
  # whitespace. Covers the allowlist, a prerendered page and the asset location.
  for request in /login%0A /projects%0A /projects/abc%0A /privacy%0A /assets/missing.js%0A; do
    fetch "$request"
    if check_response "GET $request" 404; then
      if grep -qF "<title>$NOT_FOUND_TITLE</title>" "$WORK/body" && ! has_empty_root "$WORK/body"; then
        pass "GET $request: 404, the not-found page"
      else
        fail "GET $request: expected the not-found page (title \"$NOT_FOUND_TITLE\"), not the app shell"
      fi
    fi
  done

  # A missing asset is a real 404 too, with the security headers and never the app shell. The
  # second path sits under an allowlisted prefix: the asset location has to win over the allowlist.
  for request in /assets/missing.js /projects/x.js; do
    fetch "$request"
    if [ "$STATUS" = "404" ] && ! has_empty_root "$WORK/body" \
      && grep -qi '^content-security-policy:' "$WORK/headers"; then
      pass "GET $request: 404, security headers, no app shell"
    else
      fail "GET $request: expected 404 with the security headers and no app shell, got $STATUS"
    fi
  done
fi

echo ""
if [ "$FAILURES" -gt 0 ]; then
  echo "FAIL: $FAILURES problem(s)" >&2
  exit 1
fi
if [ "$DOCKER" = true ]; then
  echo "PASS: the build prerenders the public pages and the image serves them and answers 404 for the rest"
else
  echo "PASS: the build prerenders the public pages"
fi
