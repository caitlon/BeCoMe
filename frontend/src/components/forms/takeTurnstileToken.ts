import { TurnstileUnfinishedError } from "@/lib/errors";

import type { TurnstileFieldHandle } from "./TurnstileField";

/**
 * The token for one request from a form's widget.
 *
 * A form keeps its field mounted for as long as it can be submitted. Should the handle
 * be missing all the same, this refuses, so that no request leaves without the token.
 */
export function takeTurnstileToken(field: TurnstileFieldHandle | null): Promise<string | null> {
  return field?.takeToken() ?? Promise.reject(new TurnstileUnfinishedError("failed"));
}
