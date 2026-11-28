import api from "./api";
import type { Deadline, DeadlineStatus } from "../types";

export interface DeadlineListParams {
  status?: DeadlineStatus;
  case_id?: number;
  include_completed?: boolean;
  limit?: number;
  offset?: number;
}

export interface DeadlineSummary {
  suggested: number;
  confirmed: number;
  dismissed: number;
}

/** GET /v1/deadlines/ — soonest first; excludes dismissed by default. */
export async function listDeadlines(params: DeadlineListParams = {}): Promise<Deadline[]> {
  const res = await api.get<Deadline[]>("/v1/deadlines/", { params });
  return res.data;
}

/** GET /v1/deadlines/summary — counts of open deadlines by status. */
export async function getDeadlineSummary(): Promise<DeadlineSummary> {
  const res = await api.get<DeadlineSummary>("/v1/deadlines/summary");
  return res.data;
}

export async function confirmDeadline(deadlineId: number): Promise<Deadline> {
  const res = await api.post<Deadline>(`/v1/deadlines/${deadlineId}/confirm`);
  return res.data;
}

export async function dismissDeadline(deadlineId: number): Promise<Deadline> {
  const res = await api.post<Deadline>(`/v1/deadlines/${deadlineId}/dismiss`);
  return res.data;
}

/** AI/NER suggestions awaiting a human decision. */
export function isSuggestedDeadline(d: { status?: string | null }): boolean {
  return d.status === "suggested";
}

export function isDismissedDeadline(d: { status?: string | null }): boolean {
  return d.status === "dismissed";
}
