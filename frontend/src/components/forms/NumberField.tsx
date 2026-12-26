import * as React from "react";

import { Input } from "@/components/ui/input";

interface NumberFieldProps extends Omit<React.ComponentProps<"input">, "type" | "inputMode"> {
  /** The decimal keypad of an iPhone has no minus, so such a field asks for none. */
  readonly mayBeNegative: boolean;
}

/**
 * A field for a number, which `readNumber` reads. No number input: browsers do not agree on how a
 * typed comma is read.
 */
function NumberField({ mayBeNegative, ...props }: Readonly<NumberFieldProps>) {
  return <Input {...props} type="text" inputMode={mayBeNegative ? undefined : "decimal"} />;
}

export { NumberField };
