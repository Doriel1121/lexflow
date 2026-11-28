/**
 * workflows.ts
 * API service layer for the LexFlow Workflow Engine.
 * Uses the shared axios instance so requests get auth + silent token refresh.
 */

import api from "./api";

// ─── Types ────────────────────────────────────────────────────────────────

export type WorkflowStatus =
  | "CREATED"
  | "INTAKE_RECEIVED"
  | "INGESTING"
  | "INGESTION_FAILED"
  | "AI_ANALYZING"
  | "AI_DRAFTING"
  | "AI_DRAFT_FAILED"
  | "PENDING_HUMAN_REVIEW"
  | "IN_HUMAN_REVIEW"
  | "REVISION_REQUESTED"
  | "APPROVED_FOR_ASSEMBLY"
  | "ASSEMBLING_BUNDLE"
  | "ASSEMBLY_FAILED"
  | "READY_FOR_COURT_SUBMISSION"
  | "SUBMITTED"
  | "ARCHIVED"
  | "CANCELLED";

export type StepStatus =
  | "PENDING"
  | "QUEUED"
  | "RUNNING"
  | "WAITING_FOR_HUMAN"
  | "BLOCKED"
  | "COMPLETED"
  | "FAILED"
  | "SKIPPED"
  | "CANCELLED";

