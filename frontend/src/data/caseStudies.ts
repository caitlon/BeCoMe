import { FileText, Droplets, Globe, LucideIcon } from "lucide-react";

export interface ExpertOpinion {
  role: string;
  bestProposal: number;
  lowerLimit: number;
  upperLimit: number;
}

export interface LikertOpinion {
  role: string;
  value: number;
}

interface BaseCaseStudy {
  id: string;
  icon: LucideIcon;
  experts: number;
  scaleMin: number;
  scaleMax: number;
  scaleUnit: string;
  result: {
    bestCompromise: number;
    maxError: number;
  };
  hasNote?: boolean;
}

export interface IntervalCaseStudy extends BaseCaseStudy {
  dataType: "interval";
  opinions: ExpertOpinion[];
}

export interface LikertCaseStudy extends BaseCaseStudy {
  dataType: "likert";
  opinions: LikertOpinion[];
}

export type CaseStudy = IntervalCaseStudy | LikertCaseStudy;

export const caseStudies: CaseStudy[] = [
  {
    id: "budget",
    icon: FileText,
    experts: 22,
    dataType: "interval",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "CZK billion",
    opinions: [
      { role: "Chairman", bestProposal: 70, lowerLimit: 40, upperLimit: 90 },
      { role: "Deputy Chairman", bestProposal: 80, lowerLimit: 60, upperLimit: 90 },
      { role: "Deputy Minister of Interior", bestProposal: 90, lowerLimit: 60, upperLimit: 90 },
      { role: "Deputy Minister of Defence", bestProposal: 40, lowerLimit: 30, upperLimit: 40 },
      { role: "Deputy Minister of Foreign Affairs", bestProposal: 70, lowerLimit: 40, upperLimit: 90 },
      { role: "Deputy Minister of Finance", bestProposal: 45, lowerLimit: 30, upperLimit: 70 },
      { role: "Deputy Minister of Health", bestProposal: 60, lowerLimit: 40, upperLimit: 85 },
      { role: "Deputy Minister of Industry and Trade", bestProposal: 90, lowerLimit: 40, upperLimit: 90 },
      { role: "Deputy Minister of Transport", bestProposal: 50, lowerLimit: 40, upperLimit: 50 },
      { role: "Deputy Minister of Education", bestProposal: 40, lowerLimit: 15, upperLimit: 60 },
      { role: "Deputy Minister of Agriculture", bestProposal: 50, lowerLimit: 40, upperLimit: 70 },
      { role: "Deputy Minister of Labour", bestProposal: 50, lowerLimit: 10, upperLimit: 50 },
      { role: "Deputy Minister of Culture", bestProposal: 30, lowerLimit: 10, upperLimit: 40 },
      { role: "Deputy Minister of Justice", bestProposal: 40, lowerLimit: 10, upperLimit: 50 },
      { role: "Chairman of SSHR", bestProposal: 40, lowerLimit: 40, upperLimit: 40 },
      { role: "Police President", bestProposal: 50, lowerLimit: 50, upperLimit: 50 },
      { role: "Director of Fire Rescue Service", bestProposal: 40, lowerLimit: 30, upperLimit: 50 },
      { role: "Chief of General Staff of the ACR", bestProposal: 40, lowerLimit: 10, upperLimit: 45 },
      { role: "Director of NÚKIB", bestProposal: 40, lowerLimit: 10, upperLimit: 80 },
      { role: "Chief Hygienist", bestProposal: 30, lowerLimit: 10, upperLimit: 80 },
      { role: "Director of SZÚ", bestProposal: 50, lowerLimit: 30, upperLimit: 55 },
      { role: "Director of the Office of the Government", bestProposal: 60, lowerLimit: 60, upperLimit: 90 },
    ] as ExpertOpinion[],
    result: {
      bestCompromise: 48.03,
      maxError: 2.20,
    },
    hasNote: true,
  },
  {
    id: "pendlers",
    icon: Globe,
    experts: 22,
    dataType: "likert",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "agreement %",
    opinions: [
      { role: "Chairman", value: 75 },
      { role: "Deputy Chairman", value: 25 },
      { role: "Deputy Minister of Interior", value: 0 },
      { role: "Deputy Minister of Defence", value: 0 },
      { role: "Deputy Minister of Foreign Affairs", value: 100 },
      { role: "Deputy Minister of Finance", value: 50 },
      { role: "Deputy Minister of Health", value: 25 },
      { role: "Deputy Minister of Industry and Trade", value: 75 },
      { role: "Deputy Minister of Transport", value: 25 },
      { role: "Deputy Minister of Education", value: 25 },
      { role: "Deputy Minister of Agriculture", value: 0 },
      { role: "Deputy Minister of Labour", value: 75 },
      { role: "Deputy Minister of Culture", value: 50 },
      { role: "Deputy Minister of Justice", value: 75 },
      { role: "Chairman of SSHR", value: 25 },
      { role: "Police President", value: 50 },
      { role: "Director of Fire Rescue Service", value: 25 },
      { role: "Chief of General Staff of the ACR", value: 25 },
      { role: "Director of NÚKIB", value: 25 },
      { role: "Chief Hygienist", value: 0 },
      { role: "Director of SZÚ", value: 25 },
      { role: "Director of the Office of the Government", value: 25 },
    ] as LikertOpinion[],
    result: {
      bestCompromise: 30.68,
      maxError: 5.68,
    },
    hasNote: true,
  },
  {
    id: "floods",
    icon: Droplets,
    experts: 13,
    dataType: "interval",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "%",
    opinions: [
      { role: "Hydrologist 1", bestProposal: 42, lowerLimit: 37, upperLimit: 47 },
      { role: "Hydrologist 2", bestProposal: 50, lowerLimit: 42, upperLimit: 50 },
      { role: "Nature Protection Officer", bestProposal: 7, lowerLimit: 5, upperLimit: 9 },
      { role: "Risk Management Expert", bestProposal: 40, lowerLimit: 37, upperLimit: 48 },
      { role: "Land Use Planner", bestProposal: 8, lowerLimit: 6, upperLimit: 11 },
      { role: "Civil Service Rep", bestProposal: 8, lowerLimit: 5, upperLimit: 9 },
      { role: "Municipality 1", bestProposal: 38, lowerLimit: 33, upperLimit: 43 },
      { role: "Municipality 2", bestProposal: 8, lowerLimit: 5, upperLimit: 8 },
      { role: "Economist", bestProposal: 14, lowerLimit: 10, upperLimit: 20 },
      { role: "Rescue Coordinator", bestProposal: 45, lowerLimit: 40, upperLimit: 50 },
      { role: "Land Owner 1", bestProposal: 3, lowerLimit: 2, upperLimit: 4 },
      { role: "Land Owner 2", bestProposal: 0, lowerLimit: 0, upperLimit: 2 },
      { role: "Land Owner 3", bestProposal: 2, lowerLimit: 0, upperLimit: 3 },
    ] as ExpertOpinion[],
    result: {
      bestCompromise: 14.31,
      maxError: 5.97,
    },
  },
];
