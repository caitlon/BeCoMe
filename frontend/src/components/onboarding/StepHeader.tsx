import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import type { LucideIcon } from "lucide-react";
import { fadeInUp, fadeInUpAfter } from "@/lib/motion";

interface StepHeaderProps {
  readonly icon: LucideIcon;
  readonly titleKey: string;
  readonly descriptionKey: string;
}

export function StepHeader({ icon: Icon, titleKey, descriptionKey }: StepHeaderProps) {
  const { t } = useTranslation("onboarding");

  return (
    <>
      <motion.div
        initial={{ scale: 0 }}
        animate={{ scale: 1 }}
        transition={{ type: "spring", duration: 0.6 }}
        className="w-16 h-16 rounded-full bg-primary/10 flex items-center justify-center mb-6 low:hidden"
      >
        <Icon className="icon-lg text-primary" />
      </motion.div>

      <motion.h2
        {...fadeInUp}
        className="text-section-title mb-2 text-center"
      >
        {t(titleKey)}
      </motion.h2>

      <motion.p
        {...fadeInUpAfter(0.1)}
        className="text-muted-foreground text-center max-w-md mb-8"
      >
        {t(descriptionKey)}
      </motion.p>
    </>
  );
}
