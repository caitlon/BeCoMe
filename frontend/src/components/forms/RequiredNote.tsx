import { useTranslation } from "react-i18next";

/** Says what the star in the labels below it means. */
function RequiredNote() {
  const { t } = useTranslation();

  return <p className="text-sm text-muted-foreground">{t("form.requiredNote")}</p>;
}

export { RequiredNote };
