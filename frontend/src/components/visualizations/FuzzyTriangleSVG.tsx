import { m as motion, useReducedMotion } from "framer-motion";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useMotionLoaded } from "@/components/Motion";

const triangleForms = [
  { points: "60,160 180,60 300,160", peak: { cx: 180, cy: 60 } },
  { points: "80,160 200,40 320,160", peak: { cx: 200, cy: 40 } },
  { points: "100,160 220,50 340,160", peak: { cx: 220, cy: 50 } },
];

const smoothTransition = {
  duration: 0.8,
  ease: [0.25, 0.1, 0.25, 1] as const,
};

export function FuzzyTriangleSVG() {
  const { t } = useTranslation();
  const prefersReducedMotion = useReducedMotion();
  const canMove = useMotionLoaded() && !prefersReducedMotion;
  const [currentForm, setCurrentForm] = useState(0);

  useEffect(() => {
    if (!canMove) return;

    const interval = setInterval(() => {
      setCurrentForm(prev => (prev + 1) % triangleForms.length);
    }, 2000);
    return () => clearInterval(interval);
  }, [canMove]);

  const current = triangleForms[currentForm];

  return (
    <svg
      viewBox="0 0 400 200"
      className="w-full max-w-2xl mx-auto"
      role="img"
      aria-labelledby="fuzzy-triangle-title fuzzy-triangle-desc"
    >
      <title id="fuzzy-triangle-title">{t("fuzzy.triangleVisualization")}</title>
      <desc id="fuzzy-triangle-desc">{t("a11y.triangleDesc")}</desc>
      <defs>
        <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
          <rect
            width="40"
            height="40"
            fill="none"
            stroke="currentColor"
            strokeOpacity="0.1"
            strokeWidth="0.5"
          />
        </pattern>
      </defs>
      <rect width="400" height="200" fill="url(#grid)" />
      
      <line 
        x1="40" y1="160" x2="360" y2="160" 
        stroke="currentColor" 
        strokeOpacity="0.3" 
        strokeWidth="1"
      />
      
      <line 
        x1="40" y1="160" x2="40" y2="20" 
        stroke="currentColor" 
        strokeOpacity="0.3" 
        strokeWidth="1"
      />
      
      <text x="40" y="180" className="fill-muted-foreground text-xs">{t("estimate.lower")}</text>
      <text x="180" y="180" className="fill-muted-foreground text-xs">{t("estimate.peak")}</text>
      <text x="320" y="180" className="fill-muted-foreground text-xs">{t("estimate.upper")}</text>
      <text x="20" y="30" className="fill-muted-foreground text-xs">{t("fuzzy.membershipFunction")}</text>
      
      {triangleForms.map((form, index) => (
        <polygon
          key={form.points}
          points={form.points}
          fill="none"
          stroke="currentColor"
          strokeOpacity={currentForm === index ? 0 : 0.15}
          strokeWidth="1"
          strokeDasharray="4,4"
          className="transition-all duration-300"
        />
      ))}
      
      <motion.polygon
        points={current.points}
        fill="currentColor"
        fillOpacity="0.08"
        stroke="currentColor"
        strokeWidth="2"
        initial={false}
        animate={{ 
          points: current.points,
        }}
        transition={smoothTransition}
      />
      
      <motion.circle
        r="4"
        fill="currentColor"
        initial={false}
        animate={{ 
          cx: current.peak.cx,
          cy: current.peak.cy,
        }}
        transition={smoothTransition}
      />
      
      <motion.line
        y1="160"
        stroke="currentColor"
        strokeWidth="1"
        strokeDasharray="2,2"
        strokeOpacity="0.4"
        initial={false}
        animate={{
          x1: current.peak.cx,
          x2: current.peak.cx,
          y2: current.peak.cy,
        }}
        transition={smoothTransition}
      />
    </svg>
  );
}
