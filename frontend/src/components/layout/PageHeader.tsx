import { m as motion } from "framer-motion";

import { cn } from "@/lib/utils";

interface PageHeaderProps {
  readonly title: string;
  readonly description?: string;
  /** Meta row under the description: badges, actions, and a back link. */
  readonly children?: React.ReactNode;
}

/**
 * The h1 block for pages inside the app. Public pages use HeroSection instead,
 * which carries the larger marketing scale and its own tinted band.
 */
export function PageHeader({ title, description, children }: PageHeaderProps) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      className="mb-8"
    >
      <h1 className={cn("text-app-title wrap-anywhere", description || children ? "mb-2" : undefined)}>
        {title}
      </h1>
      {description && <p className="text-muted-foreground mb-4 wrap-anywhere">{description}</p>}
      {children}
    </motion.div>
  );
}
