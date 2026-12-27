import { HttpError } from "@/lib/errors";

export const REDACTED = "[redacted]";

/**
 * What the engines, the libraries and this app write into the message of an error, without the
 * value they put beside it. A message is rebuilt from these texts alone, so nothing else of it can
 * leave the browser. Cutting out what stands in quotation marks would not do: Firefox writes
 * `URL constructor: Jana is not a valid URL.` and Chromium `Failed to parse URL from Jana`.
 *
 * A text that is missing here costs the report its message and nothing else: the class of the
 * error, its stack and its breadcrumbs stay.
 */
const KNOWN_TEXTS = [
  // This app. A test reads the source and fails on a text that is missing here and stands in
  // `new Error(...)` or its like.
  "A full page of the project list has no cursor",
  "Network request failed",
  "No Turnstile token: failed",
  "No Turnstile token: late",
  "Root element not found",
  "The Czech texts took too long",
  "The connection broke while the answer was streaming",
  "The project list is too long to read",
  "The stream carried a malformed",
  "The stream carried an event that is not valid JSON",
  "The stream ended before it completed",
  "Turnstile script failed to load",
  "Turnstile script loaded without defining window.turnstile",
  "useAuth must be used within an AuthProvider",
  // A chunk of a page or a request that did not arrive.
  "Failed to fetch dynamically imported module",
  "Importing a module script failed",
  "Unable to preload CSS",
  "error loading dynamically imported module",
  "is not a valid JavaScript MIME type",
  "Failed to fetch",
  "Load failed",
  "NetworkError when attempting to fetch resource",
  "The network connection was lost",
  "network error",
  "Fetch is aborted",
  "The operation timed out",
  "The operation was aborted",
  "The user aborted a request",
  "signal timed out",
  "signal is aborted without reason",
  // An answer that is not the JSON it should be: Chromium, Firefox, WebKit.
  "Bad Unicode escape in JSON",
  "Bad control character in string literal in JSON",
  "Bad escaped character in JSON",
  "Expected double-quoted property name in JSON",
  "Expected property name",
  "Exponent part is missing a number in JSON",
  "No number after minus sign in JSON",
  "Unexpected end of JSON input",
  "Unexpected non-whitespace character after JSON",
  "Unexpected number in JSON",
  "Unexpected string in JSON",
  "Unexpected token",
  "Unterminated fractional number in JSON",
  "Unterminated string in JSON",
  "after array element in JSON",
  "after property name in JSON",
  "after property value in JSON",
  "is not valid JSON",
  "are not allowed in JSON",
  "JSON.parse: bad control character in string literal",
  "JSON.parse: end of data",
  "JSON.parse: expected",
  "JSON.parse: unexpected character",
  "JSON.parse: unexpected end of data",
  "JSON.parse: unexpected non-whitespace character",
  "JSON.parse: unterminated string",
  "JSON Parse error: Expected",
  "JSON Parse error: Unable to parse JSON string",
  "JSON Parse error: Unexpected EOF",
  "JSON Parse error: Unexpected identifier",
  "JSON Parse error: Unrecognized token",
  "JSON Parse error: Unterminated string",
  // An address.
  "Failed to parse URL",
  "Invalid URL",
  "URL is not valid or contains user credentials",
  "cannot be parsed as a URL",
  "is not a valid URL",
  // A value of another kind than the code expects.
  "Cannot read properties of null",
  "Cannot read properties of undefined",
  "Cannot set properties of null",
  "Cannot set properties of undefined",
  "can't access property",
  "is not an object",
  "null is not an object",
  "undefined is not an object",
  "is null",
  "is undefined",
  "is not a function",
  "is not iterable",
  "to be a function",
  "Can't find variable",
  "is not defined",
  "before initialization",
  "Assignment to constant variable",
  "Attempted to assign to readonly property",
  "invalid assignment to const",
  "Converting circular structure to JSON",
  "JSON.stringify cannot serialize cyclic structures",
  "cyclic object value",
  "Maximum call stack size exceeded",
  "too much recursion",
  "Invalid array length",
  "invalid array length",
  "Invalid Date",
  "Invalid time value",
  "invalid date",
  "Invalid language tag",
  "invalid language tag",
  "Invalid time zone",
  "invalid time zone",
  "URI malformed",
  "malformed URI sequence",
  // The page: another hand in it (a translator, an extension), a selector, the storage.
  "Failed to execute 'insertBefore' on 'Node'",
  "Failed to execute 'removeChild' on 'Node'",
  "Node.insertBefore",
  "Node.removeChild",
  "is not a child of this node",
  "The object can not be found here",
  "is not a valid selector",
  "String contains an invalid character",
  "The string contains invalid characters",
  "The string did not match the expected pattern",
  "could not be cloned",
  "can not be cloned",
  "exceeded the quota",
  "The quota has been exceeded",
  "The operation is insecure",
  "BroadcastChannel is closed",
  "Channel is closed",
  "is no longer, usable",
  "ResizeObserver loop",
  "Script error",
  // The libraries.
  "No QueryClient set",
  "No mutationFn found",
  "Missing queryFn",
  "data is undefined",
  "may be used only in the context of",
  "must be used within",
  // What the SDK writes for a thrown thing that is no error.
  "No error message",
  "Non-Error promise rejection captured",
  "captured as exception",
  "captured as promise rejection",
];

/** The number stands for the text, and the address behind it carries the values. */
const REACT_ERROR = /Minified React error #\d+/;

/** The known texts in a message, in their order, or `[redacted]` when it holds none. */
export function knownText(message: string): string {
  const react = REACT_ERROR.exec(message);
  if (react) return react[0];

  const found = KNOWN_TEXTS.filter((text) => message.includes(text));
  const whole = found.filter((text) => !found.some((other) => other !== text && other.includes(text)));
  if (whole.length === 0) return REDACTED;
  whole.sort((a, b) => message.indexOf(a) - message.indexOf(b));
  return whole.join(" [...] ");
}

/** An error with its causes and the errors it groups, as deep as the SDK follows them. */
function* withCauses(error: unknown, depth = 0): Generator<Error> {
  if (!(error instanceof Error) || depth > 5) return;
  yield error;
  const { cause, errors } = error as Error & { cause?: unknown; errors?: unknown };
  yield* withCauses(cause, depth + 1);
  if (Array.isArray(errors)) for (const each of errors) yield* withCauses(each, depth + 1);
}

/**
 * What a report may say in place of an error's message. The message of a refused request is the
 * server's, so its status stands in for it. `caught` is the error the report is about.
 */
export function reportText(message: string, caught?: unknown): string {
  for (const error of withCauses(caught)) {
    if (error instanceof HttpError && error.message === message) return `HTTP ${error.status}`;
  }
  return knownText(message);
}
