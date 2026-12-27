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
function NumberField({ mayBeNegative, onFocus, onBlur, ...props }: Readonly<NumberFieldProps>) {
  const read = useNumberReader();
  // The answer may need a point, and a decimal keypad has a comma alone where the phone's region
  // writes one.
  const asksAboutComma =
    props["aria-invalid"] === true && read(String(props.value ?? "")).fault === "maybeThousands";
  // What the field asked when it got the focus, null without the focus: the keyboard must not change
  // under the fingers.
  const [askedOnFocus, setAskedOnFocus] = useState<boolean | null>(null);
  const needsFullKeyboard = mayBeNegative || (askedOnFocus ?? asksAboutComma);

  return (
    <Input
      {...props}
      type="text"
      inputMode={needsFullKeyboard ? undefined : "decimal"}
      onFocus={(event) => {
        setAskedOnFocus(asksAboutComma);
        onFocus?.(event);
      }}
      onBlur={(event) => {
        setAskedOnFocus(null);
        onBlur?.(event);
      }}
    />
  );
}

export { NumberField };
