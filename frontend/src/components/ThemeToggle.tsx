import { Moon, Sun } from "lucide-react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { useTheme } from "@/components/ThemeProvider"

export function ThemeToggle() {
  const { t } = useTranslation()
  const { resolvedTheme, setTheme } = useTheme()

  const toggleTheme = () => {
    // From the page and not from `resolvedTheme`, which follows it a moment later on a page that hydrates.
    setTheme(document.documentElement.classList.contains("dark") ? "light" : "dark")
  }

  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={toggleTheme}
      aria-label={resolvedTheme === "light" ? t("theme.switchToDark") : t("theme.switchToLight")}
      className="w-10 h-10 hover:bg-muted transition-colors duration-300"
    >
      <Sun className="icon-sm rotate-0 scale-100 transition-all dark:-rotate-90 dark:scale-0" />
      <Moon className="absolute icon-sm rotate-90 scale-0 transition-all dark:rotate-0 dark:scale-100" />
      <span className="sr-only">{t("theme.toggle")}</span>
    </Button>
  )
}