export interface WorkflowStep {
  id: number;
  workflow_id: number;
  step_key: string;
  step_type: "automated" | "human";
  status: StepStatus;
  ordinal: number;
  depends_on: string[];
  celery_task_id: string | null;
  attempt_count: number;
  progress: number;
  input_artifact_ids: number[];
  output_artifact_ids: number[];
  error: Record<string, any> | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface LegalDraft {
  id: number;
  organization_id: number;
  case_id: number;
  workflow_id: number;
  source_document_id: number | null;
  status: string;
  title: string;
  editor_format: string;
  content_json: Record<string, any>;
  content_text: string | null;
  html_snapshot: string | null;
  version: number;
  parent_draft_id: number | null;
  created_by: string;
  created_by_user_id: number | null;
  approved_by_user_id: number | null;
  approved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CourtBundleSummary {
  id: number;
  workflow_id: number;
  status: string;
  approved_draft_id: number;
  jurisdiction: string | null;
  max_chunk_bytes: number;
  toc_artifact_id: number | null;
  final_artifact_id: number | null;
  manifest: Record<string, any>;
  error: Record<string, any> | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowEvent {
  id: number;
  organization_id: number;
  case_id: number;
  workflow_id: number;
  step_key: string | null;
  event_type: string;
  actor_type: string;
  actor_user_id: number | null;
  payload: Record<string, any>;
  created_at: string;
}

export interface Workflow {
  id: number;
  organization_id: number;
  case_id: number;
  workflow_type: string;
  status: WorkflowStatus;
  current_step_key: string | null;
  source_document_id: number | null;
  active_draft_id: number | null;
  final_bundle_id: number | null;
  assigned_user_id: number | null;
  created_by_user_id: number;
  metadata: Record<string, any>;
  error: Record<string, any> | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  steps: WorkflowStep[];
  drafts: LegalDraft[];
  bundle: CourtBundleSummary | null;
  recent_events: WorkflowEvent[];
}

export interface CreateWorkflowInput {
  case_id: number;
  source_document_id?: number | null;
  workflow_type?: string;
  assigned_user_id?: number | null;
  metadata?: Record<string, any>;
}

// ─── Workflow APIs ────────────────────────────────────────────────────────

export const workflowsApi = {
  async createWorkflow(input: CreateWorkflowInput): Promise<Workflow> {
    const res = await api.post(`/v1/workflows`, input);
    return res.data;
  },

  async getWorkflow(workflowId: number): Promise<Workflow> {
    const res = await api.get(`/v1/workflows/${workflowId}`);
    return res.data;
  },

  async listCaseWorkflows(caseId: number): Promise<Workflow[]> {
    const res = await api.get(`/v1/cases/${caseId}/workflows`);
    return res.data;
  },

  async startWorkflow(workflowId: number): Promise<Workflow> {
    const res = await api.post(`/v1/workflows/${workflowId}/start`, {});
    return res.data;
  },

  async cancelWorkflow(workflowId: number): Promise<Workflow> {
    const res = await api.post(`/v1/workflows/${workflowId}/cancel`, {});
    return res.data;
  },

  async retryStep(workflowId: number, stepKey: string): Promise<Workflow> {
    const res = await api.post(`/v1/workflows/${workflowId}/retry-step/${encodeURIComponent(stepKey)}`, {});
    return res.data;
  },

  async getEvents(workflowId: number): Promise<WorkflowEvent[]> {
    const res = await api.get(`/v1/workflows/${workflowId}/events`);
    return res.data;
  },

  // ─── Draft APIs ──────────────────────────────────────────────────────────

  async listDrafts(workflowId: number): Promise<LegalDraft[]> {
    const res = await api.get(`/v1/workflows/${workflowId}/drafts`);
    return res.data;
  },

  async updateDraft(
    draftId: number,
    patch: {
      title?: string;
      content_json?: Record<string, any>;
      content_text?: string;
      html_snapshot?: string;
      version?: number;
    }
  ): Promise<LegalDraft> {
    const res = await api.patch(`/v1/drafts/${draftId}`, patch);
    return res.data;
  },

  async approveDraft(draftId: number): Promise<LegalDraft> {
    const res = await api.post(`/v1/drafts/${draftId}/approve`, {});
    return res.data;
  },

  async requestRevision(
    draftId: number,
    instructions?: string
  ): Promise<LegalDraft> {
    const res = await api.post(`/v1/drafts/${draftId}/request-revision`, { instructions });
    return res.data;
  },

  // ─── Bundle APIs ─────────────────────────────────────────────────────────

  async createBundle(
    workflowId: number,
    payload: {
      approved_draft_id: number;
      jurisdiction?: string;
      court_profile?: Record<string, any>;
      max_chunk_bytes?: number;
    }
  ): Promise<CourtBundleSummary> {
    const res = await api.post(`/v1/workflows/${workflowId}/bundle`, payload);
    return res.data;
  },

  async getBundle(bundleId: number): Promise<CourtBundleSummary> {
    const res = await api.get(`/v1/bundles/${bundleId}`);
    return res.data;
  },

  async assembleBundle(bundleId: number): Promise<CourtBundleSummary> {
    const res = await api.post(`/v1/bundles/${bundleId}/assemble`, {});
    return res.data;
  },

  /** Short-lived download URL for the final bundle artifact. */
  async getBundleDownload(
    bundleId: number
  ): Promise<{ download_url: string; filename: string; size_bytes?: number }> {
    const res = await api.get(`/v1/bundles/${bundleId}/download`);
    return res.data;
  },

  async getBundleChunks(bundleId: number): Promise<any[]> {
    const res = await api.get(`/v1/bundles/${bundleId}/chunks`);
    return res.data;
  },

  // ── Court Filing Copilot (נט המשפט) ──────────────────────────────────────
  async startFromDocument(input: StartFromDocumentInput): Promise<Workflow> {
    const res = await api.post(`/v1/workflows/from-document`, input);
    return res.data;
  },

  async getExhibits(workflowId: number): Promise<ExhibitsView> {
    const res = await api.get(`/v1/workflows/${workflowId}/exhibits`);
    return res.data;
  },

  async updateExhibits(workflowId: number, exhibits: ExhibitSpec[]): Promise<ExhibitsView> {
    const res = await api.put(`/v1/workflows/${workflowId}/exhibits`, { exhibits });
    return res.data;
  },

  async getFilingChecklist(workflowId: number): Promise<FilingChecklist> {
    const res = await api.get(`/v1/workflows/${workflowId}/filing-checklist`);
    return res.data;
  },

  async markFiled(workflowId: number, input: MarkFiledInput): Promise<Workflow> {
    const res = await api.post(`/v1/workflows/${workflowId}/mark-filed`, input);
    return res.data;
  },

  async downloadVolume(
    bundleId: number,
    itemId: number,
  ): Promise<{ download_url: string; filename: string; size_bytes?: number }> {
    const res = await api.get(`/v1/bundles/${bundleId}/volumes/${itemId}/download`);
    return res.data;
  },
};

export type ResponseType =
  | "statement_of_defense"
  | "response_to_motion"
  | "extension_request"
  | "notice_to_court"
  | "other";

export const RESPONSE_TYPES: ResponseType[] = [
  "notice_to_court",
  "response_to_motion",
  "statement_of_defense",
  "extension_request",
  "other",
];

export interface StartFromDocumentInput {
  document_id: number;
  response_type: ResponseType;
  case_id?: number | null;
  instructions?: string;
}

export interface ExhibitSpec {
  document_id: number;
  label?: string;
}

export interface ChosenExhibit extends ExhibitSpec {
  number: number;
  filename: string | null;
  missing: boolean;
}

export interface ExhibitsView {
  exhibits: ChosenExhibit[];
  references: { number: number; description: string }[];
  suggestions: {
    number: number;
    description: string;
    document_id: number | null;
    filename: string | null;
    score: number;
  }[];
  candidates: {
    id: number;
    filename: string;
    classification: string | null;
    page_count: number | null;
    created_at: string;
    is_source: boolean;
  }[];
}

export type ChecklistStatus = "ok" | "warning" | "error" | "info";

export interface FilingChecklist {
  ready: boolean;
  items: { key: string; status: ChecklistStatus; params: Record<string, any> }[];
  deadlines: { id: number; date: string; type: string; description: string | null; status: string }[];
  filing: {
    filed_at: string;
    reference: string;
    notes: string;
    deadline_ids: number[];
    document_id: number | null;
  } | null;
}

export interface MarkFiledInput {
  reference?: string;
  filed_at?: string;
  notes?: string;
  deadline_ids: number[];
}

export default workflowsApi;
