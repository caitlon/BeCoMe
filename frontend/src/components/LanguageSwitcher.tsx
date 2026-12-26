import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { useToast } from "@/hooks/use-toast";
import { chooseLanguage, prepareLanguage } from "@/i18n";

const languages = [
  { code: "en", name: "English" },
  { code: "cs", name: "Čeština" },
] as const;

export function LanguageSwitcher() {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();

  const resolved = (i18n.resolvedLanguage ?? i18n.language).split("-")[0];
  const currentLang = resolved === "cs" ? "cs" : "en";
  const nextLang = currentLang === "en" ? languages[1] : languages[0];

  // The Czech texts are a download. Asking for them as the pointer or the focus arrives makes the
  // switch itself quick.
  const prepare = () => prepareLanguage(nextLang.code);

  const toggleLanguage = async () => {
    await chooseLanguage(nextLang.code);
    if (i18n.resolvedLanguage !== nextLang.code) {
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
      data-language={nextLang.code}
      className="h-10 px-3 hover:bg-muted transition-colors duration-300"
      aria-label={t("switchToLanguage", { code: currentLang.toUpperCase(), language: nextLang.name })}
    >
      <span className="text-sm font-medium">
        {currentLang.toUpperCase()}
      </span>
    </Button>
  );
}
