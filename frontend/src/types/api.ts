// BeCoMe API Types

export interface User {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  photo_url: string | null;
  assistant_objection: boolean;
}

export interface AuthResponse {
  // Null in a browser: the session comes in cookies that scripts cannot read.
  access_token: string | null;
  token_type: string;
  // Optional: an API deployed before the field does not send it.
  user?: User;
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  scale_min: number;
  scale_max: number;
  scale_unit: string;
  admin_id: string;
  created_at: string;
  member_count: number;
  is_example: boolean;
}

export interface FuzzyNumber {
  lower: number;
  peak: number;
  upper: number;
  centroid: number;
}

export interface Opinion {
  id: string;
  user_id: string;
  user_email: string | null;
  user_first_name: string;
  user_last_name: string | null;
  position: string;
  lower_bound: number;
  peak: number;
  upper_bound: number;
  centroid: number;
  created_at: string;
  updated_at: string;
}

export interface CalculationResult {
  best_compromise: FuzzyNumber;
  arithmetic_mean: FuzzyNumber;
  median: FuzzyNumber;
  max_error: number;
  num_experts: number;
  /** How closely the mean and median agreed, read against this project's scale.
   *  Derived by the backend so the page and the PDF export cannot disagree. */
  agreement_level: 'high' | 'moderate' | 'low';
  likert_value: number | null;
  // The step above likert_value when the result lies exactly between the two. Optional: an API
  // deployed before the field does not send it.
  likert_upper_value?: number | null;
  likert_decision: string | null;
  calculated_at: string;
}

export interface Invitation {
  id: string;
  project_id: string;
  project_name: string;
  project_description: string | null;
  project_scale_min: number;
  project_scale_max: number;
  project_scale_unit: string;
  inviter_email: string;
  inviter_first_name: string;
  current_experts_count: number;
  invited_at: string;
}

/** The answer to an invitation being sent, as its sender sees it. */
export interface SentInvitation {
  id: string;
  project_id: string;
  invitee_email: string;
  invited_at: string;
}

export interface Member {
  user_id: string;
  email: string | null;
  first_name: string;
  last_name: string | null;
  photo_url: string | null;
  role: 'admin' | 'expert';
  joined_at: string;
}

export interface ProjectInvitation {
  id: string;
  invitee_email: string;
  invitee_first_name: string;
  invitee_last_name: string | null;
  invited_at: string;
}

export interface ProjectWithRole extends Project {
  role: 'admin' | 'expert';
}

export interface ProjectListItem extends ProjectWithRole {
  cursor: string;
}

export interface ProjectDisposition {
  project_id: string;
  action: 'transfer' | 'delete';
  new_admin_id?: string;
}

export interface CreateProjectInput {
  name: string;
  description?: string;
  scale_min: number;
  scale_max: number;
  scale_unit: string;
}

export interface UpdateProjectInput {
  name?: string;
  description?: string;
  scale_min?: number;
  scale_max?: number;
  scale_unit?: string;
}

export interface CreateOpinionInput {
  position: string;
  lower_bound: number;
  peak: number;
  upper_bound: number;
}

export interface RegisterInput {
  email: string;
  password: string;
  first_name: string;
  last_name: string;
}

export interface UpdateUserInput {
  first_name?: string;
  last_name?: string;
  assistant_objection?: boolean;
}

export interface ChangePasswordInput {
  current_password: string;
  new_password: string;
}

export interface ApiError {
  detail: string | Array<{ loc: string[]; msg: string; type: string }>;
  /**
   * The API's machine-readable name for this answer, present only on the errors
   * that have one (api/middleware/exception_handlers.py::ERROR_CODES). It is what
   * separates two responses that share a status, so branch on it rather than on
   * the human-facing `detail` sentence.
   */
  code?: string;
}

// AI assistant. Field names match api/schemas/assistant.py exactly,
// so the wire JSON needs no translation layer.
export interface AssistantConfigResponse {
  enabled: boolean;
  model: string;
  mode: 'agent' | 'workflow' | 'hybrid';
  collection: string;
  answer_provider: 'local' | 'api';
  query_provider: 'local' | 'api';
  embedding_provider: 'local' | 'api';
}

export interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
}

export interface AssistantChatRequest {
  message: string;
  history: ChatTurn[];
  project_id: string | null;
  locale: 'en' | 'cs';
}

export interface SourceRef {
  n: number;
  title: string;
  section: string;
  snippet: string;
  url: string | null;
  layer: 'public' | 'local';
}

export interface AnswerChecks {
  citations_valid: boolean;
  numbers_grounded: boolean;
  ungrounded_numbers: string[];
  /** Numbers found only inside a verbatim copy of the project name, so not from the data. */
  project_name_numbers?: string[];
  /** Numbers found only inside a verbatim copy of an expert name, so not from the data. */
  expert_name_numbers?: string[];
  /** Numbers found only inside a verbatim copy of the scale unit, so not from the data. */
  scale_unit_numbers?: string[];
  /** The citations that name a source the answer does not have, each as written. */
  unknown_citations?: string[];
}

export interface TurnUsage {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  llm_calls: number;
  complete: boolean;
}

export interface TurnTiming {
  ttft_ms: number | null;
  total_ms: number;
}

export interface AssistantChatResponse {
  answer: string;
  sources: SourceRef[];
  tools_used: string[];
  checks: AnswerChecks;
  usage?: TurnUsage | null;
  timing?: TurnTiming | null;
  digital_source_type?: string;
}
