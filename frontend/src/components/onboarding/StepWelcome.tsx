import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { Sparkles } from "lucide-react";
import { fadeInUp, fadeInUpAfter } from "@/lib/motion";

export function StepWelcome() {
  const { t } = useTranslation("onboarding");

  return (
    <div className="flex flex-col items-center justify-center text-center px-6 py-12 low:py-2">
      <motion.div
        initial={{ scale: 0, rotate: -180 }}
        animate={{ scale: 1, rotate: 0 }}
        transition={{ type: "spring", duration: 0.8 }}
        className="w-16 h-16 rounded-full bg-primary/10 flex items-center justify-center mb-8 low:hidden"
      >
        <Sparkles className="icon-lg text-primary" />
      </motion.div>

      <motion.h1
        {...fadeInUp}
        className="text-app-title mb-2"
      >
        {t("steps.welcome.title")}
      </motion.h1>

      <motion.p
        {...fadeInUpAfter(0.1)}
        className="text-lg text-primary font-medium mb-4"
      >
        {t("steps.welcome.subtitle")}
      </motion.p>

      <motion.p
        {...fadeInUpAfter(0.2)}
        className="text-muted-foreground max-w-md"
      >
        {t("steps.welcome.description")}
      </motion.p>
    </div>
  );
}
