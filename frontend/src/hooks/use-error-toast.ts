import { useTranslation } from "react-i18next";

import { useToast } from "@/hooks/use-toast";
import { describeError } from "@/lib/errorMessages";

export function useErrorToast() {
  const { t: tCommon } = useTranslation();
  const { toast } = useToast();

  return (error: unknown, title: string, fallback: string) => {
    toast({
      title,
      description: describeError(error, tCommon, fallback),
      variant: "destructive",
    });
  };
}
