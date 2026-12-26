import type { NumberFault } from "@/lib/readNumber";

/** What a field says of each fault. The keys name their namespace, so any page's `t` takes them. */
export const NUMBER_FAULT_TEXTS: Record<NumberFault, string> = {
  empty: "common:number.required",
  notANumber: "common:number.notANumber",
  maybeThousands: "common:number.maybeThousands",
};
