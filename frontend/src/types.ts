// src/types.ts

export interface User {
  id: number;
  email: string;
  full_name?: string;
  is_active: boolean;
  is_superuser: boolean;
  social_id?: string;
  provider?: string;
  role?: string;
}

export interface Case {
  id: number;
  title: string;
  description?: string;
  status: "open" | "closed" | "pending";
  client_id: number | null;
  client_name?: string;
  created_by_user_id: number;
  assigned_lawyer_id?: number;
  assigned_lawyer_name?: string;
  priority?: "critical" | "high" | "normal" | "low";
  priority_score?: number;
  created_at: string;
  updated_at: string;
  notes: CaseNote[];
  documents?: Document[];
  documents_count?: number;
  notes_count?: number;
  /** Court case numbers linked to this case, with what the court system shows for each. */
  court_cases?: CourtCaseInfo[];
}

export interface CourtCaseInfo {
  id: number;
  case_number: string;
  court?: string | null;
  title?: string | null;
  judge?: string | null;
  status?: string | null;
  source?: string | null;
  last_synced_at?: string | null;
}

export interface CaseNote {
  id: number;
  case_id: number;
  user_id: number;
  content: string;
  created_at: string;
  updated_at: string;
}

export type ProcessingStatus = "pending" | "processing" | "completed" | "failed";

/**
 * Document as returned by the API. There is intentionally no `s3_url`:
 * file access goes through GET /v1/documents/{id}/download-url.
 */
export interface Document {
  id: number;
  filename: string;
  case_id: number;
  uploaded_by_user_id: number;
  content?: string;
  classification?: string;
  language?: string;
  page_count?: number;
  processing_status: ProcessingStatus;
  /** e.g. "ocr_completed", "completed", "completed_partial", "completed_without_ai". */
  processing_stage?: string | null;
  processing_progress?: number;
  /** Set when processing_status === "failed". */
  failure_reason?: string | null;
  created_at: string;
  updated_at: string;
  tags: Tag[];
}

export interface Tag {
  id: number;
  name: string;
  category?: string;
  organization_id?: number | null;
  document_count?: number;
}

export interface Summary {
  id: number;
  document_id: number;
  content: string;
  key_dates?: string[];
  parties?: string[];
  missing_documents_suggestion?: string;
  created_at: string;
  updated_at: string;
}

export interface Client {
  id: number;
  name: string;
  contact_person?: string;
  contact_email?: string;
  phone_number?: string;
  address?: string;
  created_at: string;
  updated_at: string;
}

export type DeadlineStatus = "suggested" | "confirmed" | "dismissed";
export type DeadlineSource = "ai" | "ner" | "manual" | "rule" | "court";

export interface Deadline {
  id: number;
  /** ISO-8601 with timezone, e.g. "2026-01-14T22:30:00Z". */
  deadline_date: string;
  status?: DeadlineStatus;
  source?: DeadlineSource;
  deadline_type?: string;
  title?: string;
  description?: string;
  confidence_score?: number;
  is_completed: boolean;
  document_id?: number;
  document_name?: string;
  case_id?: number;
  assignee_id?: number;
  organization_id?: number;
  created_at: string;
  updated_at: string;
}

export interface CaseEvent {
  id: number;
  case_id: number;
  user_id?: number;
  event_type: string;
  description?: string;
  metadata_json?: Record<string, any>;
  created_at: string;
}

export interface EmployeeStats {
  user_id: number;
  full_name: string;
  email: string;
  role: string;
  open_cases: number;
  total_assigned_cases: number;
  documents_uploaded: number;
  deadline_compliance_rate: number | null;
  total_deadlines: number;
  completed_deadlines: number;
  overdue_deadlines: number;
  last_activity: string | null;
  cases_created_this_month: number;
}

export interface OrgSummary {
  total_cases: number;
  open_cases: number;
  pending_cases: number;
  closed_cases: number;
  unassigned_cases: number;
  total_documents: number;
  overdue_deadlines: number;
  upcoming_deadlines_7d: number;
  deadline_compliance_rate: number;
  upload_trend: { date: string; count: number }[];
  classification_breakdown: Record<string, number>;
}

export interface WorkloadEntry {
  user_id: number;
  full_name: string;
  case_count: number;
}

export interface OrgAiHealth {
  organization_id: number;
  provider: string;
  total_documents: number;
  processing_now: number;
  failed_documents: number;
  completed_without_ai: number;
  embedding_issues: number;
  chunked_analysis_documents: number;
  full_analysis_documents: number;
  embedding_failure_rate_percent: number;
  processing_errors_7d: number;
  health_score_percent: number;
  recent_errors: {
    document_id: number;
    filename: string;
    stage: string | null;
    message: string;
    created_at: string | null;
  }[];
}

export interface DeadlineHealth {
  overdue: number;
  approaching: number;
  on_track: number;
  completed: number;
  compliance_trend: {
    week_start: string;
    total: number;
    completed: number;
    rate: number;
  }[];
}

export interface Citation {
  document_id: number;
  page?: number | null;
  /** Supporting quote from the document, when the model provided one. */
  quote?: string | null;
  /** True when the quote was found verbatim in the cited document/page. */
  verified?: boolean;
}

/** A statute / case-law reference found in the answer. */
export interface LegalCitation {
  text: string;
  kind: "statute" | "case";
  /** False → not checked against a legal source: the lawyer must verify it. */
  verified: boolean;
}

export interface AskAIRequest {
  question: string;
  case_id?: number;
  document_ids?: number[];
  top_k?: number;
}

export interface AskAIResponse {
  answer: string;
  citations: Citation[];
  legal_citations?: LegalCitation[];
  ai_generated?: boolean;
  request_id?: string;
}

export interface GlobalSearchResult {
  documents: Document[];
  cases: Case[];
  clients: Client[];
}

export interface Token {
  access_token: string;
  token_type: string;
}
