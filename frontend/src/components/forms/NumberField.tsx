import * as React from "react";
import { useState } from "react";

import { Input } from "@/components/ui/input";
import { useNumberReader } from "./useNumberReader";

interface NumberFieldProps extends Omit<React.ComponentProps<"input">, "type" | "inputMode"> {
  /** The decimal keypad of an iPhone has no minus, so such a field asks for none. */
  readonly mayBeNegative: boolean;
}

/**
 * A field for a number, which `readNumber` reads. No number input: browsers do not agree on how a
 * typed comma is read.
 */
function NumberField({ mayBeNegative, onBlur, ...props }: Readonly<NumberFieldProps>) {
  const read = useNumberReader();
  const asksAboutComma =
    props["aria-invalid"] === true && read(String(props.value ?? "")).fault === "maybeThousands";
  // The answer may need a point, and a decimal keypad has a comma alone where the phone's region
  // writes one. Kept until the field is left: the keyboard must not change under the fingers.
  const [needsPoint, setNeedsPoint] = useState(false);
  if (asksAboutComma && !needsPoint) setNeedsPoint(true);

  return (
    <Input
      {...props}
      type="text"
      inputMode={mayBeNegative || needsPoint ? undefined : "decimal"}
      onBlur={(event) => {
        if (!asksAboutComma) setNeedsPoint(false);
        onBlur?.(event);
      }}
    />
  );
}

export { NumberField };
