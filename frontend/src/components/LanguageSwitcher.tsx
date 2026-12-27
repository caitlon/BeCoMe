import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { useToast } from "@/hooks/use-toast";
import { chooseLanguage, prepareLanguage } from "@/i18n";

export function LanguageSwitcher() {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();

  const resolved = (i18n.resolvedLanguage ?? i18n.language).split("-")[0];
  const currentLang = resolved === "cs" ? "cs" : "en";
  const nextLang = currentLang === "en" ? "cs" : "en";

  // The Czech texts are a download. Asking for them as the pointer or the focus arrives makes the
  // switch itself quick.
  const prepare = () => prepareLanguage(nextLang);

  const toggleLanguage = async () => {
    await chooseLanguage(nextLang);
    if (i18n.resolvedLanguage !== nextLang) {
      toast({
        title: t("errorBoundary.title"),
        description: t("errors.languageNotLoaded"),
        variant: "destructive",
      });
    }
  };

  return (
    <Button
      variant="ghost"
      size="sm"
      onPointerEnter={prepare}
      onFocus={prepare}
      onClick={toggleLanguage}
      data-language={nextLang}
      className="h-10 px-3 hover:bg-muted transition-colors duration-300"
      aria-label={t("switchToLanguage", { code: currentLang.toUpperCase() })}
    >
      <span className="text-sm font-medium">
        {currentLang.toUpperCase()}
      </span>
    </Button>
  );
}
