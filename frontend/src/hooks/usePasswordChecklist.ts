import { useId } from "react";

import { getPasswordRequirements } from "@/lib/validation";

/** The checklist is shown only while a typed password still misses a requirement. */
export function usePasswordChecklist(password: string, t: (key: string) => string) {
  const id = useId();
  const requirements = getPasswordRequirements(password, t);
  const shown = !!password && !requirements.every((req) => req.met);
  return { id, requirements, shown };
}
