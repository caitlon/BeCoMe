import { useId } from "react";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { FolderPlus } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { fadeInUp, stagger } from "@/lib/motion";
import { StepHeader } from "./StepHeader";

export function StepCreateProject() {
  const { t } = useTranslation("onboarding");
  const id = useId();

  return (
    <div className="flex flex-col items-center px-6 py-8 low:py-2">
      <StepHeader
        icon={FolderPlus}
        titleKey="steps.createProject.title"
        descriptionKey="steps.createProject.description"
      />

      <motion.div
        variants={stagger(0.1)}
        initial="initial"
        animate="animate"
        className="w-full max-w-md"
      >
        <Card>
          <CardContent className="pt-6 space-y-4">
            <motion.div variants={fadeInUp}>
              <Label htmlFor={`${id}-name`}>{t("steps.createProject.form.name")}</Label>
              <Input
                id={`${id}-name`}
                placeholder={t("steps.createProject.form.namePlaceholder")}
                className="mt-1"
                readOnly
              />
            </motion.div>

            <motion.div variants={fadeInUp}>
              <Label htmlFor={`${id}-description`}>{t("steps.createProject.form.description")}</Label>
              <Input
                id={`${id}-description`}
                placeholder={t("steps.createProject.form.descriptionPlaceholder")}
                className="mt-1"
                readOnly
              />
            </motion.div>

            <fieldset>
              <legend className="sr-only">{t("steps.createProject.form.scaleSettings")}</legend>
              <motion.div variants={fadeInUp} className="grid grid-cols-3 gap-3">
                <div>
                  <Label htmlFor={`${id}-min`} className="text-xs">
                    {t("steps.createProject.form.scaleMin")}
                  </Label>
                  <Input
                    id={`${id}-min`}
                    type="number"
                    placeholder="0"
                    className="mt-1 font-mono"
                    readOnly
                  />
                </div>
                <div>
                  <Label htmlFor={`${id}-max`} className="text-xs">
                    {t("steps.createProject.form.scaleMax")}
                  </Label>
                  <Input
                    id={`${id}-max`}
                    type="number"
                    placeholder="100"
                    className="mt-1 font-mono"
                    readOnly
                  />
                </div>
                <div>
                  <Label htmlFor={`${id}-unit`} className="text-xs">
                    {t("steps.createProject.form.scaleUnit")}
                  </Label>
                  <Input
                    id={`${id}-unit`}
                    placeholder={t("steps.createProject.form.unitPlaceholder")}
                    className="mt-1"
                    readOnly
                  />
                </div>
              </motion.div>
            </fieldset>

            <motion.p
              variants={fadeInUp}
              className="text-xs text-muted-foreground italic"
            >
              {t("steps.createProject.hint")}
            </motion.p>
          </CardContent>
        </Card>
      </motion.div>
    </div>
  );
}
