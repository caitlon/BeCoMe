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
  title: string;
  shortTitle: string;
  description: string;
  fullDescription: string;
  question: string;
  icon: LucideIcon;
  experts: number;
  scaleMin: number;
  scaleMax: number;
  scaleUnit: string;
  context: string;
  methodology: string;
  result: {
    bestCompromise: number;
    maxError: number;
    interpretation: string;
  };
  note?: string;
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
    title: "COVID-19 Budget Support",
    shortTitle: "Budget",
    description: "Budget allocation for pandemic response measures",
    fullDescription: "This example is set in the COVID-19 pandemic, when the Czech government had to determine the financial support for entrepreneurs affected by restrictive measures. It models a panel of 22 high-ranking government officials from various ministries giving their expert opinions.",
    question: "Based on the submitted analyses of the Ministry of Industry and Trade and the Czech National Bank on the impact of the measures on the state budget of the Czech Republic, propose the total financial support in the range CZK 0-100 billion for entrepreneurs affected by the COVID-19 pandemic.",
    icon: FileText,
    experts: 22,
    dataType: "interval",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "CZK billion",
    context: "The COVID-19 pandemic created unprecedented economic challenges. Businesses across sectors faced closures and reduced revenue due to government-mandated restrictions. The government needed to balance fiscal responsibility with the urgent need to support affected entrepreneurs and maintain economic stability.",
    methodology: "Each expert provided their opinion as a fuzzy triangular number with three values: best proposal (most preferred value), lower limit (pessimistic estimate), and upper limit (optimistic estimate). The BeCoMe method aggregated these opinions to find the best compromise.",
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
      interpretation: "The best compromise suggests financial support of approximately 48.03 billion CZK, with a maximum estimation error of ±2.20 billion CZK. The arithmetic mean (50.23) and the median (45.83) sit 4.4 billion apart, and the compromise lies halfway between them. The error describes the distance between these two aggregates, not agreement among the experts, whose individual proposals varied widely.",
    },
    note: "This case study uses illustrative fictional data for demonstration purposes and is not the result of actual research.",
  },
  {
    id: "pendlers",
    title: "Cross-border Cooperation",
    shortTitle: "Pendlers",
    description: "Policy evaluation for international collaboration",
    fullDescription: "This example is set in the COVID-19 pandemic, when cross-border workers (pendlers) faced border closures between countries. It models a panel of 22 government officials evaluating whether cross-border travel should be permitted for regular commuters.",
    question: "I agree that cross-border travel should be allowed for those who regularly travel from one country to another to work.",
    icon: Globe,
    experts: 22,
    dataType: "likert",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "agreement %",
    context: "Cross-border workers are essential for many regional economies, particularly in border areas between the Czech Republic, Germany, Austria, Poland, and Slovakia. Border closures during the pandemic disrupted the livelihoods of thousands of workers and created labor shortages in key sectors.",
    methodology: "Experts expressed their opinions using a 5-point Likert scale: Strongly disagree (0), Rather disagree (25), Neutral (50), Rather agree (75), Strongly agree (100). The BeCoMe method converted these to fuzzy numbers and calculated the optimal group decision.",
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
      interpretation: "The best compromise of 30.68% corresponds to 'Rather Disagree' on the Likert scale. The median sits at 25% and the arithmetic mean at 36.36%, so the compromise lies between them, with a maximum error of ±5.68%.",
    },
    note: "This case study uses illustrative fictional data for demonstration purposes and is not the result of actual research.",
  },
  {
    id: "floods",
    title: "Flood Prevention Planning",
    shortTitle: "Floods",
    description: "Risk assessment for flood prevention infrastructure",
    fullDescription: "Flood prevention in agricultural areas requires balancing multiple interests: environmental protection, agricultural productivity, economic considerations, and public safety. A panel of 13 diverse experts assessed what percentage of arable land in flood-prone areas should be converted to natural retention areas.",
    question: "What percentage reduction of arable land in flood areas is recommended to prevent floods?",
    icon: Droplets,
    experts: 13,
    dataType: "interval",
    scaleMin: 0,
    scaleMax: 100,
    scaleUnit: "%",
    context: "The Czech Republic experiences periodic flooding that causes significant damage to property and agriculture. Converting arable land to polders (water retention areas) can reduce flood risk but affects farmers' livelihoods and food production capacity. Finding the right balance is the key question.",
    methodology: "Each expert provided their opinion as a fuzzy triangular number representing the recommended percentage of land conversion. The diverse panel included hydrologists, municipal representatives, land owners, and other stakeholders to ensure comprehensive perspective.",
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
      interpretation: "The best compromise recommends converting approximately 14.31% of arable land in flood areas to retention zones. This reflects a moderate approach that addresses flood risk while limiting impact on agricultural production. The error of ±5.97% is half the distance between the mean (20.28) and the median (8.33), which land about 12 percentage points apart. It does not measure agreement among the stakeholders. The panel splits into two camps about 40 percentage points apart.",
    },
  },
];
