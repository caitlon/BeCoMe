import { useTranslation } from "react-i18next";
import { TableCell } from "@/components/ui/table";
import { cn } from "@/lib/utils";

/** An empty table cell: a dash to look at, words for a screen reader. */
export const NoDataCell = ({ className }: { className?: string }) => {
  const { t } = useTranslation();

  return (
    <TableCell className={cn("text-muted-foreground", className)}>
      <span aria-hidden="true">—</span>
      <span className="sr-only">{t("a11y.noDataAvailable")}</span>
    </TableCell>
  );
};
