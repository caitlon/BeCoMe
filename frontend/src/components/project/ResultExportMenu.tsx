import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useTheme } from "@/components/ThemeProvider";
import { Loader2, ChevronDown, Download, FileText, FileSpreadsheet } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api } from "@/lib/api";
import { downloadBlob } from "@/lib/download";
import { ProjectWithRole } from "@/types/api";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useToast } from "@/hooks/use-toast";
import { toSupportedLanguage } from "@/i18n";

interface ResultExportMenuProps {
  project: ProjectWithRole;
}

/** Result export (PDF / CSV) dropdown, rendered in the project header. */
export const ResultExportMenu = ({ project }: ResultExportMenuProps) => {
  const { t, i18n } = useTranslation("projects");
  const { resolvedTheme } = useTheme();
  const { toast } = useToast();
  const showError = useErrorToast();
  const [exporting, setExporting] = useState<"pdf" | "csv" | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  const handleExport = async (format: "pdf" | "csv") => {
    setExporting(format);
    try {
      const lang = toSupportedLanguage(i18n.language);
      // resolvedTheme, not theme: "system" is the reader's OS talking, and the
      // server has no way to resolve it.
      const blob = await api.exportProjectResult(project.id, format, lang, resolvedTheme);
      const slug =
        project.name
          .normalize("NFKD")
          .replace(/[\u0300-\u036f]/g, "")
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, "-")
          .replace(/^-|-$/g, "") || "project";
      downloadBlob(blob, `${slug}-results.${format}`);
      toast({ title: t("resultExport.success") });
    } catch (error) {
      showError(error, t("toast.error"), t("resultExport.error"));
    } finally {
      setExporting(null);
    }
  };

  return (
    <DropdownMenu open={menuOpen} onOpenChange={(open) => setMenuOpen(open && exporting === null)}>
      <DropdownMenuTrigger asChild>
        {/* Not disabled while exporting, which would drop the focus. */}
        <Button
          variant="outline"
          size="sm"
          aria-disabled={exporting !== null || undefined}
          className="aria-disabled:pointer-events-none aria-disabled:opacity-50"
        >
          {exporting === null ? (
            <Download className="mr-2 icon-sm" />
          ) : (
            <Loader2 className="mr-2 icon-sm animate-spin" />
          )}
          {exporting === null ? t("resultExport.button") : t("resultExport.exporting")}
          <ChevronDown className="ml-2 icon-sm" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onClick={() => void handleExport("pdf")}>
          <FileText className="mr-2 icon-sm" />
          {t("resultExport.pdf")}
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => void handleExport("csv")}>
          <FileSpreadsheet className="mr-2 icon-sm" />
          {t("resultExport.csv")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
